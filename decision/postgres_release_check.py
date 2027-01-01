"""Exercise the release topology on Mikrus with synthetic GitHub endpoints."""

import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path

from postgres_controller_check import (
    BOUNDARY, PROJECT, ROOT, SECRET, ControllerFixture, free_port, listening, post,
    serve, stop_with_request_in_flight, wait_until,
)
from agf.controller import service
from agf.controller.postgres import PostgresState
from agf.controller.postgres_migration import postgres_snapshot, sqlite_snapshot
from agf.controller.postgres_release import CANDIDATE, PostgresRelease, prepare, ready_grants, rollback, scope
from agf.controller.postgres_runtime import Endpoint
from agf.controller.store import Store
from agf.issues import direct


OWNERS = (20, 21, 22, 23, 24, 25, CANDIDATE)
PYTHON = (30, 31)
ALL = (*OWNERS, *PYTHON)


def project(repo):
    identity = {"owner": "OtisRed", "repository": "SEcosystem-Next"} if repo == CANDIDATE else {}
    return dict(PROJECT, repository_id=repo, promotion_enabled=False, **identity)


class CandidateFixture(ControllerFixture):
    def __init__(self):
        super().__init__(CANDIDATE)
        self.item["content"]["repository_url"] = "https://api.github.com/repos/OtisRed/SEcosystem-Next"

    def __call__(self, path, token, *, body=None):
        root = "/repos/OtisRed/SEcosystem-Next"
        if path == root:
            return dict(id=CANDIDATE, full_name="OtisRed/SEcosystem-Next"), None
        return super().__call__(path.replace(root, "/repos/Owner/Project", 1), token, body=body)


def config(port, directory, state):
    return service.validate_config(dict(
        app_id=100, installation_id=100, port=port, state_path=str(state),
        webhook_secret_path=str(directory / "synthetic-webhook-key"),
        project_token_path=str(directory / "must-not-read-project-token"),
        app_key_path=str(directory / "must-not-read-app-key"), archive_enabled=False,
        projects=[project(repo) for repo in ALL], **{direct.KEY: OWNERS[0], direct.EXTRA: list(OWNERS[1:])},
    ), postgres_test=True)


def launch(port, directory, binary):
    with ExitStack() as stack:
        endpoints = {}
        for repo in ALL:
            fixture = CandidateFixture() if repo == CANDIDATE else ControllerFixture(repo)
            endpoints[repo] = Endpoint(stack.enter_context(serve(fixture.listener())), fixture)
        profile = PostgresRelease(PostgresState(os.environ), binary, endpoints)
        service.run(config(port, directory, directory / "pilot.sqlite"), postgres_controller=profile)


def seed(source):
    local = Store(source)
    local.initialize()
    for repo in ALL:
        local.register_boundary(repo, BOUNDARY)
    local.enable_scheduling()
    for repo in (CANDIDATE, *PYTHON):
        local.enqueue(repo, 6)
        local.complete(repo, 6, 1)
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript((ROOT / "decision/src/direct/schema.sql").read_text())
        db.execute("CREATE TABLE release_fixture(value TEXT)")
        db.execute("INSERT INTO release_fixture VALUES ('untouched')")


