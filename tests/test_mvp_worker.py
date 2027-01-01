import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.controller.store import Store, comment_digest
from agf.issues.worker import process_one
from mvp_errors import GitHubRequestError
from request_counts import background_reread, worker_step
from unittest.mock import patch

FLOW = "[FLOW]\nRola: Designer\nStan docelowy: agent-ready\nWykonano: Projekt\nNastępny krok: Kod"
BOUNDARY = "2026-11-01T00:00:00Z"
AUTHORS = frozenset({10})


class FakeGithub:
    def __init__(self):
        self.snapshot = {"complete": True, "state": "OPEN", "status": "needs-design",
                         "created_at": "2026-10-01T00:00:00Z", "comments": [], "latest_reopen": None}
        self.writes = []
        self.fail_after_write = False
        self.after_write = None
        self.added = 0

    def read(self, *_):
        return copy.deepcopy(self.snapshot)

    def set_status(self, _repo, _number, status):
        self.writes.append(status)
        self.snapshot["status"] = status
        if self.after_write:
            self.after_write()
        if self.fail_after_write:
            raise TimeoutError("synthetic")

    def add_item(self, _repo, _number):
        self.added += 1
        self.snapshot.pop("missing_card")
        self.snapshot["status"] = None

    def unarchive(self, _repo, _number):
        self.snapshot["archived_card"] = False


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now = 1000.0
        self.store = Store(Path(self.directory.name) / "state.sqlite", clock=lambda: self.now)
        self.store.initialize()
        self.github = FakeGithub()

    def run_worker(self):
        return process_one(self.store, self.github, enrolled_at=BOUNDARY, trusted_authors=AUTHORS)

    def handoff(self, number=77, when="2026-11-02T00:00:00Z"):
        return {"id": number, "body": FLOW, "created_at": when, "updated_at": when, "author_id": 10}

    def test_busy_checkpoint_after_github_write_retries_only_the_checkpoint(self):
        self.store.enqueue(20, 7)
        self.github.snapshot["comments"] = [self.handoff()]
        original_complete = self.store._complete
        error = sqlite3.OperationalError("synthetic busy before checkpoint write")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        first = iter((True, False))

        def checkpoint(*args, **kwargs):
            if next(first):
                raise error
            return original_complete(*args, **kwargs)

        with patch.object(self.store, "_complete", side_effect=checkpoint) as complete, \
                patch("agf.controller.store.time.sleep"):
            self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready"])
        self.assertEqual(complete.call_count, 2)
        self.assertIsNone(self.store.next_pending())

    def test_exhausted_checkpoint_wait_reselects_and_observes_the_write(self):
        self.store.enqueue(20, 7)
        self.github.snapshot["comments"] = [self.handoff()]
        error = sqlite3.OperationalError("synthetic busy before checkpoint write")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch.object(self.store, "_complete", side_effect=error) as complete, \
                patch("agf.controller.store.time.sleep"):
            with self.assertRaises(sqlite3.OperationalError):
                self.run_worker()
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(self.github.writes, ["agent-ready"])
        self.assertIsNotNone(self.store.next_pending())
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready"])
        self.assertIsNone(self.store.next_pending())

    def test_closed_done_scan_only_skips_redundant_read(self):
        self.store.enable_scheduling()
        self.github.snapshot.update(state="CLOSED", status="done")
        for scan, expected in [(True, 2), (True, 1), (False, 2)]:
            self.store.enqueue(20, 7, scan=scan)
            row = self.store.next_pending((0, 0, 0))
            with patch.object(self.github, "read", wraps=self.github.read) as read:
                result = process_one(self.store, self.github, row=row, enrolled_at=BOUNDARY, trusted_authors=AUTHORS)
                self.assertEqual(result["kind"], "completed")
                self.assertEqual(read.call_count, expected)
        self.assertEqual(self.github.writes, [])
        self.github.snapshot.update(state="OPEN", latest_reopen={"id": 71, "created_at": "2026-11-04T00:00:00Z"})
        self.store.enqueue(20, 7, scan=True)
        process_one(self.store, self.github, row=self.store.next_pending((0, 0, 0)),
                    enrolled_at=BOUNDARY, trusted_authors=AUTHORS)
        self.assertEqual(self.github.writes, ["needs-design"])

    def test_background_read_reasons_follow_checkpoint_and_status_paths(self):
        for status, expected, reads, writes in (
            ("agent-ready", ["verify-checkpoint"], 2, []),
            ("needs-design", ["verify-status", "confirm-status"], 3, ["agent-ready"]),
        ):
            with self.subTest(status=status):
                self.store.enqueue(20, 7)
                self.github.snapshot.update(status=status, comments=[self.handoff()])
                with patch.object(self.github, "read", wraps=self.github.read) as read, \
                        patch("agf.issues.worker.background_reread", wraps=background_reread) as metric:
                    with worker_step("background", 20) as step:
                        result = self.run_worker()
                        step.finish(result)
                    self.assertEqual(result["kind"], "completed")
                    self.assertEqual(read.call_count, reads)
                    self.assertEqual([call.args[0] for call in metric.call_args_list], expected)
                    self.assertEqual(self.github.writes, writes)
                    self.assertEqual(self.store.get(20, 7)["comment_id"], 77)

    def test_already_projected_flow_keeps_checkpoint_unwritten_when_snapshot_changes(self):
        import sqlite3
        from contextlib import closing

        first = {**self.github.snapshot, "status": "agent-ready", "comments": [self.handoff()]}
        repository = 1441717950
        for number, case in enumerate(("edited-flow", "removed-flow", "reopen", "status", "generation"), start=71):
            with self.subTest(case=case):
                self.store.enable_scheduling()
                self.store.enqueue(repository, number)
                second = copy.deepcopy(first)
                if case == "edited-flow":
                    second["comments"][0]["body"] += " Zmieniono."
                elif case == "removed-flow":
                    second["comments"] = []
                elif case == "reopen":
                    second["latest_reopen"] = {"id": 80, "created_at": "2026-11-05T00:00:00Z"}
                elif case == "status":
                    second["status"] = "needs-design"

                snapshots = iter((first, second))

                def read_snapshot(*_):
                    snapshot = next(snapshots)
                    if snapshot is second and case == "generation":
                        self.store.enqueue(repository, number)
                    return snapshot

                row = self.store.get(repository, number)
                with patch.object(self.github, "read", side_effect=read_snapshot) as read:
                    result = process_one(self.store, self.github, row=row, enrolled_at=BOUNDARY,
                                         trusted_authors=AUTHORS)
                self.assertEqual(result["kind"], "rescan")
                self.assertEqual(read.call_count, 2)
                self.assertEqual(self.github.writes, [])
                row = self.store.get(repository, number)
                self.assertIsNone(row["comment_id"])
                self.assertEqual(row["completed_generation"], 0)
                with closing(sqlite3.connect(self.store.path)) as db:
                    self.assertIsNone(db.execute(
                        "SELECT 1 FROM workspace_ready WHERE repository_id=? AND issue_number=?",
                        (repository, number),
                    ).fetchone())

    def test_checkpoint_reader_only_handles_already_projected_background_status(self):
        self.store.enable_scheduling()
        for number, foreground, status, expected in (
            (81, False, "agent-ready", 1),
            (82, True, "agent-ready", 0),
            (83, False, "needs-design", 0),
        ):
            with self.subTest(foreground=foreground, status=status):
                self.store.enqueue(20, number, scan=not foreground)
                self.github.snapshot.update(status=status, comments=[self.handoff()])
                row = self.store.next_pending((0, 0, 0))
                self.assertEqual((row["issue_number"], row["foreground"]), (number, int(foreground)))
                with patch.object(self.github, "read_checkpoint", create=True,
                                  side_effect=lambda repo, issue, previous: self.github.read(repo, issue)) as reader:
                    result = process_one(self.store, self.github, row=row, enrolled_at=BOUNDARY,
                                         trusted_authors=AUTHORS)
                self.assertEqual(result["kind"], "completed")
                self.assertEqual(reader.call_count, expected)

    def test_read_failure_reports_stage_and_preserves_retry(self):
        self.store.enqueue(20, 7)
        def fail(*_args):
            raise GitHubRequestError('timeout')
        self.github.read = fail
        result = self.run_worker()
        self.assertEqual(result, {'kind': 'read-failed', 'stage': 'snapshot', 'cause': 'timeout'})
        self.assertEqual(self.store.get(20, 7)['retry_after'], self.now + 60)
        self.assertEqual(self.github.writes, [])

    def test_rate_limit_defers_persisted_work_until_deadline(self):
        self.store.enqueue(20, 7)
        original_read = self.github.read
        with patch.object(self.github, 'read', side_effect=GitHubRequestError('http-429', retry_seconds=181)) as read:
            self.assertEqual(self.run_worker()['cause'], 'http-429')
            self.assertEqual(self.store.get(20, 7)['retry_after'], self.now + 181)
            for elapsed in (1, 59, 60, 180):
                self.now = 1000 + elapsed
                self.assertEqual(self.run_worker()['kind'], 'idle')
            self.assertEqual(read.call_count, 1)
        self.now = 1181
        with patch.object(self.github, 'read', wraps=original_read) as read:
            self.assertEqual(self.run_worker()['kind'], 'completed')
            self.assertEqual(read.call_count, 1)
        self.assertEqual(self.github.writes, [])

    def test_reopened_archived_card_is_restored_then_projected_to_needs_design(self):
        self.github.snapshot.update({"status": "done", "archived_card": True,
                                     "item_id": "same-card", "project_id": "project",
                                     "latest_reopen": {"id": 90, "created_at": "2026-11-02T00:00:00Z"}})
        self.store.enqueue(20, 7)
        with patch("agf.issues.worker.background_reread", wraps=background_reread) as metric:
            self.assertEqual(self.run_worker()["kind"], "rescan")
        self.assertEqual([call.args[0] for call in metric.call_args_list],
                         ["verify-unarchive", "confirm-unarchive"])
        self.assertFalse(self.github.snapshot["archived_card"])
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["needs-design"])
        self.assertEqual(self.store.get(20, 7)["reopen_id"], 90)

    def test_closed_archived_card_is_not_restored_or_blocked(self):
        self.github.snapshot.update({"state": "CLOSED", "status": "done", "archived_card": True,
                                     "item_id": "same-card", "project_id": "project"})
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertTrue(self.github.snapshot["archived_card"])
        self.assertEqual(self.github.writes, [])

    def test_uncertain_unarchive_response_is_resolved_by_later_read(self):
        self.github.snapshot.update({"status": "done", "archived_card": True,
                                     "item_id": "same-card", "project_id": "project",
                                     "latest_reopen": {"id": 90, "created_at": "2026-11-02T00:00:00Z"}})
        def after_unarchive(*_):
            self.github.snapshot["archived_card"] = False
            raise TimeoutError("synthetic")
        self.github.unarchive = after_unarchive
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["stage"], "unarchive")
        self.now += 61
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["needs-design"])

    def test_second_read_failure_is_distinct_and_does_not_write(self):
        self.github.snapshot['comments'] = [self.handoff()]
        self.store.enqueue(20, 7)
        initial = self.github.read
        calls = 0
        def read(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError('secret content')
            return initial(*args)
        self.github.read = read
        result = self.run_worker()
        self.assertEqual(result, {'kind': 'read-failed', 'stage': 'verify-snapshot', 'cause': 'invalid-data'})
        self.assertEqual(self.github.writes, [])
        self.assertEqual(self.store.get(20, 7)['retry_after'], self.now + 60)

    def test_issue_change_on_verification_defers_without_write(self):
        self.github.snapshot['comments'] = [self.handoff()]
        self.store.enqueue(20, 7)
        initial = self.github.read
        calls = 0
        def read(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError('Issue changed during read')
            return initial(*args)
        self.github.read = read
        result = self.run_worker()
        self.assertEqual(result, {'kind': 'read-failed', 'stage': 'verify-snapshot', 'cause': 'issue-changed'})
        self.assertEqual(self.github.writes, [])
        self.assertEqual(self.store.get(20, 7)['retry_after'], self.now + 60)

    def test_pr_handoff_failure_is_distinct_without_leaking_exception(self):
        self.store.enqueue(20, 7)
        with patch('agf.issues.pr_handoff.process_pr_handoff', side_effect=RuntimeError('secret content')):
            result = process_one(self.store, self.github, enrolled_at=BOUNDARY, trusted_authors=AUTHORS,
                                 pr_flow={'enrolled_at': BOUNDARY, 'app_author_id': 10})
        self.assertEqual(result, {'kind': 'read-failed', 'stage': 'pr-handoff', 'cause': 'other'})
        self.assertEqual(self.github.writes, [])
        self.assertEqual(self.store.get(20, 7)['retry_after'], self.now + 60)

    def test_workspace_requires_confirmed_current_agf_handoff(self):
        import sqlite3
        from contextlib import closing
        import runpy
        sql = runpy.run_path(str(Path(__file__).resolve().parents[1]
                                 / "skills/github-flow/scripts/task.py"))["READY_SQL"]
        self.store.enable_scheduling()
        self.github.snapshot["comments"] = [self.handoff()]
        for repo, expected in ((20, []), (1441717950, [(1441717950, 7, 77)])):
            self.store.enqueue(repo, 7)
            self.assertEqual(self.run_worker()["kind"], "completed")
            with closing(sqlite3.connect(self.store.path)) as db:
                self.assertEqual(db.execute(sql).fetchall(), expected)
        self.store.enqueue(1441717950, 7)
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute(sql).fetchall(), [])
        self.github.snapshot["state"] = "CLOSED"
        self.run_worker()
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("SELECT * FROM workspace_ready").fetchall(), [])
        self.github.snapshot.update(state="OPEN", status="needs-design")
        projects = (1177770130, 1389497586, 1444254170, 1445437304, 1450293166, 1462623765, 1465201818, 1519280514)
        for repo in projects:
            self.store.enqueue(repo, 7)
            self.assertEqual(self.run_worker()["kind"], "completed")
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(sorted(db.execute(sql)), [(repo, 7, 77) for repo in projects])

    def test_handoff_updates_status_then_saves_checkpoint(self):
        self.github.snapshot["comments"] = [self.handoff()]
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready"])
        self.assertEqual(self.store.get(20, 7)["comment_id"], 77)
        self.assertIsNone(self.store.next_pending())

    def test_flow_handoff_projects_close_and_reopen_on_same_card(self):
        old = self.handoff()
        self.github.snapshot.update(comments=[old], item_id="same-card", project_id="project")
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready"])

        self.github.snapshot["state"] = "CLOSED"
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready", "done"])

        self.github.snapshot.update(state="OPEN", archived_card=True,
                                    latest_reopen={"id": 90, "created_at": "2026-11-03T00:00:00Z"})
        self.store.enqueue(20, 7)
        with patch.object(self.github, "unarchive", wraps=self.github.unarchive) as restore:
            self.assertEqual(self.run_worker()["kind"], "rescan")
            self.assertEqual(self.run_worker()["kind"], "completed")
            self.assertEqual(self.run_worker()["kind"], "completed")
        restore.assert_called_once_with(20, 7)
        self.assertEqual(self.github.snapshot["item_id"], "same-card")
        self.assertEqual(self.github.writes, ["agent-ready", "done", "needs-design"])
        self.assertEqual(self.store.get(20, 7)["reopen_id"], 90)

        fresh = self.handoff(91, when="2026-11-04T00:00:00Z")
        fresh["body"] = FLOW.replace("agent-ready", "review")
        self.github.snapshot["comments"].append(fresh)
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready", "done", "needs-design", "review"])
        self.assertEqual(self.store.get(20, 7)["comment_id"], 91)

    def test_lost_response_preserves_intent_and_recovers_from_observation(self):
        self.github.snapshot["comments"] = [self.handoff()]
        self.github.fail_after_write = True
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "write-uncertain")
        self.assertEqual(self.store.get(20, 7)["uncertain_comment_id"], 77)
        self.assertEqual(self.run_worker()["kind"], "idle")
        self.now = 1120
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready"])
        self.assertEqual(self.store.get(20, 7)["comment_id"], 77)

    def test_new_event_during_write_remains_pending(self):
        self.github.snapshot["comments"] = [self.handoff()]
        self.github.after_write = lambda: self.store.enqueue(20, 7)
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.store.next_pending()["generation"], 2)

    def test_changed_issue_yields_to_already_waiting_issue(self):
        self.github.snapshot["comments"] = [self.handoff()]
        self.store.enqueue(20, 7)
        self.store.enqueue(30, 8)
        read = self.github.read
        calls = 0
        def read_with_wakeup(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.store.enqueue(20, 7)
            return read(*args)
        self.github.read = read_with_wakeup
        self.assertEqual(self.run_worker()["kind"], "rescan")
        self.assertEqual(self.store.next_pending()["repository_id"], 30)

    def test_worker_uses_the_issue_selected_for_its_project_client(self):
        self.store.enqueue(20, 7)
        selected = self.store.next_pending()
        self.store.enqueue(10, 1)
        seen = []
        read = self.github.read
        def record_repo(repo, number):
            seen.append((repo, number))
            return read(repo, number)
        self.github.read = record_repo
        process_one(self.store, self.github, enrolled_at=BOUNDARY, trusted_authors=AUTHORS, row=selected)
        self.assertEqual(seen[0], (20, 7))

    def test_reopen_first_resets_then_processes_new_handoff(self):
        self.github.snapshot.update({"status": "smoke", "latest_reopen": {"id": 55, "created_at": "2026-11-02T10:00:00Z"},
                                     "comments": [self.handoff(77, "2026-11-02T11:00:00Z")]})
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["needs-design"])
        self.assertEqual(self.store.next_pending()["reopen_id"], 55)
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["needs-design", "agent-ready"])

    def test_removed_checkpoint_blocks_and_does_not_write(self):
        self.store.enqueue(20, 7)
        self.store.complete(20, 7, 1, comment_id=77, comment_digest=comment_digest(FLOW, "2026-11-02T00:00:00Z"))
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker(), {"kind": "blocked", "reason": "checkpoint-missing"})
        self.assertEqual(self.github.writes, [])
        self.assertEqual(self.store.errors()[0]["error_code"], "checkpoint-missing")

    def test_unconfirmed_old_status_waits_then_rechecks(self):
        self.github.snapshot["comments"] = [self.handoff()]
        self.store.enqueue(20, 7)
        self.store.begin_status_write(20, 7, 1, "agent-ready", comment_id=77, comment_digest=comment_digest(FLOW, "2026-11-02T00:00:00Z"))
        self.now = 1119
        self.assertEqual(self.run_worker()["kind"], "idle")
        self.assertEqual(self.github.writes, [])
        self.now = 1120
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["agent-ready"])

    def test_new_issue_waits_for_auto_add_then_is_put_in_needs_design(self):
        self.github.snapshot = {"complete": True, "missing_card": True, "state": "OPEN",
                                "created_at": "2026-11-02T00:00:00Z", "updated_at": "2026-11-02T00:00:00Z",
                                "comments": [], "latest_reopen": None}
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker()["kind"], "awaiting-card")
        self.assertEqual(self.github.added, 0)
        self.assertEqual(self.run_worker()["kind"], "idle")
        self.now += 60
        self.github.add_item(20, 7)  # GitHub's built-in workflow, not the controller
        self.assertEqual(self.run_worker()["kind"], "completed")
        self.assertEqual(self.github.writes, ["needs-design"])

    def test_older_issue_without_card_waits_for_github_auto_add(self):
        self.github.snapshot = {"complete": True, "missing_card": True, "state": "OPEN",
                                "created_at": "2026-10-02T00:00:00Z", "updated_at": "2026-10-02T00:00:00Z"}
        self.store.enqueue(20, 7)
        self.assertEqual(self.run_worker(), {"kind": "awaiting-card"})
        self.assertEqual(self.github.added, 0)

    def test_previously_seen_card_is_never_silently_recreated(self):
        self.store.enqueue(20, 7)
        self.store.complete(20, 7, 1)
        self.store.enqueue(20, 7)
        self.github.snapshot = {"complete": True, "missing_card": True, "state": "OPEN",
                                "created_at": "2026-11-02T00:00:00Z", "updated_at": "2026-11-02T00:00:00Z"}
        self.assertEqual(self.run_worker(), {"kind": "blocked", "reason": "existing-card-missing"})
        self.assertEqual(self.github.added, 0)


if __name__ == "__main__":
    unittest.main()
