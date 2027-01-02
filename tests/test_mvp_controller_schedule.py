import importlib.util
import io
from contextlib import redirect_stdout, redirect_stderr
import os
import queue
import sys
import tempfile
import unittest
from collections import deque
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.controller.reconciliation import (
    ScanBacklog, drain_scan_results, initial_night, plan_maintenance, plan_work, record_candidates,
)


class DrainScanResultsTests(unittest.TestCase):
    def setUp(self):
        self.client = SimpleNamespace(scan_locators="old", closed_scan_nodes="old-closed")
        self.clients = {"r": (self.client,)}
        self.gate = SimpleNamespace(scan_locators={})
        self.other_gate = SimpleNamespace(scan_locators={})
        self.gates = {"r": self.gate, "other": self.other_gate}
        self.pending, self.backlog, self.q = {"r"}, ScanBacklog(), queue.SimpleQueue()

    def drain(self, collection_epoch=1, current_epoch=1):
        err = io.StringIO()
        with redirect_stderr(err):
            out = drain_scan_results(self.q, self.clients, self.pending, self.backlog,
                                     collection_epoch=collection_epoch, current_epoch=current_epoch,
                                     project_gates=self.gates)
        return out, err.getvalue()

    def test_stale_success_queues_without_hints_or_clearing_pending(self):
        self.q.put(("r", [5, 6], 1.0, "new", "new-closed"))
        out, err = self.drain(collection_epoch=1, current_epoch=2)
        self.assertIs(out, self.q)
        self.assertEqual(list(self.backlog.groups["r"]), [5, 6])
        self.assertEqual((self.client.scan_locators, self.client.closed_scan_nodes), ("old", "old-closed"))
        self.assertEqual(self.pending, {"r"})
        self.assertFalse(self.gate.scan_locators)
        self.assertIn("collection seconds=1.0", err)

    def test_current_success_updates_hints_and_resolves_pending(self):
        hints = {5: ("issue5", 41, "card5", "https://example.test/project")}
        self.q.put(("r", [5], 2.0, hints, {"issue5"}))
        self.drain()
        self.assertEqual((self.client.scan_locators, self.client.closed_scan_nodes), (hints, {"issue5"}))
        self.assertEqual(self.gate.scan_locators, hints)
        self.assertFalse(self.other_gate.scan_locators)
        self.assertFalse(hasattr(self.gate, "closed_scan_nodes"))
        self.gate.scan_locators.pop(5)
        self.assertIn(5, self.client.scan_locators)
        self.assertEqual(self.pending, set())

    def test_failure_keeps_pending_and_logs(self):
        self.q.put(("r", None, 3.0))
        out, err = self.drain()
        self.assertIs(out, self.q)
        self.assertEqual(self.pending, {"r"})
        self.assertFalse(self.backlog)
        self.assertIn("FLOW attention: reconciliation-failed", err)
        self.assertIn("collection seconds=3.0", err)

    def test_empty_queue_preserves_collection(self):
        out, err = self.drain()
        self.assertIs(out, self.q)
        self.assertEqual(err, "")

    def test_sentinel_finishes_without_consuming_later_entries(self):
        self.q.put(None)
        self.q.put(("r", [9], 1.0))
        out, _ = self.drain()
        self.assertIsNone(out)
        self.assertEqual(self.q.get_nowait(), ("r", [9], 1.0))
        self.assertFalse(self.backlog)


