"""Schedule reconciliation alongside live issue events."""
import queue
import sys
from request_counts import request_scope
from mvp_rate_limits import is_confirmed_rate_limit, rate_limits
from collections import deque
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


def drain_scan_results(results, clients, pending, backlog, *, collection_epoch, current_epoch, project_gates):
    """Drain available collection results without blocking; return None once the collection finished."""
    while True:
        try:
            result = results.get_nowait()
        except queue.Empty:
            return results
        if result is None:
            return None
        repository_id, candidates, elapsed, *hints = result
        if hints and collection_epoch == current_epoch:
            clients[repository_id][0].scan_locators = hints[0]
            clients[repository_id][0].closed_scan_nodes = hints[1]
            gate = project_gates.get(repository_id)
            if gate is not None:
                # The broker consumes its own hints while the controller still uses its copy.
                gate.scan_locators = hints[0].copy()
        if candidates is None:
            print("FLOW attention: reconciliation-failed", file=sys.stderr, flush=True)
        else:
            record_candidates(pending, backlog, collection_epoch=collection_epoch, current_epoch=current_epoch,
                              repository_id=repository_id, candidates=candidates)
        print("FLOW scan: collection seconds=" + str(round(elapsed, 1)), file=sys.stderr, flush=True)


class ScanBacklog:
    """One deque per repository, rotating only after a committed enqueue."""
    def __init__(self):
        self.groups = {}
        self._queued = set()

    def pending_count(self):
        return sum(len(numbers) for numbers in self.groups.values())

    def __bool__(self):
        return bool(self.groups)

    def extend(self, candidates):
        for repo, number in candidates:
            if (repo, number) in self._queued:
                continue
            self.groups.setdefault(repo, deque()).append(number)
            self._queued.add((repo, number))

    def peek(self):
        repo = next(iter(self.groups))
        return repo, self.groups[repo][0]

    def popleft(self):
        repo = next(iter(self.groups))
        numbers = self.groups.pop(repo)
        self._queued.remove((repo, numbers.popleft()))
        if numbers:
            self.groups[repo] = numbers


def queue_report(stats, backlog, pending, collecting):
    """Report separate stages. A live event can concern an unstaged scan item."""
    size, age, unknown = stats
    return (f"FLOW queue: size={size} oldest_known_seconds={age} unknown_age={unknown} "
            f"scan_waiting={backlog.pending_count()} scan_projects_pending={len(pending)} "
            f"scan_collecting={int(collecting)}")


class Rotation:
    def __init__(self):
        self.streak = 0
        self.last = [0, 0]

    def scan_due(self):
        return self.streak >= 3

    def selection(self):
        return (int(not self.scan_due()), self.last[1], self.last[0])

    def served(self, row):
        live = row["foreground"]
        self.last[live] = row["repository_id"]
        self.streak = self.streak + 1 if live else 0


def stage_one(store, backlog):
    """Persist the head of a nonempty backlog before removing it."""
    repository_id, issue_number = backlog.peek()
    store.enqueue(repository_id, issue_number, scan=True)
    backlog.popleft()


def collect_in_background(store, clients, repository_ids, stop, *, startup=False):
    """Collect candidates read-only without holding up the sole issue worker."""
    results = queue.SimpleQueue()

    def collect():
        try:
            for repository_id in repository_ids:
                if stop.is_set() or rate_limits.issue_reads_paused():
                    break
                client, enrolled_at = clients[repository_id]
                started = time.monotonic()
                try:
                    from agf.issues.project_gate import Pool
                    if isinstance(getattr(client,"transport",None), Pool):
                        client.transport.begin(1000)
                    known = store.known_issue_numbers(repository_id)
                    with request_scope('scan', repository_id):
                        options = {"proofs": store.startup_proofs(repository_id)} if startup else {}
                        candidates = client.reconciliation_candidates(enrolled_at, known, **options)
                except Exception as error:
                    if is_confirmed_rate_limit(error):
                        print(f"FLOW scan: reconciliation-deferred cause={error.category}",
                              file=sys.stderr, flush=True)
                        break
                    results.put((repository_id, None, time.monotonic() - started))
                else:
                    results.put((repository_id, candidates, time.monotonic() - started,
                                 dict(getattr(client, "scan_locators", {})),
                                 set(getattr(client, "closed_scan_nodes", set()))))
        finally:
            results.put(None)

    threading.Thread(target=collect, daemon=True, name="flow-scan").start()
    return results
