"""Count attempts without contacting GitHub."""
import io
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.github.transport import request
from mvp_errors import GitHubRequestError
from mvp_rate_limits import Credential
from request_counts import measure, report, request_scope


def drain():
    with redirect_stderr(io.StringIO()) as output:
        report()
    return output.getvalue()


class Counters(unittest.TestCase):
    def setUp(self):
        drain()
        self.token = Credential("private-value", "app-installation")

    def test_denial_vs_sent_and_reset(self):
        with request_scope("event", 7), patch("agf.github.transport._send") as send:
            request("/secret", self.token)
            send.side_effect = GitHubRequestError("http-403")
            with self.assertRaises(GitHubRequestError):
                request("/secret", self.token)
            with patch("agf.github.transport.rate_limits.attempt", side_effect=GitHubRequestError("rate-deferred")):
                with self.assertRaises(GitHubRequestError):
                    request("/secret", self.token)
            self.assertEqual(send.call_count, 2)
        log = drain()
        self.assertIn("result=rate-deferred attempts=0 deferred=1", log)
        self.assertIn("result=http-403 attempts=1", log)
        self.assertIn("result=ok attempts=1", log)
        self.assertNotIn("private-value", log)
        self.assertNotIn("/secret", log)
        self.assertEqual(drain(), "")

    def test_threads_and_nested_scopes(self):
        def collect(repo):
            with request_scope("scan", repo):
                with request_scope("invalid-secret", "sensitive"), measure("raw", "core"):
                    pass
                for _ in range(100):
                    with measure(self.token, "graphql"):
                        pass
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(collect, range(1, 5)))
        log = drain()
        self.assertEqual(log.count("attempts=100 "), 4)
        self.assertIn("work=other repo=0 credential=unclassified resource=core result=ok attempts=4", log)
        self.assertNotIn("secret", log)
