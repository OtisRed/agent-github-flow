"""Exercise the manual archive entry point with isolated adapters."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
if os.name == "posix":
    from agf.archive import cli


@unittest.skipUnless(os.name == "posix", "archive CLI uses Linux file locks")
class ArchiveCLITests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "archive_enabled": True, "app_id": 1, "installation_id": 2,
            "app_key_path": "synthetic-key", "project_token_path": "synthetic-token",
            "state_path": "synthetic-state",
            "projects": [{"owner": "example", "repository": "repo", "repository_id": 42,
                          "project_owner": "example", "project_number": 3,
                          "archive_require_evidence": True}],
        }
        self.candidate = (7, "synthetic-card")
        self.github = self.mock("GitHub").return_value
        self.evidence = self.mock("archive_evidence").return_value
        self.archive = self.mock("archive_one")
        self.lock = self.mock("_lock")
        self.store = self.mock("Store")
        self.mock("AppToken")
        self.mock("read_private_file", return_value=b"synthetic")
        self.mock("_load", return_value=self.config)
        self.mock("archive_candidates", return_value=[self.candidate])

    def mock(self, name, **options):
        mock = self.enterContext(patch.object(cli, name, **options))
        return mock

    def invoke(self, *args):
        output = io.StringIO()
        with patch.object(sys, "argv", ["archive", "example/repo", *args]), contextlib.redirect_stdout(output):
            code = cli.main()
        return code, json.loads(output.getvalue())

    def test_preview_uses_dry_run_without_lock_or_queue(self):
        self.archive.return_value = "eligible"
        self.assertEqual(self.invoke(), (0, {"dry_run": True, "cards": [{"issue": 7, "outcome": "eligible"}]}))
        self.assertEqual(self.archive.call_args.args[:2], (self.github, self.candidate))
        self.assertEqual(self.archive.call_args.kwargs, {"evidence": self.evidence, "dry_run": True})
        self.lock.assert_not_called()
        self.store.assert_not_called()
        self.github._graphql.assert_not_called()

    def test_apply_refuses_when_evidence_is_disabled(self):
        self.config["projects"][0]["archive_require_evidence"] = False
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
            self.invoke("--apply", "--issue", "7")
        self.assertEqual(result.exception.code, 1)
        self.lock.assert_not_called()
        self.archive.assert_not_called()
        self.store.assert_not_called()

    def test_missing_proof_is_an_unsuccessful_apply_without_enqueue(self):
        self.archive.return_value = "evidence-unavailable"
        with open(os.devnull) as guard:
            self.lock.return_value = os.dup(guard.fileno())
            self.assertEqual(self.invoke("--apply", "--issue", "7"),
                             (1, {"dry_run": False, "cards": [{"issue": 7, "outcome": "evidence-unavailable"}]}))
        self.assertEqual(self.archive.call_args.kwargs, {"evidence": self.evidence, "dry_run": False})
        self.store.assert_not_called()

    def test_changed_card_is_requeued_and_apply_returns_nonzero(self):
        self.archive.return_value = "changed"
        with open(os.devnull) as guard:
            fd = os.dup(guard.fileno())
            self.lock.return_value = fd
            self.assertEqual(self.invoke("--apply", "--issue", "7"),
                             (1, {"dry_run": False, "cards": [{"issue": 7, "outcome": "changed"}]}))
            with self.assertRaises(OSError):
                os.fstat(fd)
        self.store.assert_called_once_with("synthetic-state")
        self.store.return_value.enqueue_now.assert_called_once_with(42, 7)
