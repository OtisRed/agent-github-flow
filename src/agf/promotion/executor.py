"""Run one operator-staged selective promotion through the controller."""
import json
import re
import sys
from contextlib import nullcontext
from pathlib import Path
from time import sleep, time
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, build_opener

from agf.deployment.source import pull_request_merge_oid
from mvp_credentials import read_private_file
from agf.issues.decision import _id
from mvp_errors import GitHubRequestError
from agf.github.transport import API, MAX_RESPONSE, _NoRedirect
from mvp_github import GitHub
from agf.promotion.flow import verify_and_squash
from agf.promotion.github import observe_candidate
from agf.promotion.forward_sync import publish_forward_sync
from agf.promotion.notice import publish_promotion_notices
from agf.promotion.merge import (
    SelectiveMergeJournal, SquashNotSent, _validated_manifest, request_github_squash,
)


def read_job_log(path, token, *, opener=None):
    """Follow GitHub's signed log redirect without forwarding credentials."""
    if not re.fullmatch(r"/repos/[\w.-]+/[\w.-]+/actions/jobs/[1-9][0-9]*/logs", path):
        raise ValueError("Invalid job log path")
    open_url = opener or build_opener(_NoRedirect()).open
    try:
        try:
            response = open_url(Request(API + path, headers={"Authorization": "Bearer " + token}), timeout=10)
        except HTTPError as error:
            with error:
                if error.code != 302:
                    raise
                redirect = error.headers.get("Location", "")
            url = urlparse(redirect)
            if (url.scheme != "https" or not url.hostname
                    or not re.fullmatch(r"productionresultssa[0-9]+\.blob\.core\.windows\.net", url.hostname)
                    or url.username is not None or url.password is not None
                    or url.port not in (None, 443) or url.fragment or not url.query):
                raise ValueError("Untrusted job log redirect")
            response = open_url(Request(redirect), timeout=10)
        with response:
            raw = response.read(MAX_RESPONSE + 1)
            if response.status != 200 or len(raw) > MAX_RESPONSE:
                raise ValueError("Invalid job log")
            return raw.decode("utf-8")
    except (URLError, OSError, ValueError):
        raise GitHubRequestError("invalid-data") from None


def _read_staged(project):
    staged = json.loads(read_private_file(project["selective_request_path"]))
    manifest, number, policy = staged["manifest"], staged["pr"], staged["policy"]
    if (set(staged) != {"manifest", "pr", "policy", "run_id", "job_id"}
            or not _validated_manifest(manifest, number)
            or manifest["repository_id"] != project["repository_id"] or not isinstance(policy, dict)):
        raise ValueError("Invalid staged promotion")
    return staged


def forward_sync_retry_due(project, journal):
    try:
        staged = _read_staged(project)
    except (KeyError, TypeError, OSError, ValueError):
        return False
    retry = journal.forward_sync_retry(project["repository_id"], staged["pr"])
    return retry is not None and retry[0] is not None and retry[0] <= time()


def notice_retry_due(project, journal):
    return (project.get("promotion_notice_since") is not None
            and journal.due_notice_retry(project["repository_id"]) is not None)


def _project_status_reader(transport, token, project, project_token):
    owner, name = project["owner"], project["repository"]
    board = GitHub(repository_id=project["repository_id"], owner=owner, repository=name,
                   project_owner=project["project_owner"], project_number=project["project_number"],
                   app_token=lambda: token, project_token=project_token, transport=transport)

    def project_status(issue):
        row, _ = transport(f"/repos/{owner}/{name}/issues/{issue}", token)
        if row.get("number") != issue or "pull_request" in row:
            raise ValueError("Invalid source issue")
        return board.active_project_status(row["node_id"])

    return project_status


def _attempt_notice(transport, project, journal, number, notice_token, project_status):
    repository_id = project["repository_id"]
    if journal.claim_notice_retry(repository_id, number):
        recorded = journal.read(repository_id, number)
        complete = False
        if recorded and recorded[1]:
            try:
                complete = publish_promotion_notices(transport, notice_token(), project, journal,
                                                     json.loads(recorded[0]), number, recorded[1], project_status)
            except (GitHubRequestError, OSError, ValueError):
                pass
        journal.finish_notice_retry(repository_id, number, complete)
    return journal.notice_retry_status(repository_id, number)


