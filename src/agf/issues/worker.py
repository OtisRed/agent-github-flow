"""One bounded issue processing step; the GitHub adapter is supplied separately.

The adapter must authenticate and fully paginate the intended issue, comments,
reopens and Project card, and bind the card to the configured repository. It
must not retry status writes. Only a single worker may execute this function.
"""
from contextlib import nullcontext

from agf.controller.store import Store, checkpoint_status
from agf.issues.decision import decide
from mvp_errors import GitHubRequestError, read_failure
from request_counts import background_reread


def _defer_read(store, repository, issue, error):
    delay = error.retry_seconds if type(error) is GitHubRequestError else None
    if isinstance(delay, int):
        store.defer(repository, issue, seconds=min(3600, max(1, delay)))
    else:
        store.defer(repository, issue)


def _intent_intact(row, snapshot, trusted_authors):
    if not isinstance(snapshot, dict) or snapshot.get("complete") is not True:
        return False
    comment_id = row["uncertain_comment_id"]
    if comment_id is None:
        return True
    comments = snapshot.get("comments")
    if not isinstance(comments, list):
        return False
    matches = [item for item in comments if isinstance(item, dict) and item.get("id") == comment_id]
    return (len(matches) == 1 and matches[0].get("author_id") in trusted_authors
            and checkpoint_status(comment_id, row["uncertain_comment_digest"], matches[0]) == "unchanged")


def process_one(store, github, *, enrolled_at, trusted_authors, row=None, pr_flow=None, rust_repository_id=None):
    """Run one step; adapters may share repository verification for its duration."""
    scope = getattr(github, "invocation_scope", None)
    with (scope() if callable(scope) else nullcontext()):
        return _process_one(store, github, enrolled_at=enrolled_at, trusted_authors=trusted_authors,
                            row=row, pr_flow=pr_flow, rust_repository_id=rust_repository_id)


