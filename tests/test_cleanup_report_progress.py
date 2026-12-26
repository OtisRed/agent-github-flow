"""#893: resumable publish scan, revision checks and lost-response recovery (Linux)."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.archive import report

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
PROJECT = dict(owner="example", repository="repo", repository_id=7, admission_sync_bot_id=8,
               project_owner="example", project_number=3, trusted_author_ids=[1])
CONFIG = {"app_id": 1, "installation_id": 2, "project_token_path": "synthetic"}
BOT = dict(type="Bot", id=8)
NODE = "PVTI_" + "a" * 16


def stamp(age):
    return (NOW - timedelta(days=age)).isoformat().replace("+00:00", "Z")


class Board:
    """Synthetic Project inventory plus per-issue REST reads, all counted by report."""

    def __init__(self, numbers):
        self.cards = {n: dict(closed=stamp(10), item=stamp(10), issue=stamp(10), cycle=n) for n in numbers}
        self.inventory_reads = 0
        self.issue_reads = []
        self.on_inventory = None

    def items(self):
        self.inventory_reads += 1
        if self.on_inventory:
            self.on_inventory(self.inventory_reads)
        return [((n, n, NODE), c["closed"], dict(updated_at=c["item"], content=dict(
            node_id="I_" + "b" * 16, updated_at=c["issue"]))) for n, c in self.cards.items()]

    def request(self, path, _token, **_):
        number = int(path.split("/")[5])
        self.issue_reads.append(number)
        card = self.cards[number]
        if "events?" in path:
            return [dict(event="closed", id=card["cycle"], created_at=card["closed"])], None
        return dict(number=number, state="closed", state_reason="completed", closed_at=card["closed"],
                    created_at=stamp(30), comments=0, updated_at=card["issue"],
                    node_id="I_" + "b" * 16), None


class Progress(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "report.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(lambda: self.db.close())

    def run_scan(self, board, now=NOW):
        # Inventory costs one counted read per call, like one REST page.
        def items(client):
            client.transport("/inventory", "t")
            return board.items()

        def request(path, token, **kw):
            return ([], None) if path == "/inventory" else board.request(path, token, **kw)

        with patch.object(report, "AppToken", return_value=lambda: "t"), \
                patch.object(report, "read_private_file", return_value=b"t"), \
                patch.object(report, "done_items", side_effect=items), \
                patch.object(report, "request", side_effect=request):
            return report.scan_progress(self.db, CONFIG, PROJECT, b"k", now=now)

    def test_resume_after_restart_over_200_reads_and_reclose_keeps_unchanged_cards(self):
        board = Board(range(1, 151))            # 150 cards x 2 reads = 300 > 200
        first = self.run_scan(board)
        self.assertEqual((first["complete"], first["reason"], first["reads"]), (False, "read-budget", 200))
        self.assertEqual(first["inspected"], 99)  # 1 inventory + 99 cards x 2 + 1 partial read
        stored = self.db.execute("SELECT count(*) FROM cleanup_progress").fetchone()[0]
        self.assertEqual(stored, 99)
        self.db.close()
        self.db = sqlite3.connect(self.path)
        # Card 5 reopened and reclosed between the two connections.
        board.cards[5].update(closed=stamp(9), issue=stamp(9), cycle=500)
        board.issue_reads.clear()
        second = self.run_scan(board)
        self.assertTrue(second["complete"], second)
        self.assertEqual(second["reused"], 98)
        self.assertEqual(sorted(set(board.issue_reads)), [5] + list(range(100, 151)))
        self.assertEqual(second["pending"][5][1], 500)
        self.assertEqual(second["reads"], 1 + 52 * 2 + 1)
        # Steady state: only the two inventory reads.
        board.issue_reads.clear()
        third = self.run_scan(board)
        self.assertEqual((third["complete"], third["reads"], board.issue_reads), (True, 2, []))
        self.assertEqual(third["pending"], second["pending"])

    def test_record_mismatch_and_expiry_are_reinspected(self):
        board = Board([1, 2])
        self.run_scan(board)
        board.cards[1]["item"] = stamp(1)      # status edited on the board
        board.issue_reads.clear()
        self.assertTrue(self.run_scan(board)["complete"])
        self.assertEqual(sorted(set(board.issue_reads)), [1])
        board.issue_reads.clear()
        self.run_scan(board, now=NOW + report.PROGRESS_TTL)
        self.assertEqual(sorted(set(board.issue_reads)), [1, 2])
        self.db.execute("UPDATE cleanup_progress SET cycle=0 WHERE number=2")
        board.issue_reads.clear()
        self.run_scan(board, now=NOW + report.PROGRESS_TTL)
        self.assertEqual(sorted(set(board.issue_reads)), [2])

    def test_missing_revision_metadata_fails_closed(self):
        board = Board([1, 2])
        original = board.items

        def items():
            rows = original()
            rows[0][2].pop("updated_at")
            return rows
        board.items = items
        result = self.run_scan(board)
        self.assertEqual((result["complete"], result["reason"]), (False, "revision-unavailable"))
        self.assertEqual([r[0] for r in self.db.execute("SELECT number FROM cleanup_progress")], [2])
        board.issue_reads.clear()
        self.run_scan(board)
        self.assertIn(1, board.issue_reads)    # never reused

    def test_inventory_moved_before_publication_is_abandoned(self):
        board = Board([1, 2])

        def move(n):
            if n == 2:
                board.cards[2]["issue"] = stamp(0)
        board.on_inventory = move
        result = self.run_scan(board)
        self.assertEqual((result["complete"], result["reason"]), (False, "inventory-moved"))
        board.on_inventory = None
        board.issue_reads.clear()
        again = self.run_scan(board)
        self.assertTrue(again["complete"])
        self.assertEqual(sorted(set(board.issue_reads)), [2])

    def test_issue_revision_changed_before_inspection_is_not_cached(self):
        board = Board([1])
        request = board.request

        def changed(path, token, **kwargs):
            issue, headers = request(path, token, **kwargs)
            if path.endswith("/issues/1"):
                issue["updated_at"] = stamp(0)
            return issue, headers

        board.request = changed
        with self.assertRaisesRegex(ValueError, "Stale Project snapshot"):
            self.run_scan(board)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM cleanup_progress").fetchone()[0], 0)

    def test_verification_read_deferred_when_budget_exhausted(self):
        board = Board(range(1, 101))            # 1 + 200 card reads: verify cannot fit
        self.run_scan(board)
        self.db.execute("DELETE FROM cleanup_progress WHERE number=100")
        with patch.object(report, "READ_BUDGET", 3):
            result = self.run_scan(board)
        self.assertEqual((result["complete"], result["reason"]), (False, "verify-deferred"))
        self.assertTrue(self.run_scan(board)["complete"])


class LostResponse(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.issue = dict(number=42, state="open", user=BOT, body="<!-- agf-runtime-alert:v1:cleanup-backlog -->")
        self.comments = []
        self.lose = None
        self.db.execute("CREATE TABLE alerts (repository_id INTEGER, kind TEXT, attempt TEXT NOT NULL, "
                        "number INTEGER, PRIMARY KEY (repository_id, kind))")
        self.db.execute("INSERT INTO alerts VALUES (7, 'cleanup-backlog', 'x', 42)")

    def transport(self, path, token, body=None):
        suffix = path.removeprefix("/repos/example/repo")
        if not suffix:
            return {"id": 7}, None
        if suffix == "/issues/42":
            return self.issue, None
        if suffix.startswith("/issues/42/comments?"):
            return list(self.comments), None
        self.assertEqual(suffix, "/issues/42/comments")
        if self.lose == "before":
            raise OSError("connection reset before request reached GitHub")
        self.comments.append(dict(**body, user=BOT))
        if self.lose == "after":
            raise OSError("response lost after GitHub stored the comment")
        return self.comments[-1], None

    def test_lost_response_then_fresh_identical_scan_does_not_duplicate(self):
        rows = {7: ("cleanup-missing", 12, True)}
        self.lose = "after"
        with self.assertRaises(OSError):
            report.publish(self.db, PROJECT, rows, "t", self.transport)
        self.lose = None
        self.assertEqual(report.publish(self.db, PROJECT, rows, "t", self.transport), "unchanged")
        self.assertEqual([c["body"] for c in self.comments], [report.summary(rows)])

    def test_lost_before_write_never_replays_previous_list(self):
        self.lose = "before"
        with self.assertRaises(OSError):
            report.publish(self.db, PROJECT, {7: ("cleanup-missing", 12, True)}, "t", self.transport)
        self.lose = None
        current = {7: ("cleanup-missing", 13, True)}
        self.assertEqual(report.publish(self.db, PROJECT, current, "t", self.transport), "updated")
        self.assertEqual([c["body"] for c in self.comments], [report.summary(current)])


class Cli(unittest.TestCase):
    def test_publish_cli_preserves_alert_on_budget_stop_and_publishes_after_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cleanup-report.sqlite"
            rid = 1441717950
            project = dict(PROJECT, owner="OtisRed", repository="agent-github-flow",
                           repository_id=rid, archive_require_evidence=True)
            config = dict(CONFIG, archive_enabled=True, app_key_path="synthetic-key",
                          state_path=str(path.with_name("controller.sqlite")), projects=[project])
            seeded = [(rid, "cleanup-backlog", "seed", 42), (rid, "other-kind", "keep", 9)]
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE alerts (repository_id INTEGER, kind TEXT, attempt TEXT NOT NULL, "
                           "number INTEGER, PRIMARY KEY (repository_id, kind))")
                db.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?)", seeded)

            board = Board([1, 2, 3])
            root = "/repos/OtisRed/agent-github-flow"
            alert_path = root + "/issues/42"
            alert = dict(number=42, state="open", user=BOT,
                         body="<!-- agf-runtime-alert:v1:cleanup-backlog -->")
            old_comment = dict(body=report.MARKER + "\nPrevious report", user=BOT)
            comments = [old_comment]
            writes = []

            def transport(url, token, *, body=None):
                if body is not None:
                    writes.append((url, body))
                    self.assertEqual(url, alert_path + "/comments")
                    comments.append(dict(**body, user=BOT))
                    return comments[-1], None
                if url == "/inventory":
                    return [], None
                if url == root:
                    return {"id": rid}, None
                if url == alert_path:
                    return alert, None
                if url.startswith(alert_path + "/comments?"):
                    return list(comments), None
                self.assertTrue(url.startswith(root + "/issues/"), url)
                return board.request(url, token)

            def items(client):
                client.transport("/inventory", "synthetic-token")
                return board.items()

            def run(budget, out):
                publish = partial(report.publish, transport=transport)
                with patch.object(sys, "argv", ["report", "--publish"]), \
                        patch("agf.controller.service._load", return_value=config), \
                        patch.object(report, "READ_BUDGET", budget), \
                        patch.object(report, "datetime", wraps=datetime) as clock, \
                        patch.object(report, "AppToken", return_value=lambda: "synthetic-token"), \
                        patch.object(report, "read_private_file", return_value=b"synthetic"), \
                        patch.object(report, "done_items", side_effect=items), \
                        patch.object(report, "request", side_effect=transport), \
                        patch.object(report, "publish", side_effect=publish), redirect_stdout(out):
                    clock.now.return_value = NOW
                    report.main()

            def alerts():
                with closing(sqlite3.connect(path)) as db:
                    return db.execute("SELECT * FROM alerts ORDER BY kind").fetchall()

            first_out = io.StringIO()
            with self.assertRaisesRegex(report.ReadBudgetExceeded, "read-budget"):
                run(4, first_out)
            first = json.loads(first_out.getvalue())
            self.assertEqual((first["complete"], first["reads"], first["inspected"]), (False, 4, 1))
            self.assertEqual(alerts(), seeded)
            self.assertEqual(writes, [])
            self.assertEqual(comments, [old_comment])

            second_out = io.StringIO()
            run(report.READ_BUDGET, second_out)
            scan_json, outcome = second_out.getvalue().splitlines()
            second = json.loads(scan_json)
            self.assertEqual((second["complete"], second["reused"], outcome), (True, 1, "updated"))
            expected = {number: ("cleanup-missing", number, True) for number in (1, 2, 3)}
            self.assertEqual(second["pending"], {str(number): list(item) for number, item in expected.items()})
            body = report.summary(expected)
            self.assertEqual(writes, [(alert_path + "/comments", {"body": body})])
            self.assertEqual(comments, [old_comment, dict(body=body, user=BOT)])
            self.assertEqual(alerts(), seeded)

    def test_read_only_cli_unchanged_and_creates_no_state(self):
        with tempfile.TemporaryDirectory() as directory:
            config = dict(CONFIG, archive_enabled=True, app_key_path="k",
                          state_path=str(Path(directory) / "controller.sqlite"),
                          projects=[dict(PROJECT, owner="OtisRed", repository="agent-github-flow",
                                         repository_id=1441717950, archive_require_evidence=True)])
            out = io.StringIO()
            with patch.object(sys, "argv", ["report", "--after", "5"]), \
                    patch("agf.controller.service._load", return_value=config), \
                    patch.object(report, "read_private_file", return_value=b"k"), \
                    patch.object(report, "scan", return_value=dict(complete=False, next=None)) as scan, \
                    patch.object(report, "scan_progress") as progress, redirect_stdout(out):
                report.main()
            scan.assert_called_once()
            self.assertEqual(scan.call_args.kwargs, {"after": 5})
            progress.assert_not_called()
            self.assertEqual(json.loads(out.getvalue()), dict(complete=False, next=None))
            self.assertEqual(os.listdir(directory), [])


if __name__ == "__main__":
    unittest.main()
