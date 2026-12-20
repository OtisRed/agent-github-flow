import json
import socket
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from alert_notes import annotate
from runtime_alerts import handle, report_alert

KIND = "shopping-publication"


class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.route = (42, "fixture/test", {KIND: ("Alarm", "Check", None)})
        self.base = "/repos/fixture/test"
        self.issue = {"number": 7, "state": "open", "body": "<!-- agf-runtime-alert:v1:shopping-publication -->"}
        self.comments = []
        self.timeout = False
        self.data = dict(version=2, kind=KIND, reason="failed", failures=1,
                         issue=7, incident="a" * 32, release="b" * 40,
                         reportAgeSeconds=120, lastSuccess=1797676399803)
        report_alert(self.db, self.route, KIND, "token", transport=self.transport)

    def transport(self, path, token, *, body=None):
        if path == self.base:
            return {"id": 42}, {}
        if "/issues?" in path:
            return [self.issue], {}
        if path.endswith("/issues/7"):
            return self.issue, {}
        self.assertTrue(path.startswith(self.base + "/issues/7/comments"))
        if body:
            self.comments.append(body)
            if self.timeout:
                raise TimeoutError
            return {"id": 1}, {}
        return self.comments, {}

    def send(self, data, uid=12):
        client, server = socket.socketpair()
        with client, server:
            client.sendall((json.dumps(data) + "\n").encode())
            client.shutdown(socket.SHUT_WR)
            return handle(server, uid, {12: self.route},
                          lambda route, message: annotate(self.db, route, message, "token", self.transport))

    def test_validate_before_post(self):
        for bad in [dict(task="secret"), dict(incident=42), dict(version=True), dict(reason="other"),
                    dict(failures=False), dict(lastSuccess=-1), dict(release="branch"), dict(reason="ok"),
                    dict(kind="focus-write", reason="missing"), dict(reportAgeSeconds=True)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.send(dict(self.data, **bad))
        self.assertEqual(self.send(self.data, 99)["status"], "denied")
        self.assertEqual(self.send(dict(self.data, issue=8))["status"], "denied")
        self.issue["state"] = "closed"
        self.assertEqual(self.send(self.data)["status"], "closed")
        self.issue.update(state="open", body="")
        self.assertEqual(self.send(self.data)["status"], "denied")
        self.assertEqual(self.comments, [])

    def test_ambiguous_post_and_recovery(self):
        self.timeout = True
        with self.assertRaises(TimeoutError):
            self.send(self.data)
        self.timeout = False
        self.assertEqual(self.send(self.data)["status"], "recorded")
        self.assertEqual(self.send(dict(self.data, failures=2))["status"], "duplicate")
        recovered = dict(self.data, reason="ok", failures=0)
        self.assertEqual(self.send(recovered)["status"], "recorded")
        self.assertEqual(self.send(recovered)["status"], "duplicate")
        self.assertEqual(len(self.comments), 2)
        self.assertIn("Powrót do normy", self.comments[-1]["body"])
        self.assertEqual(self.send(dict(self.data, incident="c" * 32))["status"], "recorded")
