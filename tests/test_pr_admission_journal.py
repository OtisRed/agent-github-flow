import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.admission.journal import CiRetryJournal, MergeJournal
from agf.controller.store import Store


class CiRetryJournalTests(unittest.TestCase):
    def test_retry_reservation_survives_restart_and_is_per_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "state.sqlite")
            store.initialize()
            journal = CiRetryJournal(store)
            journal.initialize()
            self.assertTrue(journal.reserve(20, 4, 19, 1))
            restarted = CiRetryJournal(Store(store.path))
            restarted.initialize()
            self.assertFalse(restarted.reserve(20, 4, 19, 1))
            self.assertFalse(restarted.reserve(20, 5, 19, 1))
            self.assertTrue(restarted.reserve(20, 4, 19, 2))

    def test_missing_database_and_invalid_identifiers_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "absent.sqlite"
            with self.assertRaises(Exception):
                CiRetryJournal(Store(path)).initialize()
            self.assertFalse(path.exists())
            store = Store(path)
            store.initialize()
            journal = CiRetryJournal(store)
            journal.initialize()
            with self.assertRaises(ValueError):
                journal.reserve(20, 4, 19, 0)


@unittest.skipUnless(os.name == "posix", "POSIX private state is required")
class JournalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        os.chmod(self.directory.name, 0o700)
        self.journal = MergeJournal(self.directory.name, 20)

    def test_marker_survives_new_instance_and_refuses_second_attempt(self):
        self.journal.begin(4, "a" * 40)
        restarted = MergeJournal(self.directory.name, 20)
        self.assertEqual(restarted.pending(), [(4, "a" * 40)])
        with self.assertRaises(FileExistsError):
            restarted.begin(4, "a" * 40)
        restarted.confirm_merged(4)
        restarted.begin(4, "b" * 40)

    def test_lost_merge_response_is_reconciled_after_restart_without_second_write(self):
        from mvp_errors import GitHubRequestError
        from agf.admission.github import AdmissionReader

        sha, base = "a" * 40, "b" * 40
        pr = {"number": 4, "state": "open", "draft": False, "auto_merge": None, "node_id": "PR_fixture",
              "head": {"sha": sha, "repo": {"id": 20}},
              "base": {"ref": "smoke", "sha": base, "repo": {"id": 20}}}
        mutations = []
        interrupted_readback = False

        def transport(path, token, *, body=None):
            if path == "/graphql":
                mutations.append(body["variables"])
                raise GitHubRequestError("timeout")
            self.assertEqual(path, "/repos/owner/repo/pulls/4")
            self.assertIsNone(body)
            if interrupted_readback:
                raise GitHubRequestError("network")
            return pr, None

        def reader(journal):
            return AdmissionReader(owner="owner", repository="repo", repository_id=20,
                                   token=lambda: "fixture", transport=transport, journal=journal)

        with self.assertRaises(GitHubRequestError):
            reader(self.journal).merge(4, sha, base)
        restarted = MergeJournal(self.directory.name, 20)
        gateway = reader(restarted)
        self.assertEqual(restarted.pending(), [(4, sha)])
        with self.assertRaises(FileExistsError):
            gateway.merge(4, sha, base)
        interrupted_readback = True
        with self.assertRaises(GitHubRequestError):
            gateway.reconcile_merges()
        self.assertEqual(restarted.pending(), [(4, sha)])
        interrupted_readback = False
        pr.update(state="closed", merged=True)
        pr["head"]["sha"] = "c" * 40
        self.assertEqual(gateway.reconcile_merges(), 1)
        self.assertEqual(restarted.pending(), [(4, sha)])
        pr["head"]["sha"] = sha
        self.assertEqual(gateway.reconcile_merges(), 0)
        self.assertEqual(gateway.reconcile_merges(), 0)
        self.assertEqual(restarted.pending(), [])
        self.assertEqual(mutations, [{"id": "PR_fixture", "sha": sha}])

    def test_acknowledged_merge_with_open_readback_stays_pending_without_second_write(self):
        from agf.admission.github import AdmissionReader

        sha, base = "a" * 40, "b" * 40
        pr = {"number": 4, "state": "open", "draft": False, "auto_merge": None, "node_id": "PR_fixture",
              "head": {"sha": sha, "repo": {"id": 20}},
              "base": {"ref": "smoke", "sha": base, "repo": {"id": 20}}}
        mutations = []

        def transport(path, token, *, body=None):
            if path == "/graphql":
                mutations.append(body["variables"])
                return {"data": {"mergePullRequest": {"pullRequest": {"merged": True}}}}, None
            self.assertEqual(path, "/repos/owner/repo/pulls/4")
            self.assertIsNone(body)
            return pr, None

        gateway = AdmissionReader(owner="owner", repository="repo", repository_id=20,
                                  token=lambda: "fixture", transport=transport, journal=self.journal)
        with self.assertRaisesRegex(ValueError, "Merge readback unavailable"):
            gateway.merge(4, sha, base)
        self.assertEqual(MergeJournal(self.directory.name, 20).pending(), [(4, sha)])
        self.assertEqual(gateway.reconcile_merges(), 1)
        self.assertEqual(MergeJournal(self.directory.name, 20).pending(), [(4, sha)])
        pr.update(state="closed", merged=True)
        self.assertEqual(gateway.reconcile_merges(), 0)
        self.assertEqual(MergeJournal(self.directory.name, 20).pending(), [])
        self.assertEqual(mutations, [{"id": "PR_fixture", "sha": sha}])

    def test_changed_base_on_final_read_refuses_merge_without_mutation_or_marker(self):
        from agf.admission.github import AdmissionReader

        sha, expected_base, moved_base = "a" * 40, "b" * 40, "c" * 40
        pr = {"number": 4, "state": "open", "draft": False, "auto_merge": None, "node_id": "PR_fixture",
              "head": {"sha": sha, "repo": {"id": 20}},
              "base": {"ref": "smoke", "sha": moved_base, "repo": {"id": 20}}}
        gets, mutations = [], []

        def transport(path, token, *, body=None):
            if body is not None:
                mutations.append((path, body))
                return {}, None
            gets.append(path)
            return pr, None

        gateway = AdmissionReader(owner="owner", repository="repo", repository_id=20,
                                  token=lambda: "fixture", transport=transport, journal=self.journal)
        with self.assertRaisesRegex(ValueError, r"^Merge target changed$"):
            gateway.merge(4, sha, expected_base)
        self.assertEqual(gets, ["/repos/owner/repo/pulls/4"])
        self.assertEqual(mutations, [])
        self.assertEqual(MergeJournal(self.directory.name, 20).pending(), [])

    def test_restart_refuses_marker_whose_pr_disagrees_with_filename(self):
        from agf.admission.github import AdmissionReader

        sha = "a" * 40
        pr = {"number": 4, "state": "closed", "merged": True, "head": {"sha": sha, "repo": {"id": 20}},
              "base": {"ref": "smoke", "sha": "b" * 40, "repo": {"id": 20}}}
        calls = []

        def transport(path, token, *, body=None):
            calls.append((path, body))
            return pr, None

        marker = Path(self.directory.name) / "admission-merge-20-4.json"
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            output.write('{"pr":5,"head":"%s"}' % sha)
        raw = marker.read_bytes()
        gateway = AdmissionReader(owner="owner", repository="repo", repository_id=20, token=lambda: "fixture",
                                  transport=transport, journal=MergeJournal(self.directory.name, 20))
        with self.assertRaisesRegex(ValueError, r"^Invalid merge marker$"):
            gateway.reconcile_merges()
        self.assertEqual(calls, [])
        self.assertEqual(marker.read_bytes(), raw)
        marker.write_text('{"pr":4,"head":"%s"}' % sha)
        self.assertEqual(gateway.reconcile_merges(), 0)
        self.assertFalse(marker.exists())
        self.assertEqual(calls, [("/repos/owner/repo/pulls/4", None)])

    def test_world_accessible_state_directory_is_rejected(self):
        os.chmod(self.directory.name, 0o755)
        with self.assertRaises(ValueError):
            self.journal.begin(4, "a" * 40)


if __name__ == "__main__":
    unittest.main()