class ControllerScheduleTests(unittest.TestCase):
    def setUp(self):
        self.before = datetime(2026, 12, 16, 1, 59, 59)
        self.at = datetime(2026, 12, 16, 2)
        self.inputs = dict(last_night=initial_night(self.before), next_scan=160,
                           pending_scans=False, backup_pending=False, collecting=False, has_projects=True)

    def test_nightly_starts_at_two_even_before_retry_deadline_and_runs_once(self):
        before = plan_maintenance(self.before, 100, **self.inputs)
        self.assertFalse(before.nightly or before.backup or before.collect)
        at = plan_maintenance(self.at, 101, **self.inputs)
        self.assertTrue(at.nightly and at.backup and at.collect and at.advance_deadline)
        self.inputs.update(last_night=self.at.date(), next_scan=161)
        later = plan_maintenance(self.at, 102, **self.inputs)
        self.assertFalse(later.nightly or later.backup or later.collect)
        self.assertEqual(initial_night(self.at), self.at.date())

    def test_failed_backup_is_retried_at_deadline_and_does_not_block_collection(self):
        self.inputs.update(pending_scans=True, backup_pending=True)
        first = plan_maintenance(self.before, 160, **self.inputs)
        self.assertTrue(first.backup and first.collect and first.advance_deadline)
        self.inputs.update(next_scan=220, collecting=True)
        self.assertFalse(plan_maintenance(self.before, 219, **self.inputs).backup)
        retry = plan_maintenance(self.before, 220, **self.inputs)
        self.assertTrue(retry.backup)
        self.assertFalse(retry.collect or retry.advance_deadline)
        self.inputs.update(pending_scans=False, collecting=False)
        self.assertTrue(plan_maintenance(self.before, 220, **self.inputs).advance_deadline)

    def test_late_scan_keeps_candidates_but_cannot_complete_new_night(self):
        pending, backlog = {20}, deque()
        self.inputs["collecting"] = True
        nightly = plan_maintenance(self.at, 100, **self.inputs)
        self.assertTrue(nightly.nightly and nightly.backup)
        self.assertFalse(nightly.collect or nightly.advance_deadline)
        record_candidates(pending, backlog, collection_epoch=4, current_epoch=5,
                          repository_id=20, candidates=[17, 18])
        self.assertEqual(pending, {20})
        self.assertEqual(list(backlog), [(20, 17), (20, 18)])
        record_candidates(pending, backlog, collection_epoch=5, current_epoch=5,
                          repository_id=20, candidates=[19])
        self.assertEqual(pending, set())
        self.assertEqual(list(backlog), [(20, 17), (20, 18), (20, 19)])

    def test_ready_work_beats_scan_backlog_and_archive_waits_for_all_maintenance(self):
        state = dict(ready_issue=True, scan_backlog=True, pending_scans=True,
                     backup_pending=True, collecting=True)
        self.assertEqual(plan_work(**state), "issue")
        state["ready_issue"] = False
        self.assertEqual(plan_work(**state), "stage")
        state = dict.fromkeys(state, False)
        for key in ("pending_scans", "backup_pending", "collecting"):
            with self.subTest(key=key):
                self.assertEqual(plan_work(**dict(state, **{key: True})), "wait")
        self.assertEqual(plan_work(**state), "archive")


@unittest.skipUnless(os.name == "posix" and importlib.util.find_spec("cryptography"),
                     "POSIX and cryptography required")
