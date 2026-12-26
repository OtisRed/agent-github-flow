import io
import sys
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agf.deployment.archive import fetch_archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.req = {'id': 'smoke-test', 'repository_id': 42, 'target': 'smoke', 'commit': 'a' * 40, 'changes': []}
        self.config = {'projects': [{'repository_id': 42, 'owner': 'owner', 'repository': 'repo',
                                    'deployment_enabled': True, 'deployment_checks': [{'context': 'verify', 'app_id': 1}]}]}
        self.calls = []

    def run_git(self, args, **kwargs):
        self.calls.append((args, kwargs['env']))
        if 'rev-parse' in args:
            return SimpleNamespace(stdout=('a' * 40 + '\n').encode())
        if 'archive' in args:
            kwargs['stdout'].write(b'synthetic tar')
        return SimpleNamespace(stdout=b'')

    def test_emits_only_verified_sha_and_archive(self):
        output = io.BytesIO()
        with patch('agf.deployment.archive.attest', return_value=True):
            fetch_archive(self.config, self.req, 'smoke', 'synthetic-token', object(), output, run=self.run_git)
        self.assertEqual(output.getvalue(), ('a' * 40 + '\n').encode() + b'synthetic tar')
        self.assertNotIn(b'synthetic-token', output.getvalue())
        self.assertTrue(any('fetch' in args for args, _ in self.calls))
        self.assertTrue(all('synthetic-token' not in ' '.join(args) for args, _ in self.calls))

    def test_changed_ref_or_stale_ci_produces_no_archive(self):
        output = io.BytesIO()
        def stale(args, **kwargs):
            if 'rev-parse' in args:
                return SimpleNamespace(stdout=('b' * 40 + '\n').encode())
            return self.run_git(args, **kwargs)
        with patch('agf.deployment.archive.attest', return_value=True):
            with self.assertRaisesRegex(ValueError, 'differs'):
                fetch_archive(self.config, self.req, 'smoke', 'token', object(), output, run=stale)
        self.assertEqual(output.getvalue(), b'')
        with patch('agf.deployment.archive.attest', return_value=False):
            with self.assertRaisesRegex(ValueError, 'Unconfirmed'):
                fetch_archive(self.config, self.req, 'smoke', 'token', object(), output, run=self.run_git)
        self.assertEqual(output.getvalue(), b'')

    def test_archive_size_limit_is_inclusive_and_oversize_leaves_no_output(self):
        size = len(b'synthetic tar')
        for limit, accepted in ((size, True), (size - 1, False)):
            with self.subTest(limit=limit):
                self.calls.clear()
                output = io.BytesIO()
                with patch('agf.deployment.archive.MAX_ARCHIVE', limit), \
                        patch('agf.deployment.archive.attest', return_value=True) as attest:
                    if accepted:
                        fetch_archive(self.config, self.req, 'smoke', 'token', object(), output, run=self.run_git)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Oversized archive'):
                            fetch_archive(self.config, self.req, 'smoke', 'token', object(), output, run=self.run_git)
                self.assertEqual(output.getvalue(), ('a' * 40 + '\n').encode() + b'synthetic tar' if accepted else b'')
                self.assertEqual(attest.call_count, 2 if accepted else 1)
                temp = Path(self.calls[0][1]['HOME'])
                self.assertTrue(temp.name.startswith('agf-deployment-source-'))
                self.assertFalse(temp.exists())

    def fetch_smoke_with_ci(self, output, *, changed_head=False, changed_ci=False):
        sha = self.req['commit']
        requests = Counter()
        fetched = False

        def transport(path, token):
            if path == '/repos/owner/repo/branches/smoke':
                requests['branch'] += 1
                return {'commit': {'sha': 'b' * 40 if fetched and changed_head else sha}}, {}
            if path.startswith(f'/repos/owner/repo/commits/{sha}/check-runs?'):
                requests['checks'] += 1
                run = {'id': 8, 'name': 'verify', 'app': {'id': 1}, 'head_sha': sha,
                       'status': 'completed', 'conclusion': 'success'}
                if fetched and changed_ci:
                    return {'total_count': 2, 'check_runs': [run, {**run, 'id': 9, 'conclusion': 'failure'}]}, {}
                return {'total_count': 1, 'check_runs': [run]}, {}
            self.fail(f'Unexpected HTTP request: {path}')

        def run(*args, **kwargs):
            nonlocal fetched
            result = self.run_git(*args, **kwargs)
            if 'fetch' in args[0]:
                fetched = True
            return result

        store = SimpleNamespace(get_attempt=lambda _: {'status': 'running', 'request': self.req})
        fetch_archive(self.config, self.req, 'smoke', 'synthetic-token', store, output,
                      transport=transport, run=run)
        return requests

    def test_same_branch_reads_ci_once_before_and_once_after_fetch(self):
        output = io.BytesIO()
        self.assertEqual(self.fetch_smoke_with_ci(output), {'branch': 4, 'checks': 2})
        self.assertEqual(output.getvalue(), (self.req['commit'] + '\n').encode() + b'synthetic tar')

    def test_same_branch_refuses_new_head_or_new_failed_check_after_fetch(self):
        for changed in ({'changed_head': True}, {'changed_ci': True}):
            with self.subTest(changed=changed):
                output = io.BytesIO()
                with self.assertRaisesRegex(ValueError, 'Source changed during fetch'):
                    self.fetch_smoke_with_ci(output, **changed)
                self.assertEqual(output.getvalue(), b'')
                self.assertTrue(any('fetch' in args for args, _ in self.calls))

    def test_main_deployment_verifies_smoke_checks_when_fetching_smoke(self):
        self.req.update(target='main', commit='b' * 40)
        self.config['projects'][0]['deployment_checks'] = {
            'main': [{'context': 'verify', 'app_id': 1}],
            'smoke': [{'context': 'build-chef-test', 'app_id': 2}],
        }
        for source_valid in (True, False):
            with self.subTest(source_valid=source_valid):
                output = io.BytesIO()
                with patch('agf.deployment.archive.attest', return_value=True) as attest, \
                        patch('agf.deployment.archive.branch_head', return_value='a' * 40), \
                        patch('agf.deployment.archive.verify_head_and_ci', side_effect=[True, source_valid]) as verify:
                    if source_valid:
                        fetch_archive(self.config, self.req, 'smoke', 'token', object(), output, run=self.run_git)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Source changed during fetch'):
                            fetch_archive(self.config, self.req, 'smoke', 'token', object(), output, run=self.run_git)
                self.assertEqual(attest.call_count, 2)
                self.assertEqual([call.args[4:] for call in verify.call_args_list],
                                 [('smoke', 'a' * 40, (('build-chef-test', 2),))] * 2)
                self.assertEqual(bool(output.getvalue()), source_valid)


if __name__ == '__main__':
    unittest.main()
