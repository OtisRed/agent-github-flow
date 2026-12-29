import hashlib
import hmac
import http.client
import importlib.util
import json
import os
import select
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


@unittest.skipUnless(os.name == "posix" and importlib.util.find_spec("cryptography"), "POSIX and cryptography required")
class ServiceTests(unittest.TestCase):
    def test_standalone_cleanup_exception_requires_absent_state_and_legacy_config(self):
        from unittest.mock import patch
        from agf.controller import service

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "controller.sqlite"
            config = {"state_path": str(path), "_protected_archive_store": "untrusted"}
            with patch.object(service, "_load", side_effect=lambda _: dict(config)):
                loaded = service._load_archive("fixture", standalone_report=True)
                self.assertIsNone(loaded["_protected_archive_store"])
                with self.assertRaises(sqlite3.OperationalError):
                    service._load_archive("fixture")
                config["rust_decision_repository_id"] = 20
                with self.assertRaises(sqlite3.OperationalError):
                    service._load_archive("fixture", standalone_report=True)
                self.assertFalse(path.exists())
                del config["rust_decision_repository_id"]
                path.touch()
                with self.assertRaisesRegex(ValueError, "Unknown or incomplete"):
                    service._load_archive("fixture", standalone_report=True)

    def test_migration_requires_stopped_service_lock(self):
        from agf.controller.service import _lock, initialize, migrate_v1
        from agf.controller.store import Store
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'state.sqlite'
            config = {'state_path': str(state)}
            initialize(config)
            Store(state).enqueue(20, 7)
            with sqlite3.connect(state) as db:
                db.execute('DROP TABLE work_queue')
                db.execute('PRAGMA user_version=1')
            fd = _lock(str(state) + '.lock')
            try:
                with self.assertRaises(BlockingIOError):
                    migrate_v1(config)
                with sqlite3.connect(state) as db:
                    self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
            finally:
                os.close(fd)
            migrate_v1(config)
            self.assertEqual(Store(state).next_pending()['issue_number'], 7)

    def test_incompatible_state_stops_before_credentials_and_releases_startup_lock(self):
        from unittest.mock import patch
        from agf.controller.service import _lock, initialize, run
        from agf.controller.store import Store

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.sqlite"
            config = {"state_path": str(state), "webhook_secret_path": "unused-fixture-secret"}
            initialize(config)
            Store(state).enqueue(20, 7)
            with sqlite3.connect(state) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                db.execute("PRAGMA user_version=0")
            with patch("agf.controller.service.read_private_file") as credentials:
                with self.assertRaisesRegex(ValueError, "Unknown or incomplete MVP database"):
                    run(config)
                credentials.assert_not_called()
            fd = _lock(str(state) + ".lock")
            os.close(fd)
            with sqlite3.connect(state) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
                db.execute(f"PRAGMA user_version={version}")
            self.assertEqual(Store(state).next_pending()["issue_number"], 7)

    def test_promotion_worker_exit_stops_service_and_releases_lock(self):
        from unittest.mock import MagicMock, patch
        from agf.controller.service import _lock, initialize, run
        from agf.controller.store import Store

        class FakeThread:
            created = []

            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                self.target, self.args, self.alive = target, args, True
                self.joined = []
                FakeThread.created.append(self)

            def start(self):
                # The promotion worker exits immediately; the HTTP listener stays alive.
                if self.target is not server.serve_forever:
                    self.alive = False

            def is_alive(self):
                return self.alive

            def join(self, timeout=None):
                self.joined.append(timeout)

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.sqlite"
            config = {"app_id": 9, "installation_id": 10, "port": 0, "state_path": str(state),
                      "webhook_secret_path": "s", "project_token_path": "p", "app_key_path": "k",
                      "projects": [{"repository_id": 20, "owner": "Owner", "repository": "Project",
                                    "project_owner": "Owner", "project_number": 3,
                                    "enrolled_at": "2026-11-01T00:00:00Z", "trusted_author_ids": [10],
                                    "promotion_enabled": True}]}
            initialize(config)
            Store(state).enqueue(20, 7)
            server = MagicMock()
            with patch("agf.controller.service.read_private_file", return_value=b"synthetic"), \
                    patch("agf.controller.service.load_app_private_key", return_value=object()), \
                    patch("agf.controller.service.AppToken"), patch("agf.controller.service.GitHub"), \
                    patch("agf.controller.service.make_server", return_value=server), \
                    patch("agf.controller.service.signal.signal"), \
                    patch("agf.controller.service.run_promotions") as promotions, \
                    patch("agf.controller.service.threading.Thread", FakeThread):
                with self.assertRaisesRegex(RuntimeError, r"^Promotion worker stopped$"):
                    run(config)
            listener, worker = FakeThread.created
            self.assertIs(listener.target, server.serve_forever)
            self.assertIs(worker.target, promotions)
            stop = worker.args[0]
            self.assertTrue(stop.is_set())
            self.assertEqual(worker.joined, [10])
            server.shutdown.assert_called_once_with()
            self.assertEqual(listener.joined, [10])
            server.server_close.assert_called_once_with()
            fd = _lock(str(state) + ".lock")
            os.close(fd)
            self.assertEqual(Store(state).next_pending()["issue_number"], 7)

    def test_webhook_listener_exit_stops_live_worker_and_releases_lock(self):
        import threading
        from unittest.mock import MagicMock, patch
        from agf.controller.service import _lock, initialize, run
        from agf.controller.store import Store

        listener_may_exit = threading.Event()
        real_thread = threading.Thread
        observed = {}
        server = MagicMock()
        server.serve_forever.side_effect = lambda: listener_may_exit.wait(timeout=5)

        class CoordinatedThread(real_thread):
            def __init__(self, *, target, **kwargs):
                super().__init__(target=target, **kwargs)
                self.is_listener = target is server.serve_forever
                if self.is_listener:
                    observed["listener"] = self
                else:
                    observed["worker"] = self

            def start(self):
                super().start()
                if not self.is_listener:
                    # The worker releases the real listener, which must exit
                    # before the controller reaches its supervision loop.
                    listener = observed["listener"]
                    listener.join(timeout=5)
                    if listener.is_alive():
                        raise AssertionError("listener did not exit")

        def cooperating_worker(stop, *args, **kwargs):
            listener_may_exit.set()
            observed["stopped"] = stop.wait(timeout=5)

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.sqlite"
            config = {"app_id": 9, "installation_id": 10, "port": 0, "state_path": str(state),
                      "webhook_secret_path": "s", "project_token_path": "p", "app_key_path": "k",
                      "projects": [{"repository_id": 20, "owner": "Owner", "repository": "Project",
                                    "project_owner": "Owner", "project_number": 3,
                                    "enrolled_at": "2026-11-01T00:00:00Z", "trusted_author_ids": [10],
                                    "promotion_enabled": True}]}
            initialize(config)
            Store(state).enqueue(20, 7)
            with patch("agf.controller.service.read_private_file", return_value=b"synthetic"), \
                    patch("agf.controller.service.load_app_private_key", return_value=object()), \
                    patch("agf.controller.service.AppToken"), patch("agf.controller.service.GitHub"), \
                    patch("agf.controller.service.make_server", return_value=server), \
                    patch("agf.controller.service.signal.signal"), \
                    patch("agf.controller.service.run_promotions", cooperating_worker), \
                    patch("agf.controller.service.threading.Thread", CoordinatedThread):
                with self.assertRaisesRegex(RuntimeError, r"^Webhook listener stopped$"):
                    run(config)
            server.serve_forever.assert_called_once_with()
            self.assertFalse(observed["listener"].is_alive())
            self.assertIs(observed.get("stopped"), True, "worker was not signalled to stop")
            self.assertFalse(observed["worker"].is_alive(), "worker was not joined")
            server.shutdown.assert_not_called()
            server.server_close.assert_called_once_with()
            fd = _lock(str(state) + ".lock")
            os.close(fd)
            self.assertEqual(Store(state).next_pending()["issue_number"], 7)

    def test_private_service_single_owner_restart_and_signed_ping(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from agf.controller.service import initialize
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.close()
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            secret = b"synthetic-service-webhook-secret-value"
            for name, value in (("webhook", secret), ("pat", b"synthetic-project-token"), ("app.pem", pem)):
                path = root / name
                path.write_bytes(value)
                path.chmod(0o600)
            config = {"app_id": 9, "installation_id": 10, "port": port, "state_path": str(root / "state.sqlite"),
                      "webhook_secret_path": str(root / "webhook"), "project_token_path": str(root / "pat"),
                      "app_key_path": str(root / "app.pem"),
                      "projects": [{"repository_id": 20, "owner": "Owner", "repository": "Project",
                                    "project_owner": "Owner", "project_number": 3,
                                    "enrolled_at": "2026-11-01T00:00:00Z", "trusted_author_ids": [10]}]}
            initialize(config)
            config_path = root / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            config_path.chmod(0o600)
            # Keep this test completely offline: the production service has
            # no test switch, and the synthetic client scans no remote repos.
            script = ("import sys; sys.path.insert(0, " + repr(str(ROOT / "src")) + "); "
                      "import agf.controller.service as mvp_service; mvp_service.GitHub.reconciliation_candidates=lambda *a, proofs=None: []; "
                      "import runpy; runpy.run_path(" + repr(str(ROOT / "src/mvp_service.py")) + ", run_name='__main__')")
            command = [sys.executable, "-c", script, "run", str(config_path)]
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 10
                connected = False
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                        signature = "sha256=" + hmac.new(secret, b"{}", hashlib.sha256).hexdigest()
                        connection.request("POST", "/agent-github-flow/webhook", body=b"{}",
                                           headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": signature})
                        response = connection.getresponse()
                        connected = response.status == 204
                        response.read()
                        connection.close()
                        break
                    except OSError:
                        time.sleep(0.1)
                self.assertTrue(connected, "service did not start")
                self.assertTrue(select.select([process.stdout], [], [], 10)[0], "startup reconciliation not logged")
                self.assertEqual(process.stdout.readline().strip(), b"FLOW scan: startup candidates queued")
                duplicate = subprocess.run(command, capture_output=True, timeout=10)
                self.assertNotEqual(duplicate.returncode, 0)
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0)
            self.assertNotIn(secret, stdout + stderr)
            restarted = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                time.sleep(0.5)
                self.assertIsNone(restarted.poll())
            finally:
                if restarted.poll() is None:
                    restarted.send_signal(signal.SIGTERM)
                restarted.communicate(timeout=10)
