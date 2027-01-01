"""Run the full direct engine against the provisioned, empty AGF integration schema."""
import copy
import fcntl
import hashlib
import hmac
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from agf.controller.http import make_server, PATH
from agf.controller.postgres import PostgresState
from agf.issues import direct
from mvp_github import STATUS_MUTATION
from mvp_rate_limits import Credential
from test_mvp_github import FakeTransport


PROJECT = dict(repository_id=20, owner="Owner", repository="Project", project_owner="Owner",
               project_number=3, trusted_author_ids=[10], enrolled_at="2026-11-01T00:00:00Z")
SECRET = b"synthetic hook fixture for AGF PostgreSQL direct"
COMMENT_DATE = "2026-11-02T00:01:00Z"
COMMENT = dict(id=71, user={"id": 10}, created_at=COMMENT_DATE, updated_at=COMMENT_DATE,
               body="[FLOW]\nRola: Designer\nStan docelowy: agent-ready\nWykonano: Test.\nNastępny krok: Test.")


class Fixture(FakeTransport):
    def __init__(self):
        super().__init__()
        self.writes = 0

    def __call__(self, path, token, *, body=None):
        if "/comments?" in path:
            return [copy.deepcopy(COMMENT)], None
        if (body or {}).get("query") == STATUS_MUTATION:
            self.writes += 1
            self.status = "agent-ready"
            self.rest_status = "agent-ready"
            if self.writes == 1:
                raise TimeoutError("synthetic response lost after status mutation")
        response = super().__call__(path, token, body=body)
        self.calls.clear()
        return response

    def listener(self):
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                try:
                    decoded, _ = fixture(self.path, "synthetic-app")
                    body = json.dumps(decoded).encode()
                except AssertionError:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


@contextmanager
def serve(server):
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


class App:
    def __call__(self):
        return "synthetic-app-token"

    @property
    def _expires(self):
        return time.time() + 3600


def post(port):
    body = json.dumps({"action": "opened", "repository": {"id": 20},
                       "installation": {"id": 100}, "issue": {"number": 7}}).encode()
    conn = HTTPConnection("127.0.0.1", port, timeout=16)
    try:
        conn.request("POST", PATH, body, {
            "X-Hub-Signature-256": "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest(),
            "X-GitHub-Event": "issues",
        })
        result = conn.getresponse()
        result.read()
        return result.status
    finally:
        conn.close()


def check(binary):
    if not __debug__:
        raise SystemExit("Assertions required")
    pg = PostgresState(os.environ)
    assert pg._query("SELECT count(*) FROM agf_direct.issues;") == "0"
    fixture = Fixture()
    with tempfile.TemporaryDirectory(prefix="agf-direct-lock-") as directory, serve(fixture.listener()) as api_port, \
            serve(make_server(pg, SECRET, frozenset({(100, 20)}))) as intake_port:
        anchor = Path(directory) / "state"
        anchor.touch(mode=0o600)
        lock = os.open(str(anchor) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        original_start = direct.Direct.start

        def start(worker, setup, fd):
            return original_start(worker, dict(setup, lab_port=api_port), fd)

        def worker(state=anchor, fd=lock, transport=fixture):
            return direct.Direct(state, fd, PROJECT, App(),
                                 project_token=Credential("synthetic-project-token", "project-pat"),
                                 postgres=pg, test_transport=transport)

        def row():
            return pg._query("SELECT generation,completed_generation,coalesce(comment_id,0) FROM agf_direct.issues;")

        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(direct,"BINARY",binary), patch.object(direct.Direct,"start",start):
                try:
                    worker(transport=None)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Test PostgreSQL profile accepted the default Projects transport")
                first = worker()
                try:
                    other_anchor = Path(directory) / "other-state"
                    other_anchor.touch(mode=0o600)
                    other_lock = os.open(str(other_anchor) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
                    try:
                        fcntl.flock(other_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        try:
                            duplicate = worker(other_anchor, other_lock)
                        except (ValueError, EOFError, OSError):
                            pass
                        else:
                            duplicate.close()
                            raise AssertionError("One PostgreSQL repository allowed two direct workers")
                    finally:
                        os.close(other_lock)
                    first.stage(7)
                    assert row() == "1|0|0"
                    assert pg.get(20, 7)["generation"] == 1 and pg.get(20, 8) is None
                    picked = first.pick([1,0,0],pg)
                    assert picked["generation"] == 1 and picked["foreground"] == 0
                    read_operation = first.gate.read_operation

                    def race(identity, revision):
                        # The scan's operation is armed. Two signed deliveries advance
                        # the same issue before the gate reads and before Rust settles it.
                        assert post(intake_port) == 202
                        operation = read_operation(identity, revision)
                        assert operation[1] == 2 and json.loads(operation[0])["phase"] == "sent"
                        assert post(intake_port) == 202
                        return operation

                    with patch.object(first.gate, "read_operation", side_effect=race):
                        rejected = first.perform()
                    assert rejected["kind"] == "rescan", rejected
                    assert row() == "3|0|0" and fixture.writes == 0
                    assert pg._query("SELECT count(*) FROM agf_direct.native_ops;") == "0"
                    assert pg._query("""SELECT count(*) FROM agf_direct.native_log AS rejected
                         JOIN agf_direct.native_log AS armed USING(id,repo,num)
                         WHERE rejected.event='rejected-stale' AND rejected.revision=3
                           AND rejected.payload::jsonb->>'rejected_generation'='2'
                           AND armed.event='armed' AND armed.revision=2;""") == "1"
                    assert first.pick([1,0,0],pg)["generation"] == 3
                    result = first.perform()
                    assert result["kind"] == "write-uncertain", result
                    assert pg._query("SELECT string_agg(event,',' ORDER BY log_position) FROM agf_direct.native_log;") == "prepared,armed,rejected-stale,prepared,armed"
                    assert fixture.writes == 1 and fixture.status == "agent-ready"
                finally:
                    first.close()

                second = worker()
                try:
                    assert second.pick([1,0,0],pg) is None
                    second.offset = 130
                    assert second.pick([1,0,0],pg)["issue_number"] == 7
                    resolved = second.perform()
                    assert resolved["kind"] == "completed", resolved
                    assert row() == "3|3|71"
                    assert fixture.writes == 1
                    assert pg._query("SELECT count(*) FROM agf_direct.native_ops;") == "0"
                    assert pg._query("SELECT string_agg(event,',' ORDER BY log_position) FROM agf_direct.native_log;") == "prepared,armed,rejected-stale,prepared,armed,read,observed"
                    assert post(intake_port) == 202
                    assert second.pick([1,0,0],pg)["generation"] == 4
                    repeated = second.perform()
                    assert repeated["kind"] == "completed", repeated
                    assert row() == "4|4|71" and fixture.writes == 1
                    assert pg._query("SELECT count(*) FROM agf_direct.work_queue;") == "0"
                finally:
                    second.close()
        finally:
            os.close(lock)

    print("full direct worker: stale pre-send rejection preserved newer generations; signed HTTP 202; guarded status effect; restart and observed recovery; duplicate delivery completed; queue empty; one external effect")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())