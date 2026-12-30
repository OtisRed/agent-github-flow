"""Evaluate and archive individual Project cards."""
from datetime import datetime, timedelta, timezone

from agf.issues.decision import _date
from mvp_errors import GitHubRequestError
from mvp_rate_limits import rate_limits
from agf.github.projects import _node
from agf.github.transport import API
from mvp_github import PROJECT_QUERY, UNARCHIVE_MUTATION

ARCHIVE_MUTATION = """mutation($project:ID!,$item:ID!){
 archiveProjectV2Item(input:{projectId:$project,itemId:$item}){item{id}}}
"""


def archive_candidates(github, now):
    """Return an inventory only; each candidate is rechecked before writing."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("Timezone required")
    cutoff = now.astimezone(timezone.utc) - timedelta(days=14)
    return [candidate for candidate, closed in done_inventory(github) if _date(closed) <= cutoff]


def done_inventory(github):
    """Return current done cards with closure timestamps, without applying retention."""
    return [(candidate, closed) for candidate, closed, _ in done_items(github)]


def done_items(github):
    """Like done_inventory, but also keep the raw REST Project item for revision checks."""
    done = github._batch_done_items()
    items = github._project_items()
    result, seen = [], set()
    repo_url = (API + f"/repos/{github.owner}/{github.repository}").casefold()
    for item in items:
        if not isinstance(item, dict) or "archived_at" not in item:
            raise ValueError("Invalid Project item")
        if item.get("content_type") != "Issue" or item["archived_at"] is not None:
            continue
        content = item.get("content") or {}
        if not isinstance(content, dict):
            raise ValueError("Invalid Project issue")
        if str(content.get("repository_url", "")).casefold() != repo_url:
            continue
        number, node, item_id = content.get("number"), item.get("node_id"), item.get("id")
        if type(number) is not int or number <= 0 or not _node(node) or type(item_id) is not int or item_id <= 0:
            raise ValueError("Invalid Project item identity")
        if number in seen:
            raise ValueError("Ambiguous Project item")
        seen.add(number)
        if node not in done or content.get("state") != "closed":
            continue
        result.append(((number, item_id, node), content.get("closed_at"), item))
    return result


def _snapshot(github, candidate):
    number, item_id, item_node = candidate
    token = github.app_token()
    path = f"/repos/{github.owner}/{github.repository}/issues/{number}"
    issue, _ = github.transport(path, token)
    item, _ = github.transport(f"/users/{github.project_owner}/projectsV2/{github.project_number}/items/{item_id}",
                               github.project_token)
    if not isinstance(item, dict):
        raise ValueError("Invalid archive target")
    content = item.get("content") or {}
    if (not isinstance(issue, dict) or issue.get("number") != number or not _node(issue.get("node_id"))
            or issue.get("state") not in ("open", "closed") or "pull_request" in issue
            or not isinstance(item, dict) or item.get("node_id") != item_node or item.get("id") != item_id
            or item.get("content_type") != "Issue" or content.get("node_id") != issue["node_id"]
            or content.get("number") != number or str(content.get("repository_url", "")).casefold()
                != (API + f"/repos/{github.owner}/{github.repository}").casefold()):
        raise ValueError("Invalid archive target")
    # Reuse the same verified GraphQL/REST status reader as reconciliation.
    project_id, _, _, status = github._read_project_card(item, issue["node_id"])
    if status is None:
        raise ValueError("Missing archive status")
    return {"state": issue["state"], "issue": issue["node_id"], "closed_at": issue.get("closed_at"),
            "status": status, "project": project_id, "item": item_node,
            "archived": item["archived_at"] is not None}


class ArchivePending(RuntimeError):
    """Direct worker returned waiting. Neither success nor a safe retry."""


class ArchiveProgress:
    """Only the scheduler retries known pre-write quota interruptions."""
    stage = "lock"

    def failure(self, exc):
        cause = exc.category if isinstance(exc, GitHubRequestError) else "other"
        if isinstance(exc, ArchivePending):
            cause = "direct-waiting"
        elif isinstance(exc, ValueError):
            cause = "invalid-data"
        limited = isinstance(exc, GitHubRequestError) and exc.retry_seconds is not None
        before = self.stage in ("plan", "read", "evidence", "verify")
        deferred = before and limited and rate_limits.issue_reads_paused()
        kind = "deferred" if deferred else "failed" if before or self.stage == "lock" else "unconfirmed"
        return kind, f"archive-{kind} stage={self.stage} cause={cause}"


def archive_one(github, candidate, now, *, evidence=None, dry_run=False, progress=None, guarded=None):
    """One attempt after two agreeing reads; resolve ambiguity on next scan."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("Timezone required")
    cutoff = now.astimezone(timezone.utc) - timedelta(days=14)
    progress = progress or ArchiveProgress()
    progress.stage = "read"
    first = _snapshot(github, candidate)
    if (first["state"] != "closed" or first["status"] != "done" or first["archived"]
            or _date(first["closed_at"]) > cutoff):
        return "skipped"
    if evidence is not None:
        progress.stage = "evidence"
        proof = evidence(candidate, first["closed_at"])
        if proof["kind"] != "confirmed":
            return proof["reason"]
    progress.stage = "verify"
    if _snapshot(github, candidate) != first:
        return "skipped"
    if dry_run:
        return "eligible"
    progress.stage = "mutation"
    if guarded is not None:
        return guarded(first)
    data = github._graphql(ARCHIVE_MUTATION, {"project": first["project"], "item": first["item"]})
    if ((data.get("archiveProjectV2Item") or {}).get("item") or {}).get("id") != first["item"]:
        raise ValueError("Archive unconfirmed")
    progress.stage = "confirm"
    # If reopen raced with the archive, restore the same item and leave its
    # status to the normal issue worker. A lost response is resolved by scans.
    path = f"/repos/{github.owner}/{github.repository}/issues/{candidate[0]}"
    issue, _ = github.transport(path, github.app_token())
    if (not isinstance(issue, dict) or issue.get("node_id") != first["issue"]
            or issue.get("state") not in ("open", "closed")):
        raise ValueError("Issue state unavailable")
    if issue["state"] == "open" or issue.get("closed_at") != first["closed_at"]:
        progress.stage = "restore"
        result = github._graphql(UNARCHIVE_MUTATION, {"project": first["project"], "item": first["item"]})
        if ((result.get("unarchiveProjectV2Item") or {}).get("item") or {}).get("id") != first["item"]:
            raise ValueError("Unarchive unconfirmed")
        data = github._graphql(PROJECT_QUERY, {"owner": github.project_owner, "number": github.project_number,
                                               "item": first["item"]})
        node = data.get("node") or {}
        if node.get("id") != first["item"] or node.get("isArchived") is not False:
            raise ValueError("Unarchive readback unconfirmed")
        return "changed"
    data = github._graphql(PROJECT_QUERY, {"owner": github.project_owner, "number": github.project_number,
                                           "item": first["item"]})
    node = data.get("node") or {}
    if node.get("id") != first["item"] or node.get("isArchived") is not True:
        raise ValueError("Archive readback unconfirmed")
    return "archived"