def _sync(transport, token, project, journal, number, main, app_id, *, reattempt=False):
    repository_id = project["repository_id"]
    try:
        result = publish_forward_sync(transport, token, project, journal, number, main, app_id)
    except GitHubRequestError as error:
        return journal.defer_forward_sync(repository_id, number, error.retry_seconds, reattempt=reattempt)
    if reattempt:
        journal.finish_forward_sync_retry(repository_id, number, result)
    return result


def _compare_previous_promotion(transport, token, endpoint, wait):
    """Retry only this read, within one invocation and a shared wait budget."""
    remaining_wait = 60
    for attempt in range(1, 4):
        try:
            return transport(endpoint, token)[0]
        except GitHubRequestError as error:
            cause = error.category
            retryable = (cause in {"http-5xx", "http-429", "timeout", "network", "rate-deferred"}
                         or (cause == "http-403" and error.retry_seconds is not None))
            fallback = 60 if cause in {"http-429", "rate-deferred"} else 2 ** attempt
            delay = error.retry_seconds or fallback
            if not retryable or attempt == 3 or delay > remaining_wait:
                print(f"FLOW attention: promotion-read-failed stage=preflight cause={cause} attempt={attempt}",
                      file=sys.stderr, flush=True)
                raise
            print(f"FLOW retry: promotion-read-failed stage=preflight cause={cause} "
                  f"attempt={attempt} defer_seconds={delay}", file=sys.stderr, flush=True)
            if wait(delay):
                raise
            remaining_wait -= delay


def _retry_forward_sync(transport, token, project, journal, staged):
    manifest, number, policy = staged["manifest"], staged["pr"], staged["policy"]
    repository_id = project["repository_id"]
    attempt = journal.read(repository_id, number)
    if not journal.claim_forward_sync_retry(repository_id, number):
        retry = journal.forward_sync_retry(repository_id, number)
        return (retry[1] or "forward-sync-retry") if retry else "idle"
    if (project.get("selective_sync_enabled") is not True or not attempt or not attempt[1]
            or json.loads(attempt[0]) != manifest or journal.latest_confirmed(repository_id) != attempt[1]):
        journal.finish_forward_sync_retry(repository_id, number, "forward-sync-blocked")
        return "forward-sync-blocked"
    return _sync(transport, token, project, journal, number, attempt[1], policy.get("app_id"),
                 reattempt=True)


def _finish_confirmed_promotion(transport, token, project, journal, staged, notice_token, project_status):
    number, policy = staged["pr"], staged["policy"]
    repository_id = project["repository_id"]
    result = "merged"
    confirmed = journal.read(repository_id, number)[1]
    notice_result = "notice-complete"
    if project.get("promotion_notice_since") is not None:
        notice_result = "notice-pending"
        if notice_token is not None:
            journal.queue_notice_retry(repository_id, number)
            notice_result = _attempt_notice(transport, project, journal, number, notice_token, project_status)
    if project.get("selective_sync_enabled") is True:
        retry = journal.forward_sync_retry(repository_id, number)
        if retry and retry[0] is not None:
            return "forward-sync-retry"
        if retry and retry[1] in ("forward-sync-exhausted", "forward-sync-blocked"):
            return retry[1]
        result = _sync(transport, token, project, journal, number, confirmed, policy.get("app_id"))
    if notice_result != "notice-complete" and result in ("merged", "waiting-checks"):
        return notice_result
    return result


