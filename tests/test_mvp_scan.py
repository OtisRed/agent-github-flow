import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mvp_rate_limits import Credential, RateLimits
from agf.controller.reconciliation import Rotation, ScanBacklog, collect_in_background, record_candidates, stage_one
from agf.controller.store import Store


class ScanQueueTests(unittest.TestCase):
    def test_progress_distinguishes_unstaged_scan_from_empty_sqlite_queue(self):
        from agf.controller.reconciliation import queue_report
        from unittest.mock import Mock
        backlog = ScanBacklog()
        backlog.extend([(1, 123456), (1, 2), (2, 1)])
        store = Mock()
        store.enqueue.side_effect = OSError()
        with self.assertRaises(OSError):
            stage_one(store, backlog)
        self.assertEqual(queue_report((0, 0, 0), backlog, {3}, True),
                         "FLOW queue: size=0 oldest_known_seconds=0 unknown_age=0 "
                         "scan_waiting=3 scan_projects_pending=1 scan_collecting=1")
        store.enqueue.side_effect = None
        for left in (2, 1, 0):
            stage_one(store, backlog)
            self.assertEqual(backlog.pending_count(), left)
        self.assertIn("scan_waiting=0 scan_projects_pending=0 scan_collecting=0",
                      queue_report((1, 12, 0), backlog, set(), False))

    def test_receipt_requires_same_generation_and_expires_after_one_day(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite"
            store = Store(path, clock=lambda: 10)
            store.initialize()
            store.enable_scheduling()
            store.enqueue(1, 7, scan=True)
            self.assertEqual(store.startup_proofs(1), {})
            store.complete(1, 7, 1, scan_version="a"*64)
            reopened = Store(path, clock=lambda: 11)
            reopened.enable_scheduling()
            self.assertEqual(reopened.startup_proofs(1), {7: "a"*64})
            reopened.clock = lambda: 86410
            self.assertEqual(reopened.startup_proofs(1), {})
            store.enqueue(1, 7)
            self.assertEqual(store.startup_proofs(1), {})
            store.enqueue(1, 7)
            store.complete(1, 7, 2, scan_version="b"*64)
            self.assertEqual(store.startup_proofs(1), {})
            self.assertEqual(store.next_pending()["generation"], 3)

    def test_startup_forwards_proofs_but_nightly_does_not(self):
        from unittest.mock import Mock
        store = Mock()
        store.known_issue_numbers.return_value = {7}
        store.startup_proofs.return_value = {7: "a"*64}
        client = Mock(scan_locators={}, closed_scan_nodes=set())
        client.reconciliation_candidates.return_value = []
        for startup in (True, False):
            result = collect_in_background(store, {1: (client, "boundary")}, [1],
                                           threading.Event(), startup=startup)
            self.assertEqual(result.get(timeout=2)[:2], (1, []))
            self.assertIsNone(result.get(timeout=2))
            expected = {"proofs": {7: "a"*64}} if startup else {}
            client.reconciliation_candidates.assert_called_with("boundary", {7}, **expected)
        store.startup_proofs.assert_called_once_with(1)

    def test_collection_failure_does_not_prevent_next_project(self):
        class Client:
            def __init__(self, result):
                self.result = result

            def reconciliation_candidates(self, *_args):
                if isinstance(self.result, Exception):
                    raise self.result
                return self.result

        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.sqlite")
            store.initialize()
            clients = {1: (Client(ValueError("private detail")), "boundary"),
                       2: (Client([8]), "boundary")}
            results = collect_in_background(store, clients, [1, 2], threading.Event())
            first = results.get(timeout=2)
            second = results.get(timeout=2)
            self.assertEqual(first[:2], (1, None))
            self.assertEqual(second[:2], (2, [8]))
            self.assertIsNone(results.get(timeout=2))

    def test_live_event_keeps_fifo_position_ahead_of_unstaged_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.sqlite")
            store.initialize()
            backlog = ScanBacklog()
            backlog.extend([(1, 1), (1, 2), (1, 3)])
            stage_one(store, backlog)
            first = store.next_pending()
            store.enqueue(2, 4)  # Arrives while the first scan issue is being processed.
            store.complete(1, 1, first["generation"])
            stage_one(store, backlog)
            self.assertEqual((store.next_pending()["repository_id"], store.next_pending()["issue_number"]), (2, 4))
            current = store.next_pending()
            store.complete(2, 4, current["generation"])
            self.assertEqual(store.next_pending()["issue_number"], 2)

    def test_stages_head_then_removes_it_after_successful_write(self):
        from unittest.mock import Mock

        backlog = ScanBacklog()
        backlog.extend([(1, 2), (2, 1)])

        def persist(repo, number, *, scan):
            self.assertTrue(scan)
            self.assertEqual(backlog.peek(), (repo, number))

        store = Mock()
        store.enqueue.side_effect = persist
        stage_one(store, backlog)
        store.enqueue.assert_called_once_with(1, 2, scan=True)
        self.assertEqual(backlog.peek(), (2, 1))

    def test_failed_enqueue_keeps_candidate_for_retry(self):
        class Failing:
            def enqueue(self, *_args, **kwargs):
                raise RuntimeError("synthetic failure")
        backlog = ScanBacklog()
        backlog.extend([(1, 2)])
        with self.assertRaises(RuntimeError):
            stage_one(Failing(), backlog)
        self.assertEqual(backlog.peek(), (1, 2))

    def test_overlapping_scan_epochs_stage_each_waiting_card_once(self):
        from unittest.mock import Mock

        backlog = ScanBacklog()
        pending = {1, 2}
        record_candidates(pending, backlog, collection_epoch=1, current_epoch=2,
                          repository_id=1, candidates=[1, 2])
        record_candidates(pending, backlog, collection_epoch=2, current_epoch=2,
                          repository_id=2, candidates=[1, 6])
        record_candidates(pending, backlog, collection_epoch=2, current_epoch=2,
                          repository_id=1, candidates=[1, 2, 3])
        self.assertEqual(backlog.pending_count(), 5)
        store = Mock()
        store.enqueue.side_effect = OSError("synthetic enqueue failure")
        with self.assertRaises(OSError):
            stage_one(store, backlog)
        backlog.extend([(1, 1)])
        self.assertEqual((backlog.peek(), backlog.pending_count()), ((1, 1), 5))

        store.enqueue.side_effect = None
        stage_one(store, backlog)
        backlog.extend([(1, 1), (1, 2)])
        while backlog:
            stage_one(store, backlog)
        self.assertEqual([entry.args for entry in store.enqueue.call_args_list],
                         [(1, 1), (1, 1), (2, 1), (1, 2), (2, 6), (1, 3), (1, 1)])


class QueueSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state.sqlite"
        self.store = Store(self.path, clock=lambda: self.now)
        self.store.initialize()
        self.rotation = Rotation()

    def restart(self):
        self.store = Store(self.path, clock=lambda: self.now)
        self.store.enable_scheduling()
        self.rotation = Rotation()

    def take(self):
        row = self.store.next_pending(self.rotation.selection())
        self.rotation.served(row)
        key = row["repository_id"], row["issue_number"]
        self.store.complete(*key, row["generation"])
        return key

    def test_limit_backlog_restart_and_live_event(self):
        self.restart()
        for number in range(1, 353):
            self.store.enqueue(10, number, scan=True)
            self.store.defer(10, number, seconds=530)
        self.now += 531
        self.store.enqueue(20, 454)
        self.assertEqual(self.store.next_pending()["repository_id"], 10)
        self.restart()
        self.assertEqual(self.store.queue_stats(), (353, 531, 0))
        self.assertEqual(self.take(), (20, 454))
        self.assertEqual(self.take(), (10, 1))
        self.assertEqual(self.store.queue_stats(), (351, 531, 0))

    def test_legacy_rows_and_promotion_preserve_delay_and_generation(self):
        self.store.enqueue(10, 1)
        self.store.enqueue(10, 2)
        self.restart()
        self.assertEqual(self.store.queue_stats(), (2, 0, 2))
        self.store.defer(10, 2, seconds=60)
        self.store.enqueue(10, 2)
        self.store.enqueue(10, 2, scan=True)
        self.assertEqual(self.take(), (10, 1))
        self.assertIsNone(self.store.next_pending(self.rotation.selection()))
        self.now += 60
        row = self.store.next_pending(self.rotation.selection())
        self.assertEqual((row["foreground"], row["generation"]), (1, 3))
        self.store.enqueue(10, 2)
        self.store.complete(10, 2, 3)
        self.assertEqual(self.store.queue_stats(), (1, 60, 0))
        self.assertEqual(self.take(), (10, 2))
        self.assertEqual(self.store.queue_stats(), (0, 0, 0))

    def test_round_robin_in_both_classes_and_bounded_scan_wait(self):
        self.restart()
        for repo in [10, 20, 30]:
            for number in range(1, 6):
                self.store.enqueue(repo, number, scan=number > 3)
        self.assertEqual([self.take() for _ in range(12)], [
            (10, 1), (20, 1), (30, 1), (10, 4),
            (10, 2), (20, 2), (30, 2), (20, 4),
            (10, 3), (20, 3), (30, 3), (30, 4)])

    def test_scan_groups_rotate_before_durable_enqueue(self):
        self.restart()
        backlog = ScanBacklog()
        backlog.extend([(10, 1), (10, 2), (20, 1), (20, 2)])
        for expected in [(10, 1), (20, 1), (10, 2), (20, 2)]:
            stage_one(self.store, backlog)
            self.assertEqual(self.take(), expected)
        self.assertFalse(backlog)

    def test_only_confirmed_relevant_limits_pause_reads(self):
        limits = RateLimits(clock=lambda: self.now, monotonic=lambda: self.now)
        app = Credential("fixture", "app-installation")
        limits.response(app, "core", 403, {})
        self.assertFalse(limits.issue_reads_paused())
        limits.response(app, "search", 403, {"X-RateLimit-Remaining": "0"})
        self.assertFalse(limits.issue_reads_paused())
        limits.response(app, "core", 403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1530"})
        self.assertTrue(limits.issue_reads_paused())
        self.now += 531
        with limits.attempt(app, "core"):
            self.assertTrue(limits.issue_reads_paused())
        self.assertFalse(limits.issue_reads_paused())
        limits.response(Credential("fixture", "project-pat"), "graphql", 429, {"Retry-After": "30"})
        self.assertTrue(limits.issue_reads_paused())
