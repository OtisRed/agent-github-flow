"""Acceptance for the full PostgreSQL-backed controller on a dedicated test schema."""
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing

from postgres_check import COMMENT, Fixture, PROJECT, SECRET, serve
from agf.controller import service
from agf.controller.postgres import PostgresState
from agf.controller.postgres_migration import import_postgres, postgres_snapshot, restore_sqlite, sqlite_snapshot
from agf.controller.postgres_runtime import Endpoint, PostgresController
from agf.controller.store import Store
from agf.issues import direct
from mvp_github import STATUS_MUTATION
from test_mvp_github import FakeTransport


REPO_COUNT = int(os.environ.get("AGF_TEST_REPO_COUNT", "3"))
if REPO_COUNT not in (3, 6, 7):
    raise ValueError("Expected three, six, or seven isolated repositories")
REPOS = tuple(range(20, 20 + REPO_COUNT))
BOUNDARY = PROJECT["enrolled_at"]
ROOT = Path(__file__).resolve().parents[1]


class ControllerFixture(FakeTransport):
    listener = Fixture.listener

    def __init__(self, repo):
        super().__init__()
        self.repo = repo

    def __call__(self, path, token, *, body=None):
        if path == "/repos/Owner/Project":
            return {"id": self.repo, "full_name": "Owner/Project"}, None
        if "/comments?" in path:
            return [dict(COMMENT)], None
        if path.startswith("/repos/Owner/Project/issues?"):
            return [], None
        if (body or {}).get("query") == STATUS_MUTATION:
            self.status = self.rest_status = "agent-ready"
        result = super().__call__(path, token, body=body)
        self.calls.clear()
        return result


def launch(port, directory, binary):
    token_path = directory / "synthetic-webhook-key"
    state_path = directory / "controller.marker"
    config = service.validate_config(dict(
        app_id=100, installation_id=100, port=port, state_path=str(state_path),
        webhook_secret_path=str(token_path), project_token_path=str(directory / "must-not-read-project-token"),
        app_key_path=str(directory / "must-not-read-app-key"), archive_enabled=False,
        projects=[dict(PROJECT, repository_id=repo, promotion_enabled=False) for repo in REPOS],
        **{direct.KEY: REPOS[0], direct.EXTRA: list(REPOS[1:])},
    ), postgres_test=True)
    pg = PostgresState(os.environ)
    pg.backup_path = directory / "controller-backup.json"
    with ExitStack() as stack:
        endpoints = {}
        for repo in REPOS:
            fixture = ControllerFixture(repo)
            endpoints[repo] = Endpoint(stack.enter_context(serve(fixture.listener())), fixture)
        service.run(config, postgres_controller=PostgresController(pg, endpoints, binary, native_ingress=os.environ.get("AGF_TEST_NATIVE_INGRESS") == "1"))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_until(predicate, child, seconds=100):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Controller stopped with code {child.returncode}")
        if predicate():
            return
        time.sleep(0.25)
    raise TimeoutError("Controller acceptance condition not reached")


def post(port, repo, number=7, *, installation=100, signed=True):
    import hashlib
    import hmac
    from http.client import HTTPConnection

    body = json.dumps({"action": "opened", "repository": {"id": repo},
                       "installation": {"id": installation}, "issue": {"number": number}}).encode()
    signature = hmac.new(SECRET, body, hashlib.sha256).hexdigest() if signed else "0" * 64
    conn = HTTPConnection("127.0.0.1", port, timeout=16)
    try:
        conn.request("POST", "/agent-github-flow/webhook", body, {
            "X-Hub-Signature-256": "sha256=" + signature,
            "X-GitHub-Event": "issues",
        })
        result = conn.getresponse()
        result.read()
        return result.status
    finally:
        conn.close()


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=.25):
            return True
    except OSError:
        return False


