import sqlite3
import io
import tempfile
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.archive import report
from agf.archive.report import inspect_cards, publish


NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
PROJECT = dict(owner="example", repository="repo", repository_id=7, admission_sync_bot_id=8)
BOT = dict(type="Bot", id=8)


def stamp(age):
    return (NOW - timedelta(days=age)).isoformat().replace("+00:00", "Z")


class Diagnostics(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.issues = []
        self.comments = []

    def transport(self, path, token, body=None):
        suffix = path.removeprefix("/repos/example/repo")
        if not suffix:
            return {"id": 7}, None
        if suffix.startswith("/issues?"):
            return self.issues, None
        if suffix == "/issues":
            issue = dict(**body, number=42, state="open", user=BOT)
            self.issues.append(issue)
            return issue, None
        if suffix == "/issues/42":
            return self.issues[0], None
        if suffix.startswith("/issues/42/comments?"):
            return self.comments, None
        self.assertEqual(suffix, "/issues/42/comments")
        row = dict(**body, user=BOT)
        self.comments.append(row)
        return row, None

    def test_report_and_recovery(self):
        def send(rows):
            return publish(self.db, PROJECT, rows, "test", self.transport)
        self.assertEqual(send({3: ("cleanup-missing", 11, False)}), "idle")
        rows = {7: ("cleanup-missing", 12, True)}
        self.assertEqual(send(rows), "updated")
        self.assertEqual(send(rows), "unchanged")
        rows[9] = ("cleanup-incomplete", 13, True)
        self.assertEqual(send(rows), "updated")
        self.db.execute("UPDATE alerts SET number=NULL")
        self.assertEqual(send({}), "updated")
        self.assertEqual(send({}), "unchanged")
        self.assertEqual((len(self.issues), len(self.comments)), (1, 3))
        self.issues[0]["user"] = dict(id=9, type="User")
        with self.assertRaises(ValueError):
            send(rows)

    def test_budget_resume_keeps_only_completed_cards_and_refuses_partial_publication(self):
        rows = [((number,), stamp(10)) for number in range(1, 103)]
        project = dict(PROJECT, project_owner="example", project_number=3, trusted_author_ids=[1])
        config = {"app_id": 1, "installation_id": 2, "project_token_path": "synthetic"}
        calls = []

        def fetch(path, _token):
            calls.append(path)
            number = int(path.split("/")[5])
            if "events?" in path:
                return [dict(event="closed", id=number, created_at=stamp(10))], None
            return dict(number=number, state="closed", state_reason="completed", closed_at=stamp(10),
                        created_at=stamp(30), comments=0), None

        with patch.object(report, "AppToken", return_value=lambda: "synthetic"), \
                patch.object(report, "read_private_file", return_value=b"synthetic"), \
                patch.object(report, "done_inventory", return_value=rows), \
                patch.object(report, "request", side_effect=fetch):
            first = report.scan(config, project, b"synthetic")
            self.assertEqual((first["complete"], first["reads"], first["next"]), (False, 200, 100))
            self.assertEqual(set(first["pending"]), set(range(1, 101)))
            self.assertEqual(len(calls), 200)
            calls.clear()
            tail = report.scan(config, project, b"synthetic", after=first["next"])
            self.assertEqual((tail["complete"], tail["reads"], tail["next"]), (False, 4, None))
            self.assertEqual(set(tail["pending"]), {101, 102})

        with tempfile.TemporaryDirectory() as directory:
            configured = dict(config, archive_enabled=True, app_key_path="synthetic",
                              state_path=str(Path(directory) / "controller.sqlite"),
                              projects=[dict(project, owner="OtisRed", repository="agent-github-flow",
                                             repository_id=1441717950, archive_require_evidence=True)])
            with patch.object(sys, "argv", ["report", "--publish"]), \
                    patch("agf.controller.service._load", return_value=configured), \
                    patch.object(report, "read_private_file", return_value=b"synthetic"), \
                    patch.object(report, "AppToken", return_value=lambda: "synthetic"), \
                    patch.object(report, "scan_progress", return_value=dict(first, reason="read-budget")), \
                    patch.object(report, "publish") as publish_report, redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(report.ReadBudgetExceeded, "alert state preserved"):
                    report.main()
            publish_report.assert_not_called()
        with patch.object(sys, "argv", ["report", "--publish", "--after", "100"]), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as invalid:
                report.main()
            self.assertEqual(invalid.exception.code, 2)

    def test_thresholds_and_budget(self):
        calls = []

        def fetch(path):
            calls.append(path)
            age = int(path.split("/")[1])
            if "events?" in path:
                return [dict(event="closed", id=age, created_at=stamp(age))]
            if "comments?" in path:
                return [dict(user=dict(type="User", id=1), body=(
                    "[ARCHIVE-CLEANUP]\nCycle: 8\nScope: code\nWorktrees: removed\nBranches: removed"
                    "\nTemporary: removed\nEnvironment: not-created"),
                    id=88, created_at=stamp(1), updated_at=stamp(1))]
            return dict(number=age, state="open" if age == 10 else "closed",
                        state_reason="completed", closed_at=stamp(age), created_at=stamp(30),
                        comments=int(age in (8, 9)))

        pending = inspect_cards([(i, stamp(i)) for i in (2, 3, 7, 8, 9, 10)], NOW, fetch, [1])
        self.assertEqual(set(pending), {3, 7, 9})
        self.assertFalse(pending[3][2])
        self.assertTrue(pending[7][2])
        self.assertEqual(len(calls), 11)
        with self.assertRaises(ValueError):
            inspect_cards([(7, stamp(8))], NOW, fetch, [1])
