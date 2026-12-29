import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.controller.store import Store
from agf.issues import direct
from mvp_rate_limits import Credential


def project(repo):
    return dict(repository_id=repo, owner="demo", repository="test" + str(repo),
                project_owner="demo", project_number=repo, trusted_author_ids=[7],
                enrolled_at="2025-01-01T00:00:00Z")


class Routing(unittest.TestCase):
    def test_selection(self):
        config = {"projects": [project(i) for i in range(1, 5)], direct.KEY: 1}
        self.assertEqual(direct.selection(config, None), 1)
        self.assertEqual(direct.owners(config), (1,))
        for invalid in [[], 2, ["2"], [True], [1], [2, 2], [2, 3, 4], [9]]:
            with self.subTest(extra=invalid), self.assertRaises(ValueError):
                direct.selection({**config, direct.EXTRA: invalid}, None)
        config[direct.EXTRA] = [2, 3]
        direct.selection(config, None)
        self.assertEqual(direct.owners(config), (1, 2, 3))
        config["projects"][1]["status_enabled"] = False
        with self.assertRaises(ValueError):
            direct.selection(config, None)
        del config[direct.KEY]
        with self.assertRaises(ValueError):
            direct.selection(config, None)

    def test_new_wake_does_not_dispatch_to_stale_owner(self):
        a, b = Mock(repo=1), Mock(repo=2)
        fleet = direct.Fleet({1: a, 2: b})
        a.pick.return_value = {"repository_id": 2}
        b.pick.return_value = {"repository_id": 1}
        self.assertIsNone(fleet.pick(None, None))
        self.assertFalse(fleet.wake(3, 10))
        fleet.wake(2, 10)
        b.wake.assert_called_once_with(2, 10)
        a.wake.assert_not_called()
        fleet.close()
        for worker in (a, b):
            worker.close.assert_called_once()


@unittest.skipUnless(os.environ.get("AGF_TEST_MULTI_BINARY"), "requires a built Linux worker")
class WorkerSmoke(unittest.TestCase):
    def test_shared_queue_restart_and_budget(self):
        import fcntl
        with tempfile.TemporaryDirectory() as root, patch.object(
                direct, "MULTI_BINARY", Path(os.environ["AGF_TEST_MULTI_BINARY"])):
            state = Path(root) / "state"
            store = Store(state)
            store.initialize()
            for repo in range(1, 5):
                store.register_boundary(repo, project(repo)["enrolled_at"])
            store.enable_scheduling()
            fd = os.open(str(state) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            self.addCleanup(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            def start():
                workers = direct.Fleet()
                self.addCleanup(workers.close)
                for repo in (1, 2, 3):
                    workers[repo] = direct.Direct(state, fd, project(repo), None,
                        project_token=Credential("fake-token-local", "project-pat"), repositories=(1, 2, 3))
                store.live_worker = workers
                return workers
            fleet = start()
            for repo in (1, 2, 3, 4):
                store.enqueue(repo, 20 + repo)
            for repo in (1, 2, 3, 4):
                row = fleet.pick([1, repo - 1, 0], store)
                self.assertEqual((row["repository_id"], row["issue_number"]), (repo, 20 + repo))
                if repo in fleet:
                    self.assertEqual(fleet[repo].number, 20 + repo)
            fleet.close()
            fleet.clear()
            with sqlite3.connect(state) as db:
                db.execute("INSERT INTO direct_budget VALUES(?,?)", (2, int(time.time()) + 600))
                db.execute("INSERT INTO native_ops VALUES(2,22,'test',1,0,0,?)", ('{"version":14}',))
            fleet = start()
            self.assertEqual(fleet.pick([1, 1, 0], store)["repository_id"], 3)
            fleet[3].stage(77)
            self.assertIsNotNone(store.get(3, 77))
            self.assertIsNone(store.get(1, 77))
            fleet.close()
            fleet.clear()
            with sqlite3.connect(state) as db:
                db.execute("UPDATE native_ops SET repo=4")
            with self.assertRaises(ValueError):
                start()
