import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.issues.project_gate import Pool
from mvp_rate_limits import Credential


class ProjectGateHeaders(unittest.TestCase):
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
