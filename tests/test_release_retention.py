import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import release_retention as retention


class ReleaseRetentionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "releases").mkdir()
        self.commits = [str(n) * 40 for n in range(1, 7)]
        for commit in self.commits:
            self.release(commit).mkdir()
        self.current = self.root / "current"
        scanner = patch.object(retention, "referenced", return_value=set())
        scanner.start()
        self.addCleanup(scanner.stop)

    def release(self, commit):
        return self.root / "releases" / ("main-" + commit)

    def verify(self, index, **kwargs):
        self.current.unlink(missing_ok=True)
        self.current.symlink_to(self.release(self.commits[index]), target_is_directory=True)
        return retention.run(self.root, "main-", self.commits[index], **kwargs)

    def test_dry_run_and_removal_keep_active_and_two_verified(self):
        for index in range(4):
            self.verify(index, managed=True)
        result = self.verify(3, inspect=True)
        self.assertEqual(result["mode"], "dry-run")
        self.assertEqual(result["candidates"], self.commits[:1])
        self.assertTrue(self.release(self.commits[0]).exists())
        (self.root / ".release-retention-enable").touch()
        result = self.verify(3)
        self.assertEqual(result["rollback"], [self.commits[2], self.commits[1]])
        self.assertEqual(result["deleted"], self.commits[:1])
        self.assertFalse(self.release(self.commits[0]).exists())
        self.assertTrue(all(self.release(commit).exists() for commit in self.commits[1:]))

    def test_rollback_pin_and_running_reference_survive(self):
        for index in range(5):
            self.verify(index, managed=True, pin=self.commits[0] if index == 1 else None)
        (self.root / ".release-retention-enable").touch()
        with patch.object(retention, "referenced", return_value={self.commits[1]}):
            result = self.verify(4)
        self.assertEqual(result["deleted"], [])
        self.assertIn(self.commits[0], result["pinned"])

    def test_pending_and_replaced_release_preserve_files(self):
        for index in range(4):
            self.verify(index, managed=True)
        (self.root / ".release-retention-enable").touch()
        pending = self.root / "pending"
        pending.write_text(self.commits[2])
        self.assertEqual(self.verify(3)["mode"], "blocked")
        pending.unlink()
        moved = self.root / "moved"
        self.release(self.commits[0]).rename(moved)
        self.release(self.commits[0]).mkdir()
        self.assertEqual(self.verify(3)["deleted"], [])
        self.assertTrue(moved.exists())

    def test_bootstrap_inspection_writes_nothing(self):
        result = self.verify(2, seed=[self.commits[1], self.commits[0]], inspect=True)
        self.assertEqual(result["rollback"], [self.commits[1], self.commits[0]])
        self.assertFalse((self.root / ".release-retention.json").exists())


    def test_inaccessible_process_keeps_candidate(self):
        for index in range(4):
            self.verify(index, managed=True)
        (self.root / ".release-retention-enable").touch()
        with patch.object(retention, "referenced", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.verify(3)
        self.assertTrue(self.release(self.commits[0]).exists())
