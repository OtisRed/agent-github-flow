"""Run at most one card from the controller's nightly archive queue."""
import os
import sys
from collections import deque

from agf.archive.policy import ArchiveProgress, archive_candidates, archive_one
from mvp_rate_limits import rate_limits
from request_counts import request_scope


class NightlyArchive:
    def __init__(self, clients, evidence, *, now, lock, enqueue, wait):
        self.clients = clients
        self.evidence = evidence
        self.now = now
        self.lock = lock
        self.enqueue = enqueue
        self.wait = wait
        self.pending = set()
        self.backlog = deque()
        self.in_progress = False
        self.failed = False

    def schedule(self):
        self.pending.update(self.clients)
        self.in_progress = bool(self.pending) or bool(self.backlog)
        self.failed = False

    def step(self):
        """Archive one card. Return True when the controller should defer this turn."""
        if self.pending and not self.backlog:
            repository_id = min(self.pending)
            client = self.clients[repository_id]
            progress = ArchiveProgress()
            progress.stage = "plan"
            try:
                with request_scope('archive', repository_id):
                    self.backlog.extend((repository_id, candidate) for candidate in
                                           archive_candidates(client, self.now()))
                self.pending.remove(repository_id)
            except Exception as exc:
                kind, message = progress.failure(exc)
                if kind == "deferred":
                    print("FLOW archive: " + message, flush=True)
                    return True
                print("FLOW attention: " + message, file=sys.stderr, flush=True)
                self.failed = True
                self.pending.remove(repository_id)  # retry on the next night
        if self.backlog:
            repository_id, candidate = self.backlog.popleft()
            progress = ArchiveProgress()
            try:
                try:
                    lock = self.lock()
                except BlockingIOError:
                    self.backlog.appendleft((repository_id, candidate))
                    self.wait(1)
                    return True
                try:
                    with request_scope('archive', repository_id):
                        outcome = archive_one(self.clients[repository_id], candidate, self.now(),
                                              evidence=self.evidence.get(repository_id), progress=progress)
                finally:
                    os.close(lock)
                if outcome == "changed":
                    self.enqueue(repository_id, candidate[0])
                elif outcome == "evidence-unavailable":
                    if rate_limits.issue_reads_paused():
                        self.backlog.appendleft((repository_id, candidate))
                        print("FLOW archive: archive-deferred stage=evidence", flush=True)
                        return True
                    print("FLOW attention: archive-evidence-unavailable", file=sys.stderr, flush=True)
                    self.failed = True
            except Exception as exc:
                kind, message = progress.failure(exc)
                if kind == "deferred":
                    self.backlog.appendleft((repository_id, candidate))
                    print("FLOW archive: " + message, flush=True)
                    return True
                print("FLOW attention: " + message, file=sys.stderr, flush=True)
                self.failed = True
        if self.in_progress and not self.pending and not self.backlog:
            print("FLOW archive: nightly " + ("failed" if self.failed else "complete"), flush=True)
            self.in_progress = False
        return False