def _process_one(store, github, *, enrolled_at, trusted_authors, row=None, pr_flow=None, rust_repository_id=None):
    """Inspect and process one issue, recording intent before any status write.

    `github.read(repo_id, issue_number)` must supply the snapshot described by
    agf.issues.decision. `github.set_status(repo_id, issue_number, status)` makes one
    attempt. Its result alone is never taken as proof: a fresh read is required.
    The adapter is trusted and not sandboxed; no credentials pass through here.
    """
    if row is None:
        row = store.next_pending()
    if row is None:
        return {"kind": "idle"}
    repo, number, generation = row["repository_id"], row["issue_number"], row["generation"]
    if isinstance(store, Store) and store.fallback_fenced(repo,number):
        return {"kind":"waiting"}
    try:
        reader = github.read
        if (row.get("foreground") == 0 and row["uncertain_since"] is None
                and row["completed_generation"] > 0 and generation == row["completed_generation"] + 1):
            reader = getattr(github, "read_background", reader)
        current = reader(repo, number)
    except Exception as exc:
        _defer_read(store, repo, number, exc)
        return read_failure('snapshot', exc)

    if isinstance(current, dict) and current.get("missing_card") is True:
        if row["uncertain_since"] is not None or row["completed_generation"] > 0:
            store.block(repo, number, generation, "existing-card-missing")
            return {"kind": "blocked", "reason": "existing-card-missing"}
        # GitHub's Project auto-add creates cards for new or updated issues.
        # It is asynchronous; wait and re-read rather than using broader PAT
        # repository access or treating temporary absence as a missing issue.
        store.defer(repo, number)
        return {"kind": "awaiting-card"}

    if isinstance(current, dict) and current.get("archived_card") is True:
        if current.get("state") != "OPEN":
            if current.get("state") == "CLOSED" and row["uncertain_since"] is None:
                store.complete(repo, number, generation)
                return {"kind": "completed"}
            store.block(repo, number, generation, "archived-card-uncertain")
            return {"kind": "blocked", "reason": "archived-card-uncertain"}
        try:
            with background_reread("verify-unarchive"):
                fresh = github.read(repo, number)
            latest = store.get(repo, number)
            if fresh != current or latest is None or latest["generation"] != generation:
                if latest is not None:
                    store.yield_turn(repo, number)
                return {"kind": "rescan"}
            github.unarchive(repo, number)
            with background_reread("confirm-unarchive"):
                observed = github.read(repo, number)
        except Exception as exc:
            _defer_read(store, repo, number, exc)
            return read_failure('unarchive', exc)
        if (observed.get("archived_card") is not False or observed.get("item_id") != current.get("item_id")
                or observed.get("project_id") != current.get("project_id")):
            store.defer(repo, number)
            return {"kind": "read-failed", "stage": "unarchive", "cause": "invalid-data"}
        # Re-read and apply the existing reopen logic on the next FIFO turn.
        store.yield_turn(repo, number)
        return {"kind": "rescan"}

    recovering = row["uncertain_since"] is not None
    if recovering:
        if not _intent_intact(row, current, trusted_authors):
            store.block(repo, number, generation, "uncertain-intent-unverified")
            return {"kind": "blocked", "reason": "uncertain-intent-unverified"}
        observed = current.get("status") == row["uncertain_target"]
        if not observed and not store.recovery_ready(repo, number):
            return {"kind": "waiting"}
        store.resolve_status_write(repo, number, target_observed=observed)
        row = store.get(repo, number)

    if rust_repository_id is not None and repo == rust_repository_id:
        from agf.issues.rust_decision import checked
        decision = checked(current, row, enrolled_at, trusted_authors)
        latest = store.get(repo, number)
        if (latest is None or latest["generation"] != generation
                or generation <= max(latest["completed_generation"], latest["blocked_generation"])
                or any(row.get(k) != v for k, v in latest.items())):
            if latest is not None:
                store.yield_turn(repo, number)
            return {"kind": "rescan"}
        if decision is None:
            store.defer(repo, number, seconds=30)
            return {"kind": "waiting"}
    else:
        decision = decide(current, row, enrolled_at=enrolled_at, trusted_authors=trusted_authors)
    if decision["kind"] == "blocked":
        store.block(repo, number, generation, decision["reason"])
        return decision
    if pr_flow is not None:
        from agf.issues.pr_handoff import process_pr_handoff
        try:
            handoff = process_pr_handoff(store, github, row, current, decision,
                                         trusted_authors=trusted_authors, **pr_flow)
        except Exception as exc:
            _defer_read(store, repo, number, exc)
            return read_failure('pr-handoff', exc)
        if handoff in ("rescan", "handoff-posted"):
            return {"kind": "rescan"}
        if handoff == "write-uncertain":
            return {"kind": "write-uncertain"}
        if handoff == "legacy-comment-edited":
            return {"kind": "blocked", "reason": handoff}

    # A completed background card needs no second full read. The first
    # snapshot already includes all history and a second issue header.
    # complete() consumes only this generation, preserving concurrent events.
    settled = (not recovering and row.get("foreground") == 0
               and row["completed_generation"] > 0 and generation == row["completed_generation"] + 1
               and current["state"] == "CLOSED" and current["status"] == "done"
               and decision == {"kind": "target", "status": "done"})
    if decision["kind"] == "no-change" or settled:
        if settled and current.get("scan_version") and not current.get("latest_reopen") and not row.get("comment_id"):
            store.complete(repo, number, generation, scan_version=current["scan_version"])
        else:
            store.complete(repo, number, generation)
        return {"kind": "completed"}

    # Two complete reads reduce stale decisions; GitHub offers no conditional
    # status write, so the documented residual concurrent-write risk remains.
    target = decision["status"]
    reason = "verify-checkpoint" if current.get("status") == target else "verify-status"
    try:
        with background_reread(reason):
            checkpoint_reader = (getattr(github, "read_checkpoint", None)
                                 if reason == "verify-checkpoint" and not recovering and row.get("foreground") == 0
                                 else None)
            fresh = (checkpoint_reader(repo, number, current) if callable(checkpoint_reader)
                     else github.read(repo, number))
    except Exception as exc:
        _defer_read(store, repo, number, exc)
        return read_failure('verify-snapshot', exc)
    latest = store.get(repo, number)
    if fresh != current or latest is None or latest["generation"] != generation:
        if latest is not None:
            store.yield_turn(repo, number)
        return {"kind": "rescan"}
    if current["status"] != target:
        store.begin_status_write(repo, number, generation, target, comment_id=decision.get("comment_id"),
                                 comment_digest=decision.get("comment_digest"))
        try:
            github.set_status(repo, number, target)
        except Exception:
            return {"kind": "write-uncertain"}
        try:
            with background_reread("confirm-status"):
                observed = github.read(repo, number)
        except Exception:
            return {"kind": "write-uncertain"}
        pending = store.get(repo, number)
        if (not _intent_intact(pending, observed, trusted_authors)
                or observed.get("status") != target):
            return {"kind": "write-uncertain"}
        store.resolve_status_write(repo, number, target_observed=True)
        if pr_flow is not None and target in ("agent-ready", "review"):
            # The PR signal may have arrived before this status was projected.
            store.enqueue_now(repo, number)
    store.complete(repo, number, generation, comment_id=decision.get("comment_id"),
                   comment_digest=decision.get("comment_digest"), reopen_id=decision.get("reopen_id"),
                   recheck=decision.get("recheck", False),
                   workspace_ready=target == "agent-ready" and current["state"] == "OPEN")
    return {"kind": "completed"}