def check(directory, binary):
    pg = PostgresState(os.environ)
    source = directory / "source.sqlite"
    pilot = directory / "pilot.sqlite"
    seed(source)
    before = sqlite_snapshot(source)
    prepare(source, pilot, pg, OWNERS)
    invalid = directory / "must-not-publish.sqlite"
    try:
        prepare(source, invalid, pg, OWNERS)
    except OSError:
        pass
    else:
        raise AssertionError("Prepared a pilot against a populated PostgreSQL database")
    assert not invalid.exists()
    assert scope(sqlite_snapshot(pilot)) == set(PYTHON)
    assert scope(postgres_snapshot(pg)) == set(OWNERS)
    local = Store(pilot)
    secret_file = directory / "synthetic-webhook-key"
    secret_file.touch(mode=0o600)
    secret_file.write_bytes(SECRET)

    port = free_port()
    logs = directory / "controller.log"
    with logs.open("w") as stream:
        child = subprocess.Popen([sys.executable, __file__, "--serve", str(port),
                                  str(directory), str(binary)], stdout=stream, stderr=subprocess.STDOUT)
        try:
            wait_until(lambda: listening(port), child)
            wait_until(lambda: "FLOW scan: startup candidates queued" in logs.read_text(), child)
            assert post(port, 99) == 204
            assert post(port, CANDIDATE, signed=False) == 401
            assert post(port, PYTHON[0], installation=999) == 403
            def state(repo):
                return (pg if repo in OWNERS else local).get(repo, 7)

            baseline = {repo: (state(repo) or {}).get("generation", 0) for repo in ALL}
            for repo in ALL:
                assert post(port, repo) == 202

            def done():
                return all((row := state(repo)) and row["generation"] == row["completed_generation"]
                           and row["generation"] > baseline[repo] and row["comment_id"] == 71 for repo in ALL)

            wait_until(done, child)
            completed = {repo: state(repo)["completed_generation"] for repo in ALL}
            backup = pilot.with_name(pilot.name + ".backup")
            wait_until(backup.is_file, child)
            assert scope(sqlite_snapshot(backup)) == set(ALL)
            assert all(local.get(repo, 7) is None for repo in OWNERS)
            assert all(pg.get(repo, 7) is None for repo in PYTHON)
            try:
                rollback(pilot, directory / "must-not-exist.sqlite", pg, OWNERS)
            except (BlockingIOError, OSError):
                pass
            else:
                raise AssertionError("Running pilot allowed a stopped SQLite export")
            stop_with_request_in_flight(pg, port, child)
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGTERM)
            assert child.wait(timeout=25) == 0, logs.read_text()[-2200:]

    assert pg._query("SELECT count(*) FROM agf_direct.native_log WHERE event='receipt' AND num=7;") == "7"
    assert pg.get(99, 7) is None and local.get(99, 7) is None
    pg._query(f"""INSERT INTO agf_direct.workspace_ready VALUES ({CANDIDATE},7,{completed[CANDIDATE]},71)
        ON CONFLICT (repository_id,issue_number) DO UPDATE SET generation=excluded.generation;""")
    with closing(sqlite3.connect(pilot)) as db, db:
        db.execute("INSERT OR REPLACE INTO workspace_ready VALUES (30,7,?,71)", (completed[30],))
    assert set(map(tuple, ready_grants(local, pg, OWNERS, [CANDIDATE, 30]))) == {
        (CANDIDATE, 7, 71), (30, 7, 71),
    }
    pg.enqueue(CANDIDATE, 7)
    assert ready_grants(local, pg, OWNERS, [CANDIDATE, 30]) == [[30, 7, 71]]
    target = directory / "return.sqlite"
    rollback(pilot, target, pg, OWNERS)
    assert sqlite_snapshot(source) == before
    restored = Store(target)
    assert restored.release_binding() is None and local.release_binding() is not None
    assert all(restored.get(repo, 7)["completed_generation"] == completed[repo] for repo in ALL)
    assert restored.get(22, 8)["generation"] == 1
    assert restored.get(CANDIDATE, 7)["generation"] == completed[CANDIDATE] + 1
    assert {row["issue_number"] for row in sqlite_snapshot(target)["tables"]["work_queue"]} == {7, 8}
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("SELECT value FROM release_fixture").fetchone() == ("untouched",)
        assert db.execute("SELECT count(*) FROM native_log WHERE event='receipt'").fetchone() == (7,)
    pg._query(f"""INSERT INTO agf_direct.native_log(repo,num,id,revision,event,at,payload)
        VALUES ({CANDIDATE},7,'synthetic-fence',2,'quarantine',0,'{{}}');""")
    blocked = directory / "must-not-restore-fence.sqlite"
    try:
        rollback(pilot, blocked, pg, OWNERS)
    except ValueError as exc:
        assert "native recovery fence" in str(exc)
    else:
        raise AssertionError("SQLite rollback crossed a native recovery fence")
    assert not blocked.exists()
    print("release topology: 7 Rust plus 2 Python, 9 completions, 7 receipts, current grants and unified backup")
    print("rollback: in-flight signed request preserved, distinct SQLite restored, original and auxiliary data preserved")


if __name__ == "__main__":
    if sys.argv[1] == "--serve":
        launch(int(sys.argv[2]), Path(sys.argv[3]).resolve(), Path(sys.argv[4]).resolve())
    else:
        directory = Path(sys.argv[2]).resolve()
        os.chmod(directory, 0o700)
        check(directory, Path(sys.argv[1]).resolve())