def _execute_promotion(transport, token, project, journal, staged, *, project_token, notice_token,
                       deployment_guard, wait):
    manifest, number, policy = staged["manifest"], staged["pr"], staged["policy"]
    repository_id = project["repository_id"]
    attempt = journal.read(repository_id, number)
    owner, name = project["owner"], project["repository"]
    repository = f"{owner}/{name}"
    root = f"/repos/{repository}"
    workflow_change = policy.get("workflow_change")
    trusted_job = workflow_change.get("job_id") if isinstance(workflow_change, dict) else None
    log_paths = {f"{root}/actions/jobs/{job_id}/logs"
                 for job_id in (staged["job_id"], trusted_job) if _id(job_id)}

    def read(endpoint):
        api_path = "/" + endpoint
        if api_path in log_paths:
            return read_job_log(api_path, token)
        return transport(api_path, token)[0]

    project_status = _project_status_reader(transport, token, project, project_token)

    def observe(_repository_id, pr):
        return observe_candidate(read, project_status, repository, manifest, pr, policy.get("app_id"),
                                 resolve_merge_oid=lambda n: pull_request_merge_oid(transport, token, owner, name, n))

    def squash(_repository_id, pr, head):
        try:
            row, _ = transport(f"{root}/pulls/{pr}", token)
            if (row["number"] != pr or row["base"]["ref"] != "main" or row["base"]["sha"] != manifest["main"]
                    or row["base"]["repo"]["id"] != repository_id or row["head"]["repo"]["id"] != repository_id
                    or row["head"]["sha"] != head or row["state"] != "open" or row["draft"] is not False):
                raise ValueError("Promotion PR changed")
            node_id = row["node_id"]
        except (GitHubRequestError, ValueError, KeyError, TypeError) as error:
            raise SquashNotSent("Promotion PR could not be verified before sending squash") from error
        request_github_squash(transport, token, node_id, head)

    new_attempt = attempt is None
    previous = journal.latest_confirmed(repository_id) if new_attempt else None
    if previous:
        try:
            comparison = _compare_previous_promotion(
                transport, token, f"{root}/compare/{previous}...{manifest['smoke']}", wait
            )
        except GitHubRequestError:
            return "failed"
        if (comparison.get("status") not in ("ahead", "identical")
                or (comparison.get("merge_base_commit") or {}).get("sha") != previous):
            return "forward-sync-required"
    try:
        guard = deployment_guard() if deployment_guard is not None and new_attempt else nullcontext()
        with guard as ready:
            if ready is not None and not ready(manifest["main"]):
                return "deployment-blocked"
            result = verify_and_squash(journal, manifest, number, enabled=True, observe=observe, squash=squash,
                                       repository=repository, read_ci=read, policy=policy,
                                       run_id=staged["run_id"], job_id=staged["job_id"])
    except (GitHubRequestError, ValueError, KeyError, TypeError):
        attempt = journal.read(repository_id, number)
        return "unknown" if attempt and attempt[1] is None else "failed"
    if result == "merged":
        result = _finish_confirmed_promotion(transport, token, project, journal, staged, notice_token,
                                             project_status)
    return {"waiting-or-stale": "waiting-checks", "already-reserved": "blocked",
            "invalid-manifest": "blocked", "manifest-mismatch": "blocked",
            "invalid-checks": "blocked"}.get(result, result)


def run_prepared_promotion(transport, token, project, *, project_token, journal_path, journal_in_state=False,
                           notice_token=None, deployment_guard=None, retry_only=False, wait=sleep):
    """Dispatch scheduled retries separately from executing a prepared promotion."""
    if not project.get("selective_request_path"):
        return "selective-unavailable"
    journal = None
    notice_enabled = project.get("promotion_notice_since") is not None and notice_token is not None
    if retry_only and notice_enabled:
        journal = SelectiveMergeJournal(Path(journal_path), require_existing=journal_in_state)
        due_notice = journal.due_notice_retry(project["repository_id"])
        if due_notice is not None:
            project_status = _project_status_reader(transport, token, project, project_token)
            return _attempt_notice(transport, project, journal, due_notice, notice_token, project_status)
    try:
        staged = _read_staged(project)
    except FileNotFoundError:
        return "idle"
    except (KeyError, TypeError, OSError, ValueError):
        return "blocked"
    if journal is None:
        journal = SelectiveMergeJournal(
            Path(journal_path), require_existing=journal_in_state,
            queue_notices=notice_enabled,
        )
    if retry_only:
        return _retry_forward_sync(transport, token, project, journal, staged)
    return _execute_promotion(transport, token, project, journal, staged, project_token=project_token,
                              notice_token=notice_token, deployment_guard=deployment_guard, wait=wait)
