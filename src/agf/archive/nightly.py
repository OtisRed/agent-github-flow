"""Run at most one card from the controller's nightly archive queue."""
import os
import sys
from collections import deque

from agf.archive.policy import ArchiveProgress, archive_candidates, archive_one
from mvp_rate_limits import rate_limits
from request_counts import request_scope


class NightlyArchive:
    def __init__(self, clients, evidence, *, now, lock, enqueue, wait, store=None, direct=None):
        self.direct = direct
        self.store = store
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
                    if self.direct and repository_id==self.direct.repo:
                        client.transport.begin(1000)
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
                        outcome = self._one(repository_id, candidate, progress)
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

    def _one(self, repo, candidate, progress):
        if self.store and not (self.direct and repo==self.direct.repo):
            from agf.controller.store import Store
            if isinstance(self.store,Store) and self.store.fallback_fenced(repo,candidate[0]):
                return "skipped"
        client = self.clients[repo]
        options = dict(evidence=self.evidence.get(repo), progress=progress)
        if self.direct and repo==self.direct.repo:
            client.transport.begin()
            options["guarded"] = lambda first:self.direct.park(candidate[0],first)
        elif self.store:
            row = self.store.get(repo, candidate[0])
            if row and (row["error_code"] or "").startswith(("v11-", "v12-", "v13-", "v14-")):
                return "skipped"
            if repo == self.store.native_repository:
                from agf.issues.recovery import nightly_write
                if not row or row["generation"] != row["completed_generation"]:
                    return "skipped"
                options["guarded"] = lambda first: nightly_write(self.store, client, row, candidate, first)
        return archive_one(client, candidate, self.now(), **options)
