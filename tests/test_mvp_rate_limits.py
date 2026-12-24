import io
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mvp_errors import GitHubRequestError
from agf.github.transport import request
from mvp_rate_limits import Credential, RateLimits


class RateLimitsTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.gate = RateLimits(clock=lambda: self.now, monotonic=lambda: self.now)
        self.project = Credential('secret-project', 'project-pat')
        self.app = Credential('secret-app', 'app-installation')
        self.log = io.StringIO()
        capture = redirect_stderr(self.log)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        gate_patch = patch('agf.github.transport.rate_limits', self.gate)
        gate_patch.start()
        self.addCleanup(gate_patch.stop)

    def test_delays_ignore_project_and_protect_one_app_probe(self):
        self.gate.response(self.project, 'core', 429, {})
        self.assertEqual(self.gate.app_delay(), 0)
        self.gate.response(self.app, 'core', 403, {'X-RateLimit-Remaining': '0',
                                                   'X-RateLimit-Reset': '1030'})
        self.assertEqual(self.gate.app_delay(), 31)
        self.now += 31
        with self.gate.attempt(self.app, 'core'):
            self.assertGreater(self.gate.app_delay(), 0)
            self.gate.response(self.app, 'core', 429, {'Retry-After': '20'})
        self.assertEqual(self.gate.app_delay(), 21)
        self.now += 21
        with self.gate.attempt(self.app, 'core'):
            self.assertGreater(self.gate.app_delay(), 0)
        self.assertEqual(self.gate.app_delay(), 0)

    @patch('agf.github.transport.build_opener')
    def test_429_suppresses_requests_and_backs_off_on_repeated_failures(self, build):
        opener = build.return_value
        opener.open.side_effect = HTTPError('secret-url', 429, 'secret-body', {}, None)
        with self.assertRaises(GitHubRequestError) as first:
            request('/repos/owner/repo', self.app)
        self.assertEqual(first.exception.retry_seconds, 60)

        for _ in range(20):
            with self.assertRaises(GitHubRequestError) as blocked:
                request('/graphql', Credential('rotated-app-secret', 'app-installation'))
            self.assertEqual(blocked.exception.category, 'rate-deferred')
        self.assertEqual(opener.open.call_count, 1)

        self.gate.check(self.project, 'core')
        self.now += 60
        with self.assertRaises(GitHubRequestError) as second:
            request('/repos/owner/repo', self.app)
        self.assertEqual(second.exception.retry_seconds, 120)
        self.assertEqual(opener.open.call_count, 2)

        self.now += 120
        opener.open.side_effect = None
        response = opener.open.return_value.__enter__.return_value
        response.read.return_value = b'{}'
        response.headers = {}
        self.assertEqual(request('/repos/owner/repo', self.app), ({}, None))
        self.assertEqual(opener.open.call_count, 3)
        self.assertNotIn('secret', self.log.getvalue())

    def test_primary_guard_is_local_to_credential_and_resource(self):
        delay = self.gate.response(self.project, 'core', 403, {
            'X-RateLimit-Limit': '5000', 'X-RateLimit-Remaining': '0',
            'X-RateLimit-Reset': '1180', 'Retry-After': '30',
        })
        self.assertEqual(delay, 181)
        with self.assertRaises(GitHubRequestError):
            self.gate.check(self.project, 'core')
        self.gate.check(self.project, 'graphql')
        self.gate.check(self.app, 'core')
        self.now += delay
        with self.gate.attempt(self.project, 'core'):
            with self.assertRaises(GitHubRequestError):
                self.gate.check(self.project, 'core')
        self.gate.check(self.project, 'core')

    def test_plain_403_does_not_block_and_untrusted_values_are_not_logged(self):
        delay = self.gate.response(self.project, 'core', 403, {
            'X-RateLimit-Resource': 'secret', 'Retry-After': 'secret',
            'X-RateLimit-Remaining': '42',
        })
        self.assertIsNone(delay)
        self.gate.check(self.project, 'core')
        self.assertIn('remaining=42', self.log.getvalue())
        self.assertNotIn('secret', self.log.getvalue())

    @patch('agf.github.transport.build_opener')
    def test_graphql_rate_error_in_http_200_defers_credential(self, build):
        response = build.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.headers = {}
        response.read.return_value = b'{"errors":[{"type":"RATE_LIMITED"}]}'
        with self.assertRaises(GitHubRequestError) as failure:
            request('/graphql', self.project)
        self.assertEqual(failure.exception.category, 'graphql-rate-limit')
        with self.assertRaises(GitHubRequestError):
            self.gate.check(self.project, 'core')


if __name__ == '__main__':
    unittest.main()
