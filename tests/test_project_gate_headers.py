import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.issues.project_gate import Pool
from mvp_rate_limits import Credential


class ProjectGateHeaders(unittest.TestCase):
    @patch("agf.issues.project_gate.time.monotonic")
    def test_idle_socket_replaced_before_first_read_of_next_job(self, clock):
        clock.return_value = 100
        pool = Pool()
        self.addCleanup(pool.conn.close)
        old, fresh = Mock(), Mock()
        for sock in (old, fresh):
            sock.makefile.side_effect = lambda *a, **kw: io.BytesIO(
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        pool.conn.sock = old
        pool.conn.connect = Mock(side_effect=lambda: setattr(pool.conn, "sock", fresh))
        token = Credential("fixture-project", "project-pat")
        for tick in (100, 115, 130):
            clock.return_value = tick
            pool.begin()
            self.assertEqual(pool("/users/owner", token), ({}, None))
        pool.conn.connect.assert_not_called()
        old.sendall.side_effect = BrokenPipeError("peer closed idle connection")
        clock.return_value = 161
        pool.begin()
        self.assertEqual(pool("/users/owner", token), ({}, None))
        old.close.assert_called_once()
        self.assertEqual(old.sendall.call_count, 3)
        pool.conn.connect.assert_called_once()
        self.assertEqual(pool.calls, 1)

    def test_failed_mutation_is_never_replayed(self):
        from mvp_github import STATUS_MUTATION

        pool = Pool()
        self.addCleanup(pool.conn.close)
        sock = Mock()
        sock.makefile.return_value = io.BytesIO(b"")
        pool.conn.sock = sock
        pool.conn.connect = Mock(side_effect=AssertionError("unexpected retry"))
        with self.assertRaises(ConnectionError):
            pool("/graphql", Credential("fixture-project", "project-pat"),
                 body={"query": STATUS_MUTATION})
        self.assertEqual((pool.calls, pool.writes), (1, 1))
        pool.conn.connect.assert_not_called()

    def test_rest_and_graphql_identify_client_on_reused_connection(self):
        pool = Pool()
        self.addCleanup(pool.conn.close)
        wire = bytearray()
        sock = Mock()
        sock.sendall.side_effect = wire.extend
        pool.conn.sock = sock
        pool.conn.connect = Mock(side_effect=AssertionError("unexpected network connection"))

        def response(*args, **kwargs):
            headers = bytes(wire).split(b"\r\n\r\n", 1)[0].split(b"\r\n")
            wire.clear()
            if b"User-Agent: agent-github-flow" not in headers:
                return io.BytesIO(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
            return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

        sock.makefile.side_effect = response
        app = Credential("fixture-app", "app-installation")
        project = Credential("fixture-project", "project-pat")
        self.assertEqual(pool("/repos/owner/repo", app), ({}, None))
        self.assertEqual(pool("/graphql", project, body={"query": "{ viewer { id } }"}), ({}, None))
        self.assertEqual(sock.makefile.call_count, 2)