class NightlyControllerTests(unittest.TestCase):
    def test_backup_retry_and_nightly_scan_complete_before_archive(self):
        actions = self.run_night()
        self.assertEqual(actions, [
            (0, "backup"), (0, "collect"), (1, "backup"), (1, "queue 17"),
            (2, "backup"), (3, "collect"), (3, "queue 21"), (4, "queue 18"), (4, "plan archive"),
            (4, "archive lock busy"), (5, "archive"), (5, "requeue 19"),
        ])

    def test_archive_processes_only_one_card_per_turn(self):
        actions = self.run_night(two_candidates=True)
        self.assertEqual(actions[-5:], [
            (4, "archive lock busy"), (5, "archive"), (5, "requeue 19"),
            (6, "archive"), (6, "requeue 22"),
        ])

    def test_queue_report_runs_once_when_minute_elapses_during_cooldown(self):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            self.run_night(report_due=True)
        reports = [line for line in out.getvalue().splitlines() if line.startswith("FLOW queue:")]
        self.assertEqual(len(reports), 1)
        self.assertIn("size=0 oldest_known_seconds=0 unknown_age=0", reports[0])

    def test_archive_retries_only_before_write_after_cooldown(self):
        for stage in ("plan", "read", "verify", "evidence", "mutation", "confirm"):
            with self.subTest(stage=stage), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                actions = self.run_night(stage)
                archived = [tick for tick, action in actions if action == "archive"]
                if stage in ("mutation", "confirm"):
                    self.assertEqual(archived, [5])
                    self.assertIn("archive-unconfirmed", err.getvalue())
                    self.assertIn("nightly failed", out.getvalue())
                    self.assertNotIn("requeue 19", [action for _, action in actions])
                else:
                    self.assertEqual(archived, [6] if stage == "plan" else [5, 7])
                    self.assertEqual([a for _, a in actions].count("requeue 19"), 1)
                    self.assertIn("archive-deferred stage=" + stage, out.getvalue())
                    self.assertIn("nightly complete", out.getvalue())
                    self.assertNotIn("FLOW attention: archive", err.getvalue())

    def test_failed_initial_enqueue_resumes_same_candidate_before_archive(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            actions = self.run_night(fail_first_enqueue=True)
        attempts = [(tick, action) for tick, action in actions if action.startswith("queue 17")]
        self.assertEqual([action for _, action in attempts], ["queue 17 failed", "queue 17"])
        self.assertLess(attempts[0][0], attempts[1][0])
        self.assertEqual(err.getvalue().count("FLOW attention: reconciliation-failed"), 1)
        queued = [action for _, action in actions if action.startswith("queue ") and not action.endswith("failed")]
        self.assertEqual(sorted(queued), ["queue 17", "queue 18", "queue 21"])
        archive_ticks = [tick for tick, action in actions if action in ("plan archive", "archive")]
        self.assertTrue(archive_ticks)
        self.assertGreater(min(archive_ticks), attempts[1][0])
        self.assertEqual([a for _, a in actions].count("requeue 19"), 1)

    def run_night(self, interruption=None, *, report_due=False, two_candidates=False, fail_first_enqueue=False):
        from agf.archive import nightly as archive_nightly, policy as archive_policy
        from mvp_errors import GitHubRequestError
        import agf.controller.service as mvp_service

        startup_results = queue.SimpleQueue()
        actions = []
        tick = -1
        paused_until = -1
        stop = Mock()
        signal = Mock()
        server = Mock()
        thread = Mock()
        store = Mock()
        store.release_binding.return_value = None
        store.next_pending.return_value = None
        store.queue_stats.return_value = (0, 0, 0)

        def next_tick():
            nonlocal tick
            tick += 1
            if tick == 1:  # Startup results arrive just after the night changes.
                startup_results.put((20, [17, 21], 0))
                startup_results.put(None)
            return tick == (9 if interruption or fail_first_enqueue else 7 if two_candidates else 6)

        def now(_zone):
            return datetime(2026, 12, 16, 1, 59, 59) if tick < 1 else datetime(2026, 12, 16, 2, 0, tick)

        def backup():
            actions.append((tick, "backup"))
            if tick == 1:
                raise OSError("synthetic backup error")

        def collect(_store, _clients, repositories, _stop, *, startup):
            self.assertEqual(startup, tick == 0)
            self.assertEqual(repositories, [20])
            actions.append((tick, "collect"))
            if tick == 0:
                return startup_results
            nightly_results = queue.SimpleQueue()
            nightly_results.put((20, [18], 0))
            nightly_results.put(None)
            return nightly_results

        def archive_candidates(_client, _now):
            nonlocal paused_until
            actions.append((tick, "plan archive"))
            if interruption == "plan" and tick == 4:
                paused_until = tick + 1
                raise GitHubRequestError("http-429", retry_seconds=1)
            return [(19,), (22,)] if two_candidates else [(19,)]

        def archive_one(_client, candidate, _now, *, evidence, progress):
            nonlocal paused_until
            self.assertEqual(candidate, (22,) if two_candidates and tick == 6 else (19,))
            actions.append((tick, "archive"))
            if tick == 5 and interruption and interruption != "plan":
                paused_until = tick + 1
                progress.stage = interruption
                if interruption == "evidence":
                    return "evidence-unavailable"
                raise GitHubRequestError("http-429", retry_seconds=1)
            return "changed"

        real_lock = mvp_service._lock

        def lock(path):
            if path.endswith(".archive.lock") and tick == 4:
                actions.append((tick, "archive lock busy"))
                raise BlockingIOError
            return real_lock(path)

        stop.is_set.side_effect = next_tick
        store.backup.side_effect = backup
        enqueue_failures = [17] if fail_first_enqueue else []

        def enqueue(_repo, number, **kwargs):
            if number in enqueue_failures:  # Fail before anything is persisted.
                enqueue_failures.remove(number)
                actions.append((tick, f"queue {number} failed"))
                raise OSError("synthetic enqueue error")
            actions.append((tick, f"queue {number}"))

        store.enqueue.side_effect = enqueue
        store.enqueue_now.side_effect = lambda _repo, number: actions.append((tick, f"requeue {number}"))
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.sqlite"
            state.touch(mode=0o600)
            config = dict(state_path=str(state), webhook_secret_path="synthetic", project_token_path="synthetic",
                          app_key_path="synthetic", port=1, app_id=9, installation_id=10, archive_enabled=True,
                          projects=[dict(repository_id=20, owner="Owner", repository="Project",
                                         project_owner="Owner", project_number=3, trusted_author_ids=[10],
                                         enrolled_at="2026-11-01T00:00:00Z", promotion_mode="paused")])
            # At tick 2 the backlog must not advance during the API cooldown.
            limits = SimpleNamespace(issue_reads_paused=lambda: tick == 2 or tick <= paused_until)
            clock = SimpleNamespace(monotonic=lambda: 60 if report_due and tick >= 2 else max(0, tick))
            threads = SimpleNamespace(Event=Mock(side_effect=[stop, Mock()]), Thread=Mock(return_value=thread))
            with (patch.object(archive_policy, "rate_limits", limits),
                  patch.multiple(archive_nightly, archive_candidates=archive_candidates, archive_one=archive_one, rate_limits=limits),
                  patch.multiple(mvp_service, time=clock, rate_limits=limits, datetime=SimpleNamespace(now=now), threading=threads,
                                signal=signal, Store=Mock(return_value=store), AppToken=Mock(),
                                GitHub=Mock(), build_readers=Mock(return_value={}),
                                read_private_file=Mock(return_value=b"synthetic-token"), load_app_private_key=Mock(),
                                make_server=Mock(return_value=server), collect_in_background=collect,
                                _lock=lock)):
                mvp_service.run(config)

        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        thread.join.assert_called_once_with(timeout=10)
        return actions


@unittest.skipUnless(os.name == "posix" and importlib.util.find_spec("cryptography"),
                     "POSIX and cryptography required")
class ForegroundLatencyDuringScanTests(unittest.TestCase):
    STEP_SECONDS = 5
    ELAPSED_AT_ARRIVAL = 2

    def test_fresh_event_at_loop_boundary_does_not_wait_behind_scan(self):
        for size in (0, 1200):
            with self.subTest(size=size):
                self.assertEqual(self.measure(size), (0, 0))

    def test_fresh_event_waits_only_for_running_step_to_finish(self):
        for size in (1, 1200):
            with self.subTest(size=size):
                self.assertEqual(self.measure(size, during_step=True),
                                 (self.STEP_SECONDS - self.ELAPSED_AT_ARRIVAL, 1))

    def measure(self, candidates, *, during_step=False):
        import agf.controller.service as mvp_service
        from agf.controller.store import Store

        clock = [0.0]
        steps, fresh = [], {}
        stop = Mock()
        stop.is_set.side_effect = lambda: "latency" in fresh or stop.is_set.call_count > 100

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.sqlite"
            Store(state).initialize()
            store = Store(state, clock=lambda: clock[0])

            def collect(*_args, **_kwargs):
                results = queue.SimpleQueue()
                results.put((20, list(range(1000, 1000 + candidates)), 0))
                results.put(None)
                return results

            def inject():
                store.enqueue(20, 7)
                fresh.update(at=clock[0], prior=len(steps))

            def process_one(store_, _client, *, row, **_kwargs):
                duration = self.STEP_SECONDS
                if row["issue_number"] == 7:
                    fresh.update(latency=clock[0] - fresh["at"], prior_steps=len(steps) - fresh["prior"])
                elif during_step and "at" not in fresh:
                    clock[0] += self.ELAPSED_AT_ARRIVAL
                    duration -= self.ELAPSED_AT_ARRIVAL
                    inject()
                steps.append(row["issue_number"])
                clock[0] += duration
                store_.complete(row["repository_id"], row["issue_number"], row["generation"])
                return {"kind": "completed"}

            stop.wait.return_value = False
            real_next = store.next_pending

            def next_pending(rotation=None):
                if not during_step and "at" not in fresh and len(steps) == min(3, candidates):
                    inject()
                return real_next(rotation)

            store.next_pending = next_pending
            config = dict(state_path=str(state), webhook_secret_path="s", project_token_path="s", app_key_path="s",
                          port=1, app_id=9, installation_id=10,
                          projects=[dict(repository_id=20, owner="O", repository="P", project_owner="O",
                                         project_number=3, trusted_author_ids=[10],
                                         enrolled_at="2026-11-01T00:00:00Z", promotion_mode="paused")])
            limits = SimpleNamespace(issue_reads_paused=lambda: False)
            threads = SimpleNamespace(Event=Mock(side_effect=[stop, Mock()]), Thread=Mock())
            with (redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
                  patch.multiple(mvp_service, time=SimpleNamespace(monotonic=lambda: clock[0]),
                                 rate_limits=limits, threading=threads, signal=Mock(),
                                 Store=Mock(return_value=store), AppToken=Mock(), GitHub=Mock(),
                                 build_readers=Mock(return_value={}), read_private_file=Mock(return_value=b"t"),
                                 load_app_private_key=Mock(), make_server=Mock(), collect_in_background=collect,
                                 process_one=process_one)):
                mvp_service.run(config)

        self.assertIn("latency", fresh, "fresh event never served")
        return fresh["latency"], fresh["prior_steps"]


if __name__ == "__main__":
    unittest.main()
