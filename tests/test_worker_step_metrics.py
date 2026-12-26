import sys
import threading
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import request_counts as rc
from mvp_errors import GitHubRequestError


def call(result="ok"):
    with rc.measure(None, "issue"):
        if result != "ok":
            raise GitHubRequestError(result)


def flush():
    buf = StringIO()
    with redirect_stderr(buf):
        rc.report()
    return buf.getvalue().splitlines()


def swallow(result):
    try:
        call(result)
    except GitHubRequestError:
        pass


class WorkerStepMetrics(unittest.TestCase):
    def setUp(self):
        flush()

    def test_outcomes_counts_and_flush(self):
        for kind in ("completed", "completed", "rescan", "read-failed"):
            with rc.worker_step("event", 7) as step:
                call()
                swallow("rate-deferred")
                step.finish({"kind": kind, "cause": "secret-ish"})
        with rc.worker_step("background", 7) as step:
            step.finish({"kind": ["unbounded"]})
        lines = flush()
        steps = [l for l in lines if l.startswith("FLOW worker-steps")]
        self.assertIn("FLOW worker-steps: work=event repo=7 outcome=completed steps=2 attempts=2 deferred=2", steps)
        self.assertIn("FLOW worker-steps: work=event repo=7 outcome=read-failed steps=1 attempts=1 deferred=1", steps)
        self.assertIn("FLOW worker-steps: work=background repo=7 outcome=other steps=1 attempts=0 deferred=0", steps)
        self.assertEqual(len(steps), 4)
        self.assertFalse(any("secret-ish" in line or "unbounded" in line for line in lines))
        req = [l for l in lines if l.startswith("FLOW requests")]
        self.assertIn("FLOW requests: work=event repo=7 credential=unclassified resource=issue result=ok attempts=4 deferred=0", req)
        self.assertIn("FLOW requests: work=event repo=7 credential=unclassified resource=issue result=rate-deferred attempts=0 deferred=4", req)
        self.assertEqual(flush(), [])

    def test_error_recorded_once_and_propagates(self):
        with self.assertRaises(KeyError):
            with rc.worker_step("event", 3) as step:
                call()
                step.finish({"kind": "completed"})
                raise KeyError("x")
        self.assertEqual([l for l in flush() if "worker-steps" in l],
                         ["FLOW worker-steps: work=event repo=3 outcome=error steps=1 attempts=1 deferred=0"])

    def test_scope_isolation(self):
        call()  # outside any step
        with rc.worker_step("event", 5) as step:
            thread = threading.Thread(target=call)
            thread.start()
            thread.join()
            for work in ("admission", "scan", "deployment"):
                with rc.request_scope(work, 5):
                    call()
            with rc.request_scope("event", 9):
                call()
            with rc.worker_step("background", 5) as inner:
                call()
                inner.finish({"kind": "completed"})
            call()
            step.finish({"kind": "rescan"})
        lines = flush()
        steps = [line for line in lines if line.startswith("FLOW worker-steps:")]
        self.assertTrue(any("work=admission repo=5" in line for line in lines))
        self.assertTrue(any("work=event repo=9" in line for line in lines))
        self.assertEqual(sorted(steps), sorted([
            "FLOW worker-steps: work=background repo=5 outcome=completed steps=1 attempts=1 deferred=0",
            "FLOW worker-steps: work=event repo=5 outcome=rescan steps=1 attempts=1 deferred=0"]))


    def test_completed_background_cost_splits_reads_and_attempted_writes(self):
        with rc.worker_step("background", 7) as step:
            rc.record_snapshot_read()
            call()
            with rc.request_scope("scan", 7):
                rc.record_snapshot_read()
                rc.record_write_attempt()
                call()
            step.finish({"kind": "completed"})
        with rc.worker_step("background", 7) as step:
            rc.record_snapshot_read()
            call()
            rc.record_write_attempt()
            swallow("rate-deferred")
            rc.record_snapshot_read()
            call()
            step.finish({"kind": "completed"})
        with rc.worker_step("event", 7) as step:
            rc.record_snapshot_read()
            rc.record_write_attempt()
            call()
            step.finish({"kind": "completed"})
        lines = flush()
        self.assertIn("FLOW worker-steps: work=background repo=7 outcome=completed "
                      "steps=2 attempts=3 deferred=1", lines)
        self.assertEqual([line for line in lines if line.startswith("FLOW background-steps:")], [
            "FLOW background-steps: repo=7 outcome=completed write=none steps=1 attempts=1 deferred=0 snapshots=1",
            "FLOW background-steps: repo=7 outcome=completed write=attempted steps=1 attempts=2 deferred=1 snapshots=2",
        ])
        self.assertEqual(flush(), [])


    @patch("request_counts.monotonic_ns", side_effect=[0, 3_000_000, 5_000_000, 9_000_000, 12_000_000, 17_000_000])
    def test_repeat_reads_count_only_marked_cost_even_when_deferred(self, clock):
        with rc.worker_step("background", 7) as step:
            call()
            with rc.background_reread("verify-checkpoint"):
                call()
                with rc.request_scope("scan", 7):
                    call()
            with rc.background_reread("verify-checkpoint"):
                call()
                swallow("rate-deferred")
            step.finish({"kind": "completed"})
        with rc.worker_step("background", 7) as step:
            with self.assertRaises(GitHubRequestError):
                with rc.background_reread("verify-status"):
                    call("rate-deferred")
            step.finish({"kind": "read-failed"})
        with rc.worker_step("event", 7):
            with rc.background_reread("verify-status"):
                call()
        self.assertEqual([line for line in flush() if line.startswith("FLOW background-rereads:")], [
            "FLOW background-rereads: repo=7 reason=verify-checkpoint outcome=completed "
            "reads=2 attempts=2 deferred=1 elapsed_ms=7.000",
            "FLOW background-rereads: repo=7 reason=verify-status outcome=read-failed "
            "reads=1 attempts=0 deferred=1 elapsed_ms=5.000",
        ])
        self.assertEqual(flush(), [])

if __name__ == "__main__":
    unittest.main()
