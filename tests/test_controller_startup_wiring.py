import importlib.util
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class _Stop(Exception):
    pass


def _project(repository_id, author, *, promotion):
    return {"repository_id": repository_id, "owner": "o%d" % repository_id, "repository": "r%d" % repository_id,
            "project_owner": "p%d" % repository_id, "project_number": repository_id,
            "trusted_author_ids": [author], "enrolled_at": "2026-01-01T00:00:00Z",
            "promotion_enabled": promotion}


def _config(directory, projects):
    return {"app_id": 1, "installation_id": 2, "port": 1, "state_path": str(Path(directory) / "state.sqlite"),
            "webhook_secret_path": "/fixture/secret", "project_token_path": "/fixture/pat",
            "app_key_path": "/fixture/key", "projects": projects}


@unittest.skipUnless(os.name == "posix" and importlib.util.find_spec("cryptography"),
                     "POSIX and cryptography required")
class StartupWiringTests(unittest.TestCase):
    def test_busy_pick_and_worker_checkpoint_return_to_fresh_queue_turns(self):
        from agf.controller import service
        with tempfile.TemporaryDirectory() as directory:
            config = service.validate_config(_config(directory, [_project(11, 101, promotion=False)]))
            service.initialize(config)
            busy = sqlite3.OperationalError("synthetic queue contention")
            busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
            maintenance = SimpleNamespace(nightly=False, backup=False, collect=False, advance_deadline=False)
            row = {"repository_id": 11, "issue_number": 14, "generation": 1, "foreground": 1}
            new_row = {**row, "generation": 2}
            with patch.object(service, "read_private_file", return_value=b"fixture"), \
                    patch.object(service, "load_app_private_key"), patch.object(service, "AppToken"), \
                    patch.object(service, "GitHub"), patch.object(service, "build_readers", return_value={}), \
                    patch.object(service, "make_server"), patch.object(service.threading, "Thread"), \
                    patch.object(service.signal, "signal"), patch.object(service, "NightlyArchive"), \
                    patch.object(service, "plan_maintenance", side_effect=[maintenance] * 3 + [_Stop()]), \
                    patch.object(service.Store, "next_pending",
                                 side_effect=[None, service.direct.QueueBusy(), row, new_row]) as pick, \
                    patch.object(service, "process_one", side_effect=[busy, {"kind": "completed"}]) as process:
                with self.assertRaises(_Stop):
                    service.run(config)
            self.assertEqual(pick.call_count, 4)
            self.assertEqual([call.kwargs["row"] for call in process.call_args_list], [row, new_row])

    def test_duplicate_repository_id_is_rejected_by_config_validation(self):
        from agf.controller import service
        with tempfile.TemporaryDirectory() as directory:
            config = _config(directory, [_project(11, 101, promotion=False), _project(11, 202, promotion=False)])
            with self.assertRaisesRegex(ValueError, "Duplicate project"):
                service.validate_config(config)

    def test_two_repositories_get_isolated_tokens_clients_and_routing(self):
        from agf.controller import service
        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory, 0o700)
            config = service.validate_config(_config(
                directory, [_project(11, 101, promotion=True), _project(22, 202, promotion=False)]))
            service.initialize(config)
            key = object()
            threads, server_kwargs = [], {}

            def thread(*args, **kwargs):
                fake = MagicMock(**{"is_alive.return_value": True})
                threads.append((kwargs, fake))
                return fake

            def server(*args, **kwargs):
                server_kwargs.update(kwargs)
                return MagicMock()

            with patch.object(service, "read_private_file", return_value=b"fixture"), \
                    patch.object(service, "load_app_private_key", return_value=key), \
                    patch.object(service, "AppToken", side_effect=lambda *a, **k: ("token", a, k)) as token, \
                    patch.object(service, "GitHub", side_effect=lambda **k: ("client", k)) as github, \
                    patch.object(service, "build_readers", return_value={}) as readers, \
                    patch.object(service, "make_server", side_effect=server), \
                    patch.object(service.threading, "Thread", side_effect=thread), \
                    patch.object(service.signal, "signal"), patch.object(service, "NightlyArchive"), \
                    patch.object(service, "plan_maintenance", side_effect=_Stop):
                with self.assertRaises(_Stop):
                    service.run(config)

            scopes = [(c.args[2], c.kwargs.get("purpose")) for c in token.call_args_list]
            self.assertEqual(scopes, [(11, None), (11, None), (22, None), (22, None)])
            self.assertTrue(all(c.args[:2] == (1, 2) and c.args[3] is key for c in token.call_args_list))
            calls = [c.kwargs for c in github.call_args_list]
            self.assertEqual([(c["repository_id"], c["owner"], c["repository"], c["project_number"]) for c in calls],
                             [(11, "o11", "r11", 11)] * 2 + [(22, "o22", "r22", 22)] * 2)
            for c in calls:
                self.assertEqual(c["app_token"][1][2], c["repository_id"])
            self.assertEqual(len({id(c["app_token"]) for c in calls}), 4)
            clients = readers.call_args.kwargs["clients"]
            self.assertEqual(set(clients), {11, 22})
            self.assertEqual(clients[11][0][1]["repository_id"], 11)
            self.assertEqual(clients[22][0][1]["repository_id"], 22)
            self.assertEqual(clients[11][2], frozenset({101}))
            self.assertEqual(clients[22][2], frozenset({202}))
            self.assertIsNone(clients[11][3])
            self.assertEqual(server_kwargs["status_repositories"], frozenset({11, 22}))

            promotion = [k for k, _ in threads if k.get("target") is service.run_promotions]
            self.assertEqual(len(promotion), 1)
            routed = promotion[0]["kwargs"]["quickfix_queue"]
            closed = server_kwargs["quickfix_closed"]
            closed(11, 202)  # other repository's author
            closed(22, 202)  # promotion paused for repository 22
            closed(33, 101)  # unknown repository
            self.assertTrue(routed.empty())
            closed(11, 101)
            self.assertEqual(routed.get_nowait(), 11)
            self.assertTrue(routed.empty())