def stop_with_request_in_flight(pg, port, child):
    import hashlib
    import hmac
    from http.client import HTTPResponse

    body = json.dumps({"action": "opened", "repository": {"id": 22},
                       "installation": {"id": 100}, "issue": {"number": 8}}).encode()
    signature = hmac.new(SECRET, body, hashlib.sha256).hexdigest()
    headers = ("POST /agent-github-flow/webhook HTTP/1.1\r\nHost: localhost\r\n"
               f"X-Hub-Signature-256: sha256={signature}\r\nX-GitHub-Event: issues\r\n"
               f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode()
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(headers + body[:-1])
        time.sleep(0.35)
        child.send_signal(signal.SIGTERM)
        wait_until(lambda: not listening(port), child, seconds=5)
        try:
            postgres_snapshot(pg)
        except OSError:
            pass
        else:
            raise AssertionError("Stopped export acquired leases before a pending webhook finished")
        conn.sendall(body[-1:])
        response = HTTPResponse(conn)
        response.begin()
        response.read()
        assert response.status == 202

def check(directory, binary):
    pg = PostgresState(os.environ)
    fixture_path = directory / "source.sqlite"
    fixture = Store(fixture_path)
    fixture.initialize()
    for repo in REPOS:
        fixture.register_boundary(repo, BOUNDARY)
    fixture.enable_scheduling()
    fixture.enqueue(20, 6)
    fixture.complete(20, 6, 1)
    with closing(sqlite3.connect(fixture_path)) as db:
        db.executescript((ROOT / "decision/src/direct/schema.sql").read_text())
    source = sqlite_snapshot(fixture_path)
    import_postgres(pg, source)

    secret_file = directory / "synthetic-webhook-key"
    secret_file.write_bytes(SECRET)
    secret_file.chmod(0o600)
    (directory / "controller.marker").touch(mode=0o600)
    port = free_port()
    logs = directory / "controller.log"
    with logs.open("w") as stream:
        child = subprocess.Popen([sys.executable, __file__, "--serve", str(port),
                                  str(directory), str(binary)], stdout=stream, stderr=subprocess.STDOUT)
        try:
            wait_until(lambda: listening(port), child)
            if os.environ.get("AGF_TEST_INGRESS_MEASURE") == "1":
                wait_until(lambda: "FLOW scan: startup candidates queued" in logs.read_text(), child)
            assert post(port, 99) == 204
            assert post(port, 20, 99, signed=False) == 401
            assert post(port, 20, 99, installation=999) == 403
            assert pg.get(20, 99) is None
            for repo in REPOS:
                assert post(port, repo) == 202

            def done():
                rows = [pg.get(repo, 7) for repo in REPOS]
                return all(row and row["generation"] == row["completed_generation"] >= 1
                           and row["comment_id"] == 71 for row in rows) and pg.queue_stats()[0] == 0

            wait_until(done, child)
            if os.environ.get("AGF_TEST_INGRESS_MEASURE") == "1":
                from postgres_ingress_measure import measure
                idle = measure(child, lambda: time.sleep(6))

                request_count = 42 if len(REPOS) > 3 else 18

                def burst():
                    for _ in range(request_count // len(REPOS)):
                        old = {repo: pg.get(repo, 7)["generation"] for repo in REPOS}
                        for repo in REPOS:
                            assert post(port, repo) == 202
                        wait_until(lambda: done() and all(pg.get(repo, 7)["generation"] > old[repo]
                                                        for repo in REPOS), child)

                active = measure(child, burst)
                print("ingress resources", json.dumps({
                    "mode": "rust" if os.environ.get("AGF_TEST_NATIVE_INGRESS") == "1" else "python",
                    "requests": request_count, "repositories": len(REPOS), "idle": idle, "active": active,
                }), flush=True)
            if os.environ.get("AGF_TEST_NATIVE_INGRESS") == "1":
                previous = pg.get(20, 7)["generation"]
                # This write bypasses ingress IPC. The controller must pick
                # it up using the bounded fallback, even without a wake.
                pg.enqueue(20, 7)
                wait_until(lambda: done() and pg.get(20, 7)["generation"] > previous, child)
                previous = pg.get(20, 7)["generation"]
                assert pg._query("""SELECT pg_terminate_backend(pid) FROM pg_stat_activity
                     WHERE datname=current_database() AND usename=current_user
                       AND application_name='agf-test-intake' AND pid<>pg_backend_pid();""") == "t"
                deadline = time.monotonic() + 15
                while post(port, 20) != 202:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Ingress did not reconnect")
                    time.sleep(.2)
                wait_until(lambda: done() and pg.get(20, 7)["generation"] > previous, child)
            wait_until(lambda: (directory / "controller-backup.json").is_file(), child)
            assert pg.get(99, 7) is None
            try:
                postgres_snapshot(pg)
            except OSError:
                pass
            else:
                raise AssertionError("Stopped export accepted an active worker")
            stop_with_request_in_flight(pg, port, child)
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGTERM)
            try:
                code = child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
                raise
            if code != 0:
                raise RuntimeError(f"Controller shutdown failed with code {code}. See {logs}")
    text = logs.read_text()
    assert "FLOW scan: startup candidates queued" in text
    assert "FLOW attention: backup-failed" not in text
    assert not (directory / "must-not-read-app-key").exists()
    assert not (directory / "must-not-read-project-token").exists()
    assert pg._query("""SELECT count(*) FROM agf_direct.native_log
                        WHERE event='receipt' AND num=7;""") == str(len(REPOS))

    pg.enqueue(21, 9)
    pg._query("""BEGIN;
      UPDATE agf_direct.issues SET error_code='v14-status',retry_after=253402300799,
          uncertain_since=extract(epoch FROM clock_timestamp()),uncertain_target='agent-ready',
          uncertain_generation=1 WHERE repository_id=21 AND issue_number=9;
      INSERT INTO agf_direct.native_ops VALUES(21,9,'synthetic-recovery',2,0,1,'{"version":14}');
      INSERT INTO agf_direct.native_log(repo,num,id,revision,event,at,payload)
          VALUES(21,9,'synthetic-recovery',2,'quarantine',0,'{"version":14}');
      UPDATE agf_direct.backend_version SET version=16;
      COMMIT;""")
    after = postgres_snapshot(pg)
    try:
        import_postgres(pg, source)
    except OSError:
        pass
    else:
        raise AssertionError("A second import into a populated database succeeded")
    assert postgres_snapshot(pg) == after
    aligned = directory / "return.sqlite"
    restore_sqlite(fixture_path, aligned, after)
    assert sqlite_snapshot(fixture_path) == source
    assert sqlite_snapshot(aligned) == after
    returned = Store(aligned)
    assert returned.get(22, 8)["generation"] == 1 and returned.next_pending()["issue_number"] == 8
    for repo in REPOS:
        assert returned.get(repo, 7)["completed_generation"] == pg.get(repo, 7)["completed_generation"]
    print(f"full controller: {len(REPOS)} repositories and {len(REPOS)} effects; scan, backup and in-flight export verified")
    print(f"rollback: {len(REPOS)} completions, a pending issue and v16 quarantine restored; original SQLite unchanged")


if __name__ == "__main__":
    if sys.argv[1] == "--serve":
        launch(int(sys.argv[2]), Path(sys.argv[3]).resolve(), Path(sys.argv[4]).resolve())
    else:
        saved = Path(sys.argv[2]).resolve()
        os.chmod(saved, 0o700)
        check(saved, Path(sys.argv[1]).resolve())