"""Linux release smoke. Run offline in an isolated unit on synthetic state only."""
from pathlib import Path
import os
import socket
import sqlite3
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from agf.controller import service
from agf.controller.store import Store
from agf.issues import direct, project_gate

since = "2026-11-01T00:00:00Z"
project = dict(repository_id=20, owner="Owner", repository="Project",
               project_owner="Owner", project_number=3, trusted_author_ids=[10, 99],
               enrolled_at=since, pr_flow_enabled=False, pr_flow_app_author_id=99,
               pr_flow_enrolled_at=since)


def check(directory):
    assert os.geteuid() != 0 and __debug__
    assert [name for _, name in socket.if_nameindex()] == ["lo"]
    fake = directory / "synthetic"
    fake.write_text("invalid")
    fake.chmod(0o600)
    try:
        project_gate.memory_token(fake)
    except ValueError:
        print("Invalid credential rejected, swap entries", len(Path("/proc/swaps").read_text().splitlines()) - 1)
    else:
        raise AssertionError("Invalid credential accepted")
    config = {"projects": [project], direct.KEY: 20}
    assert direct.selection(config, None) == 20
    try:
        direct.selection(config, 20)
    except ValueError:
        pass
    else:
        raise AssertionError("Conflicting owners")
    state = directory / "state"
    lock = service._lock(str(state) + ".lock")
    try:
        store = Store(state)
        store.initialize()
        store.enable_scheduling()
        store.register_boundary(20, since)
        child = direct.Direct(state, lock, project, lambda: None, project_token="synthetic")
        try:
            child.wake(20, 7)
            row = child.pick((1, 0, 0), store)
            assert (row["repository_id"], row["issue_number"]) == (20, 7)
        finally:
            child.close()
        try:
            store.downgrade()
        except ValueError:
            pass
        else:
            raise AssertionError("Downgrade with pending work")
        with sqlite3.connect(state) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 14
        print("PASS release handshake, single selector, queue, downgrade guard")
    finally:
        os.close(lock)


if __name__ == "__main__":
    if not __debug__ or os.geteuid() == 0:
        raise SystemExit("Requires unprivileged user and enabled assertions")
    direct.BINARY = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
