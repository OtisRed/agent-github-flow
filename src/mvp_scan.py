"""Feed reconciliation into the regular FIFO one candidate at a time."""
import queue
import threading
import time
from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class MaintenancePlan:
    nightly: bool
    backup: bool
    collect: bool
    advance_deadline: bool


def plan_maintenance(now, monotonic_now, *, last_night, next_scan, pending_scans,
                     backup_pending, collecting, has_projects):
    """Decide which maintenance operations are due before polling ready work."""
    nightly = now.hour >= 2 and now.date() != last_night
    pending = pending_scans or (nightly and has_projects)
    backup = backup_pending or nightly
    due = (pending or backup) and (nightly or monotonic_now >= next_scan)
    collect = due and pending and not collecting
    return MaintenancePlan(nightly, due and backup, collect, due and (collect or not pending))


def initial_night(now):
    today = now.date()
    return today if now.hour >= 2 else today - timedelta(days=1)


def plan_work(*, ready_issue, scan_backlog, pending_scans, backup_pending, collecting):
    """Prioritize queued work and allow archive only after reconciliation."""
    if ready_issue:
        return "issue"
    if scan_backlog:
        return "stage"
    if pending_scans or backup_pending or collecting:
        return "wait"
    return "archive"


def record_candidates(pending, backlog, *, collection_epoch, current_epoch, repository_id, candidates):
    """Keep useful candidates from an older collection without completing a newer scan."""
    backlog.extend((repository_id, number) for number in candidates)
    if collection_epoch == current_epoch:
        pending.discard(repository_id)


def stage_one(store, backlog):
    if not backlog:
        return False
    repository_id, issue_number = backlog[0]
    store.enqueue(repository_id, issue_number)
    backlog.popleft()
    return True


def collect_in_background(store, clients, repository_ids, stop):
    """Collect candidates read-only without holding up the sole issue worker."""
    results = queue.SimpleQueue()

    def collect():
        try:
            for repository_id in repository_ids:
                if stop.is_set():
                    break
                client, enrolled_at = clients[repository_id]
                started = time.monotonic()
                try:
                    known = store.known_issue_numbers(repository_id)
                    candidates = client.reconciliation_candidates(enrolled_at, known)
                except Exception:
                    results.put((repository_id, None, time.monotonic() - started))
                else:
                    results.put((repository_id, candidates, time.monotonic() - started))
        finally:
            results.put(None)

    threading.Thread(target=collect, daemon=True, name="flow-scan").start()
    return results
