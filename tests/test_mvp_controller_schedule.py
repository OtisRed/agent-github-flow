import sys
import unittest
from collections import deque
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mvp_scan import initial_night, plan_maintenance, plan_work, record_candidates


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


if __name__ == "__main__":
    unittest.main()
