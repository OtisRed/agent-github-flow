"""Synthetic parity probes for the actual Projects broker and Rust process."""
from contextlib import contextmanager
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

from test_mvp_github import FakeTransport

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.issues.project_gate import Gate
from mvp_rate_limits import Credential

BINARY = os.environ.get("AGF_PROJECT_READER_BINARY")
PROJECT = dict(owner="Owner", repository="Project", repository_id=20, project_owner="Owner", project_number=3)
CREATED = "2026-11-02T00:00:00Z"


@contextmanager
def broker(source, reader=None, *, persistent=False):
    with tempfile.TemporaryDirectory() as directory:
        state = Path(directory) / "state"
        state.touch()
        token = Credential("fixture-project", "project-pat")
        gate = Gate(state, None, PROJECT, token, project_reader=reader, project_reader_persistent=persistent)
        wire = bytearray()
        sock = Mock()
        sock.sendall.side_effect = wire.extend

        def response(*_args, **_kwargs):
            headers, raw = bytes(wire).split(b"\r\n\r\n", 1)
            wire.clear()
            method, path, _ = headers.split(b"\r\n", 1)[0].decode().split()
            assert method == ("POST" if raw else "GET")
            body, link = source(path, token, body=json.loads(raw) if raw else None)
            payload = json.dumps(body).encode()
            link_header = (f"Link: {link}\r\n" if link else "").encode()
            return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: "
                              + str(len(payload)).encode() + b"\r\n" + link_header + b"\r\n" + payload)

        sock.makefile.side_effect = response
        gate.pool.conn.sock = sock
        gate.pool.conn.connect = Mock(side_effect=lambda: setattr(gate.pool.conn, "sock", sock))
        try:
            yield gate
        finally:
            gate.close()


def full_read(gate):
    gate.client._card_locator = None
    gate.begin("run", 7)
    return gate.handle(["read", 7, "issue1", CREATED])


def snapshot(source, reader=None, *, persistent=False):
    """Run the same broker status/archive behavior with either active card reader."""
    with broker(source, reader, persistent=persistent) as gate:
        result = full_read(gate)
        return result, gate.latest, gate.pool.writes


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
                for persistent in (False, True):
                    actual = snapshot(source_for(case), BINARY, persistent=persistent)
                    self.assertEqual(expected, actual)
                    self.assertEqual(actual[2], 0)
                    self.assertEqual(actual[0]["ok"], case not in
                                     ("duplicate", "wrong-repository", "malformed-page-link"))

    def test_idle_process_death_restarts_on_next_read(self):
        with broker(source_for("two-pages"), BINARY, persistent=True) as gate:
            first = full_read(gate)
            process = gate.project_reader.proc
            self.assertTrue(first["ok"])
            self.assertEqual(full_read(gate), first)
            self.assertIs(gate.project_reader.proc, process)
            process.kill()
            process.wait(timeout=2)

            self.assertEqual(full_read(gate), first)
            next_process = gate.project_reader.proc
            self.assertIsNot(next_process, process)
            self.assertIsNone(next_process.poll())
        self.assertIsNotNone(next_process.poll())

    def test_partial_inventory_is_discarded_before_next_read(self):
        source = source_for("active")
        link = '<https://api.github.com/users/Owner/projectsV2/3/items?after=abc>; rel="next"'
        fail = False
        attempted = []

        def pages(path, token, *, body=None):
            if path == "/users/Owner/projectsV2/3/items?per_page=100":
                attempted.append("first")
                return source.items, link
            if path == "/users/Owner/projectsV2/3/items?per_page=100&after=abc":
                attempted.append("second")
                if fail:
                    raise ConnectionError("synthetic read interruption")
                return [], None
            return source(path, token, body=body)

        with broker(pages, BINARY, persistent=True) as gate:
            first = full_read(gate)
            old = gate.project_reader.proc
            self.assertTrue(first["ok"])
            fail = True
            self.assertEqual(full_read(gate), {"ok": False})
            self.assertIsNone(gate.latest)
            self.assertIsNone(gate.project_reader.proc)
            self.assertIsNotNone(old.poll())

            fail = False
            self.assertEqual(full_read(gate), first)
            self.assertIsNot(gate.project_reader.proc, old)
            self.assertEqual(attempted, ["first", "second"] * 3)
            self.assertEqual(gate.pool.writes, 0)

