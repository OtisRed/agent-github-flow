import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.admission.github import AdmissionReader
from agf.admission.runner import admission_step


class Gateway:
    def __init__(self, snapshots, *, fail_merge=False):
        self.snapshots = list(snapshots)
        self.merges = []
        self.published = []
        self.fail_merge = fail_merge

    def read_snapshot(self, _number):
        return self.snapshots.pop(0)

    def sync_status(self, _snapshot):
        return None

    def merge(self, number, sha, base):
        self.merges.append((number, sha, base))
        if self.fail_merge:
            raise TimeoutError()

    def publish(self, sha, verdict):
        self.published.append((sha, verdict))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        comment = "\n".join(("[REVIEW]", "Rola: agent-prowadzacy", "Commit: " + self.sha,
                             "Wynik: pozytywny", "Zakres: paths", "DA: checked missing data"))
        self.snapshot = {"complete": True, "protection": True, "checks": "success",
                         "pr": {"state": "open", "draft": False, "head_sha": self.sha,
                                "body": "Refs #42", "base_ref": "smoke", "base_sha": "b" * 40, "same_repository": True,
                                "auto_merge_enabled": False},
                         "issue": {"number": 42, "state": "open", "body": "Wymagane review: 1"},
                         "comments": [{"id": 1, "author_id": 7, "body": comment,
                                       "updated_at": "2026-11-07T00:00:00Z"}]}

    def run_step(self, first, second=None):
        gateway = Gateway([first] + ([second] if second is not None else []))
        return admission_step(gateway, 4, frozenset({7})), gateway.merges

    def test_merge_is_guarded_by_second_read_and_exact_head(self):
        result, merges = self.run_step(self.snapshot, copy.deepcopy(self.snapshot))
        self.assertEqual(result, "merge-requested")
        self.assertEqual(merges, [(4, self.sha, "b" * 40)])

    def test_changed_or_deleted_review_between_reads_prevents_merge(self):
        later = copy.deepcopy(self.snapshot)
        later["comments"] = []
        result, merges = self.run_step(self.snapshot, later)
        self.assertEqual(result, "missing-review-agent-prowadzacy")
        self.assertEqual(merges, [])

    def test_increased_requirement_between_reads_prevents_merge(self):
        later = copy.deepcopy(self.snapshot)
        later["issue"]["body"] = "Wymagane review: 2"
        result, merges = self.run_step(self.snapshot, later)
        self.assertEqual(result, "missing-review-subagent")
        self.assertEqual(merges, [])

    def test_positive_review_edited_between_reads_is_rechecked_later(self):
        later = copy.deepcopy(self.snapshot)
        later["comments"][0]["body"] += " again"
        result, merges = self.run_step(self.snapshot, later)
        self.assertEqual(result, "review-input-changed")
        self.assertEqual(merges, [])

    def test_new_head_without_review_prevents_merge(self):
        later = copy.deepcopy(self.snapshot)
        later["pr"]["head_sha"] = "b" * 40
        result, merges = self.run_step(self.snapshot, later)
        self.assertEqual(result, "missing-review-agent-prowadzacy")
        self.assertEqual(merges, [])

    def test_base_change_between_reads_prevents_merge(self):
        later = copy.deepcopy(self.snapshot)
        later["pr"]["base_sha"] = "c" * 40
        result, merges = self.run_step(self.snapshot, later)
        self.assertEqual(result, "review-input-changed")
        self.assertEqual(merges, [])

    def test_unprotected_pending_failed_or_unknown_checks_never_merge(self):
        for key, value in (("protection", False), ("checks", "pending"), ("checks", "failure"), ("checks", None)):
            snapshot = copy.deepcopy(self.snapshot)
            snapshot[key] = value
            _, merges = self.run_step(snapshot)
            self.assertFalse(merges)

    def test_protection_or_checks_regressing_after_green_first_read_prevents_merge(self):
        for key, value in (("protection", False), ("checks", "failure")):
            with self.subTest(key=key, value=value):
                later = copy.deepcopy(self.snapshot)
                later[key] = value
                result, merges = self.run_step(self.snapshot, later)
                self.assertEqual(result, "checks-or-protection-changed")
                self.assertEqual(merges, [])

    def test_previously_enabled_auto_merge_is_refused(self):
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["pr"]["auto_merge_enabled"] = True
        result, merges = self.run_step(snapshot)
        self.assertEqual(result, "unsupported-pr")
        self.assertFalse(merges)

    def test_verified_sync_publishes_check_without_merging(self):
        gateway = Gateway([self.snapshot])
        gateway.sync_status = lambda _snapshot: "sync-verified"
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "sync-verified")
        self.assertEqual(gateway.published, [(self.sha, "sync-verified")])
        self.assertEqual(gateway.merges, [])

    def test_sync_wait_does_not_publish_a_premature_failure(self):
        gateway = Gateway([self.snapshot])
        gateway.sync_status = lambda _snapshot: "sync-wait"
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "sync-wait")
        self.assertEqual(gateway.published, [])

    def test_closed_sync_is_skipped_before_any_verdict_or_write(self):
        closed = copy.deepcopy(self.snapshot)
        closed["pr"]["state"] = "closed"
        gateway = Gateway([closed])
        gateway.sync_status = lambda _snapshot: self.fail("Closed PR reached the sync classifier")
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "pr-closed")
        self.assertEqual(gateway.published, [])
        self.assertEqual(gateway.merges, [])

    def test_sync_that_closes_before_failure_is_published_is_skipped(self):
        closed = copy.deepcopy(self.snapshot)
        closed["pr"]["state"] = "closed"
        gateway = Gateway([self.snapshot, closed])
        gateway.sync_status = lambda _snapshot: "sync-invalid"
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "pr-closed")
        self.assertEqual(gateway.published, [])
        self.assertEqual(gateway.merges, [])

    def test_still_open_sync_with_wrong_parents_publishes_failure_only(self):
        first = copy.deepcopy(self.snapshot)
        main = "c" * 40
        first["pr"].update(head_ref=f"sync-main/{main}", author_id=12,
                           auto_merge_enabled=True, auto_merge_actor_id=12)
        gateway = Gateway([first, copy.deepcopy(first)])
        def transport(path, _token):
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": main}}, None
            self.assertTrue(path.endswith("/git/commits/" + self.sha))
            return {"parents": [{"sha": "d" * 40}, {"sha": main}]}, None

        reader = AdmissionReader(owner="owner", repository="repo", repository_id=20,
                                 token=lambda: "fixture", transport=transport, sync_bot_id=12)
        gateway.sync_status = reader.sync_status
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "sync-invalid")
        self.assertEqual(gateway.published, [(self.sha, "sync-invalid")])
        self.assertEqual(gateway.snapshots, [])
        self.assertEqual(gateway.merges, [])

    def test_changed_sync_verdict_between_reads_is_not_published(self):
        first = copy.deepcopy(self.snapshot)
        first["pr"].update(head_ref="sync-main/" + "c" * 40, author_id=12,
                           auto_merge_enabled=True, auto_merge_actor_id=12)
        second = copy.deepcopy(first)
        gateway = Gateway([first, second])
        events, verdicts = [], ["sync-invalid", "sync-verified"]
        read = gateway.read_snapshot

        def read_snapshot(number):
            snapshot = read(number)
            events.append(("read", id(snapshot)))
            return snapshot

        def sync_status(snapshot):
            events.append(("classify", id(snapshot)))
            return verdicts.pop(0)

        gateway.read_snapshot, gateway.sync_status = read_snapshot, sync_status
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "sync-changed")
        self.assertEqual(events, [("read", id(first)), ("classify", id(first)),
                                  ("read", id(second)), ("classify", id(second))])
        self.assertEqual(verdicts, [])
        self.assertEqual(gateway.snapshots, [])
        self.assertEqual(gateway.published, [])
        self.assertEqual(gateway.merges, [])

    def test_pr_closed_on_second_read_after_ready_does_not_merge(self):
        later = copy.deepcopy(self.snapshot)
        later["pr"]["state"] = "closed"
        gateway = Gateway([self.snapshot, later])
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "pr-closed")
        self.assertEqual(gateway.published, [(self.sha, "ready")])
        self.assertEqual(gateway.merges, [])
        self.assertEqual(gateway.snapshots, [])

    def test_head_changed_with_positive_review_and_green_checks_does_not_merge(self):
        new_sha = "c" * 40
        later = copy.deepcopy(self.snapshot)
        later["pr"]["head_sha"] = new_sha
        later["comments"][0]["body"] = later["comments"][0]["body"].replace(self.sha, new_sha)
        gateway = Gateway([self.snapshot, later])
        self.assertEqual(admission_step(gateway, 4, frozenset({7})), "head-changed")
        self.assertEqual(gateway.published, [(self.sha, "ready")])
        self.assertEqual(gateway.merges, [])
        self.assertEqual(gateway.snapshots, [])

    def test_timeout_does_not_retry_merge(self):
        gateway = Gateway([self.snapshot, copy.deepcopy(self.snapshot)], fail_merge=True)
        with self.assertRaises(TimeoutError):
            admission_step(gateway, 4, frozenset({7}))
        self.assertEqual(gateway.merges, [(4, self.sha, "b" * 40)])


if __name__ == "__main__":
    unittest.main()
