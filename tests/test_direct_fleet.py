import os
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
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
    def test_native_busy_is_not_an_empty_queue_or_permission_to_replay(self):
        worker = Mock(repo=1, number=10, offset=0, pr=None)
        worker.exchange.return_value = {"kind": "queue-busy"}
        with self.assertRaises(direct.QueueBusy):
            direct.Direct.pick(worker, (), Mock())
        self.assertIsNone(worker.number)
        worker.exchange.assert_called_once()

        worker.number = 10
        worker.exchange.reset_mock()
        with self.assertRaises(direct.QueueBusy):
            direct.Direct.perform(worker)
        self.assertIsNone(worker.number)
        worker.exchange.assert_called_once()

        worker.exchange.return_value = {"kind": "refused"}
        self.assertEqual(direct.Direct.perform(worker)["kind"], "refused")
        worker.exchange.return_value = {"kind": "queue-busy"}
        with self.assertRaises(ValueError):
            direct.Direct.perform(worker, "park", number=10, proof={})

    def test_selection(self):
        config = {"projects": [project(i) for i in range(1, 8)], direct.KEY: 1}
        self.assertEqual(direct.selection(config, None), 1)
        self.assertEqual(direct.owners(config), (1,))
        for invalid in [[], 2, ["2"], [True], [1], [2, 2], [2, 3, 4, 5, 6, 7], [9]]:
            with self.subTest(extra=invalid), self.assertRaises(ValueError):
                direct.selection({**config, direct.EXTRA: invalid}, None)
        for size in range(2, 7):
            config[direct.EXTRA] = list(range(2, size + 1))
            self.assertEqual(direct.selection(config, None), 1)
            self.assertEqual(direct.owners(config), tuple(range(1, size + 1)))
        config[direct.EXTRA] = [2, 3, 4, 5, 6, 7]
        self.assertEqual(direct.selection(config, None, postgres_test=True), 1)
        self.assertEqual(len(direct.owners(config)), 7)
        with self.assertRaises(ValueError):
            direct.selection(config, None)
        config["projects"].append(project(8))
        config[direct.EXTRA].append(8)
        with self.assertRaises(ValueError):
            direct.selection(config, None, postgres_test=True)
        config[direct.EXTRA] = [2, 3]
        direct.selection(config, None)
        self.assertEqual(direct.owners(config), (1, 2, 3))
        config["projects"][1]["status_enabled"] = False
        with self.assertRaises(ValueError):
            direct.selection(config, None)
        del config[direct.KEY]
        with self.assertRaises(ValueError):
            direct.selection(config, None)

    def test_wake_only_falls_back_when_worker_confirms_no_write_started(self):
        worker = Mock(repo=1, offset=0, closed=False, poisoned=False)
        worker.channel.acquire.return_value = True
        for outcome in ("wake-not-started", "queued", "refused"):
            with self.subTest(outcome=outcome):
                worker.reset_mock()
                worker._exchange.return_value = {"kind": outcome}
                if outcome == "refused":
                    with self.assertRaises(ValueError):
                        direct.Direct.wake(worker, 1, 10)
                else:
                    self.assertIs(direct.Direct.wake(worker, 1, 10), outcome == "queued")
                self.assertEqual(worker.gate.check_owner.call_count, int(outcome == "wake-not-started"))
                worker._exchange.assert_called_once()
                worker.channel.release.assert_called_once()

    def test_waiting_archive_is_unconfirmed_without_replaying(self):
        from agf.archive.policy import ArchivePending, ArchiveProgress
        worker = Mock()
        worker.perform.return_value = {"kind": "waiting"}
        with self.assertRaises(ArchivePending) as caught:
            direct.Direct.park(worker, 17, {})
        worker.perform.assert_called_once_with("park", number=17, proof={})
        progress = ArchiveProgress()
        progress.stage = "mutation"
        self.assertEqual(progress.failure(caught.exception),
                         ("unconfirmed", "archive-unconfirmed stage=mutation cause=direct-waiting"))
        self.assertIn("invalid-data", progress.failure(ValueError())[1])
        worker.perform.return_value = {"kind": "archived"}
        self.assertEqual(direct.Direct.park(worker, 17, {}), "archived")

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
        self.exercise(3, "MULTI_BINARY")
        self.exercise(6, "FLEET_BINARY")

    def exercise(self, size, image):
        import fcntl
        with tempfile.TemporaryDirectory() as root, patch.object(
                direct, image, Path(os.environ["AGF_TEST_MULTI_BINARY"])):
            state = Path(root) / "state"
            store = Store(state)
            store.initialize()
            for repo in range(1, size + 2):
                store.register_boundary(repo, project(repo)["enrolled_at"])
            store.enable_scheduling()
            fd = os.open(str(state) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            self.addCleanup(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            def start():
                workers = direct.Fleet()
                self.addCleanup(workers.close)
                for repo in range(1, size + 1):
                    workers[repo] = direct.Direct(state, fd, project(repo), None,
                        project_token=Credential("fake-token-local", "project-pat"), repositories=tuple(range(1, size + 1)))
                store.live_worker = workers
                return workers
            fleet = start()
            for repo in range(1, size + 2):
                store.enqueue(repo, 20 + repo)
            self.assertEqual(fleet.pick([1, 0, 0], store)["repository_id"], 1)
            with closing(sqlite3.connect(state, isolation_level=None)) as holder:
                self.assertEqual(holder.execute("PRAGMA journal_mode").fetchone()[0], "delete")
                holder.execute("BEGIN EXCLUSIVE")
                with self.assertRaises(direct.QueueBusy):
                    fleet[1].perform()
                with self.assertRaises(direct.QueueBusy):
                    fleet.pick([1, 0, 0], store)
                self.assertEqual(fleet[1].exchange({"action": "pick", "rotation": [1, 0, 0], "offset": 0}),
                                 {"kind": "refused"})
                self.assertEqual(fleet[1].exchange({"action": "run", "auth": {}, "offset": 0}),
                                 {"kind": "refused"})
                self.assertEqual(fleet[1].exchange({"action": "wake", "repo": 1, "number": 99, "offset": 0}),
                                 {"kind": "refused"})
                self.assertFalse(fleet[1].wake(1, 99))
                holder.rollback()
            self.assertIsNone(store.get(1, 99))
            for repo in range(1, size + 2):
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
                db.execute("UPDATE native_ops SET repo=?", (size + 1,))
            with self.assertRaises(ValueError):
                start()
