import json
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
        self.real_referenced = retention.referenced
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

    def test_real_scan_protects_open_file_when_another_process_disappears(self):
        for index in range(4):
            self.verify(index, managed=True)
        old = self.release(self.commits[0]).resolve()
        held = old / "app.log"
        held.write_text("open", encoding="utf-8")
        proc = self.root / "proc"
        live_fds = proc / "100" / "fd"
        live_fds.mkdir(parents=True)
        fd = live_fds / "3"
        fd.symlink_to(held)
        vanished = proc / "200"
        (vanished / "fd").mkdir(parents=True)
        real_readlink = retention.os.readlink
        real_referenced = self.real_referenced
        failed_reads = []

        def readlink(path, *args, **kwargs):
            if Path(path) == vanished / "cwd":
                failed_reads.append(path)
                raise ProcessLookupError
            return real_readlink(path, *args, **kwargs)

        with patch.object(retention, "referenced", real_referenced), \
                patch.object(retention, "Path", side_effect=lambda path: proc if path == "/proc" else Path(path)), \
                patch.object(retention.os, "readlink", side_effect=readlink):
            self.assertEqual(self.verify(3, inspect=True)["candidates"], [])
            self.assertEqual(failed_reads, [vanished / "cwd"])

            (self.root / ".release-retention-enable").touch()
            self.assertEqual(self.verify(3)["deleted"], [])
            self.assertTrue(held.exists())

            fd.unlink()
            self.assertEqual(self.verify(3, inspect=True)["candidates"], [self.commits[0]])
            self.assertTrue(held.exists())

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

    def test_active_release_change_after_planning_refuses_before_first_deletion(self):
        for index in range(4):
            self.verify(index, managed=True)
        (self.root / ".release-retention-enable").touch()
        planned = []

        def switch_current(plan):
            planned.extend(plan)
            self.current.unlink()
            self.current.symlink_to(self.release(self.commits[2]), target_is_directory=True)
            return set()

        with patch.object(retention, "referenced", side_effect=switch_current), \
                patch.object(retention.shutil, "rmtree", wraps=retention.shutil.rmtree) as remove:
            with self.assertRaisesRegex(ValueError, "Active release changed during retention"):
                retention.run(self.root, "main-", self.commits[3])
        self.assertEqual(planned, self.commits[:1])
        remove.assert_not_called()
        self.assertTrue(all(self.release(commit).is_dir() for commit in self.commits[:4]))

    def test_nested_mount_blocks_only_its_candidate(self):
        for index in range(5):
            self.verify(index, managed=True)
        (self.root / ".release-retention-enable").touch()
        mounted, ordinary = self.commits[0], self.commits[1]
        nested = self.release(mounted).resolve() / "data" / "volume"
        nested.mkdir(parents=True)
        marker = nested / "synthetic.txt"
        marker.write_text("keep", encoding="utf-8")
        mountinfo = ("22 1 0:21 / / rw - ext4 /dev/root rw\n"
                     f"99 22 0:42 / {nested} rw - tmpfs tmpfs rw\n")
        real_read_text = Path.read_text

        def read_text(path, *args, **kwargs):
            if str(path) == "/proc/self/mountinfo":
                return mountinfo
            return real_read_text(path, *args, **kwargs)

        with patch.object(retention.Path, "read_text", autospec=True, side_effect=read_text):
            self.assertEqual(self.verify(4, inspect=True)["candidates"], [ordinary])
            result = self.verify(4)
        self.assertEqual(result["deleted"], [ordinary])
        self.assertEqual(result["rollback"], [self.commits[3], self.commits[2]])
        self.assertFalse(self.release(ordinary).exists())
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
        self.assertTrue(all(self.release(commit).is_dir() for commit in self.commits[2:5]))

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

    def test_registered_candidate_is_protected_until_verified_main_supersedes_it(self):
        for index in range(3):
            self.verify(index, managed=True)
        candidate = self.commits[3]
        staged = self.root / "releases" / ".main-stage"
        staged.mkdir()
        (staged / "RELEASE_COMMIT").write_text(candidate)
        self.release(candidate).rmdir()
        retention.record_candidate(self.root, "main-", self.commits[2], candidate, staging=staged)
        staged.rename(self.release(candidate))
        (self.root / ".release-retention-enable").touch()

        report = self.verify(2, inspect=True)
        self.assertEqual(report["prepared"][candidate], "prepared")
        self.assertNotIn(candidate, report["candidates"])
        retention.record_candidate(self.root, "main-", self.commits[2], candidate, failure="probe-failed")
        self.assertEqual(self.verify(2, inspect=True)["prepared"][candidate], "probe-failed")
        self.assertEqual(self.verify(2, settled_main=True)["deleted"], [candidate])

    def test_activated_candidate_is_recorded_after_interrupt_without_adopting_other_directories(self):
        self.verify(0, managed=True)
        candidate = self.commits[1]
        staged = self.root / "releases" / ".main-stage"
        staged.mkdir()
        (staged / "RELEASE_COMMIT").write_text(candidate)
        self.release(candidate).rmdir()
        retention.record_candidate(self.root, "main-", self.commits[0], candidate, staging=staged)
        staged.rename(self.release(candidate))
        resumed = self.verify(1, inspect=True)
        self.assertNotIn(candidate, resumed["prepared"])
        self.assertFalse(any(row["name"] == self.release(candidate).name for row in resumed["unmanaged"]))
        archive = self.root / "releases" / "old.tar.gz"
        archive.write_bytes(b"old synthetic archive")
        result = self.verify(1, inspect=True)
        self.assertEqual(next(row for row in result["unmanaged"] if row["name"] == archive.name)["reason"],
                         "unmanaged-file")
        self.assertIn(self.release(self.commits[2]).name, [row["name"] for row in result["unmanaged"]])

    def test_pin_release_needs_matching_evidence_and_does_not_delete_files(self):
        for index in range(4):
            self.verify(index, managed=True, pin=self.commits[0] if index == 1 else None,
                        transition=["a" * 40, "b" * 40] if index == 1 else None)
        pin = self.commits[0]
        self.assertEqual(self.verify(3, inspect=True)["pin_details"][pin]["migration_trees"], ["a" * 40, "b" * 40])
        proof = {"pin": pin, "active": self.commits[3], "rollback": [self.commits[2], self.commits[1]],
                 "backup_verified_at": "2026-12-15T03:48:00+01:00",
                 "rollback_tested_at": "2026-12-15T09:00:00+01:00", "evidence": "#602"}
        (self.root / ".release-retention-enable").touch()
        with self.assertRaises(ValueError):
            self.verify(3, unpin=pin, evidence=proof | {"rollback": [self.commits[1]]})
        self.assertIn(pin, self.verify(3, inspect=True)["pinned"])
        self.assertIn(pin, self.verify(3, inspect=True, unpin=pin, evidence=proof)["candidates"])
        self.assertIn(pin, self.verify(3, inspect=True)["pinned"])
        outcome = self.verify(3, unpin=pin, evidence=proof)
        self.assertEqual(outcome["mode"], "pin-released")
        self.assertTrue(self.release(pin).is_dir())
        self.assertNotIn(pin, self.verify(3, inspect=True)["pinned"])

    def test_migrates_legacy_retentions_without_writing_during_inspection(self):
        state_file = self.root / ".release-retention.json"
        previous = {"verified": self.commits[:3], "managed": {}, "schema_pins": [self.commits[3]]}
        state_file.write_text(json.dumps(previous))
        check = self.verify(0, inspect=True)
        self.assertEqual(check["pin_details"][self.commits[3]], {"reason": "legacy-schema-pin"})
        self.assertEqual(json.loads(state_file.read_text()), previous)

    def test_directory_swapped_after_planning_with_stable_current_is_not_deleted(self):
        for index in range(4):
            self.verify(index, managed=True)
        (self.root / ".release-retention-enable").touch()
        original = self.root / "original"

        def swap_directory(plan):
            self.assertEqual(list(plan), self.commits[:1])
            self.release(self.commits[0]).rename(original)  # keeps the planned inode alive
            self.release(self.commits[0]).mkdir()
            (self.release(self.commits[0]) / "marker").write_text("replacement")
            return set()

        with patch.object(retention, "referenced", side_effect=swap_directory), \
                patch.object(retention.shutil, "rmtree", wraps=retention.shutil.rmtree) as remove:
            with self.assertRaisesRegex(ValueError, "Release changed during retention"):
                self.verify(3)
        remove.assert_not_called()
        self.assertEqual((self.release(self.commits[0]) / "marker").read_text(), "replacement")
        self.assertTrue(original.is_dir())
        state = json.loads((self.root / ".release-retention.json").read_text())
        self.assertIn(self.commits[0], state["managed"])
        self.assertEqual(self.verify(3)["deleted"], [])
