"""Synthetic parity probes for the actual Projects broker and Rust process."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

from test_mvp_github import FakeTransport

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.issues.project_gate import Gate

BINARY = os.environ.get("AGF_PROJECT_READER_BINARY")
PROJECT = dict(owner="Owner", repository="Project", repository_id=20, project_owner="Owner", project_number=3)
CREATED = "2026-11-02T00:00:00Z"


def snapshot(source, reader=None):
    """Run the same broker status/archive behavior with either active card reader."""
    with tempfile.TemporaryDirectory() as directory:
        state = Path(directory) / "state"
        state.touch()
        gate = Gate(state, None, PROJECT, "fixture-project", postgres=SimpleNamespace(release=False),
                    test_transport=source, project_reader=reader)
        try:
            gate.begin("run", 7)
            result = gate.handle(["read", 7, "issue1", CREATED])
            return result, gate.latest, gate.pool.writes
        finally:
            gate.pool.conn.close()


def source_for(case):
    source = FakeTransport()
    if case == "archived":
        source.items = []
        source.archived = [deepcopy(source.item)]
        source.archived[0]["archived_at"] = "2026-11-05T00:00:00Z"
    elif case == "hidden-status":
        source.status, source.rest_status = None, "review"
    elif case == "missing":
        source.items = []
    elif case == "duplicate":
        source.items.append(deepcopy(source.item))
    elif case == "wrong-repository":
        source.item["content"]["repository_url"] = "https://api.github.com/repos/Else/Project"
    elif case == "two-pages":
        next_link = '<https://api.github.com/users/Owner/projectsV2/3/items?after=abc>; rel="next"'
        def transport(path, token, *, body=None):
            if path == "/users/Owner/projectsV2/3/items?per_page=100":
                unrelated = deepcopy(source.item)
                unrelated["content"]["node_id"] = "another"
                unrelated["content"]["body"] = "a" * 100_000
                return [unrelated], next_link
            if path == "/users/Owner/projectsV2/3/items?per_page=100&after=abc":
                return source.items, None
            return source(path, token, body=body)
        return transport
    elif case == "malformed-page-link":
        source.link = '<https://api.github.com/users/Owner/projectsV2/4/items?after=abc>; rel="next"'
    return source


@unittest.skipUnless(BINARY and sys.platform == "linux", "Requires built Linux project reader")
class ProjectReaderParity(unittest.TestCase):
    def test_pipeline(self):
        for case in ("active", "two-pages", "hidden-status", "archived", "missing", "duplicate",
                     "wrong-repository", "malformed-page-link"):
            with self.subTest(case=case):
                expected = snapshot(source_for(case))
                actual = snapshot(source_for(case), BINARY)
                self.assertEqual(expected, actual)
                self.assertEqual(actual[2], 0)
                self.assertEqual(actual[0]["ok"], case not in
                                 ("duplicate", "wrong-repository", "malformed-page-link"))

