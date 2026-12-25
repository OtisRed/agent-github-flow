"""End-to-end synthetic source -> scope -> executor -> promotion gate."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agf.deployment.source import approved_scope, verify_head_and_ci
from agf.deployment.state import DeploymentState
from agf.deployment.worker import run_deployment_once
from agf.deployment.dispatch import bootstrap_current_main, dispatch_current


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = DeploymentState(Path(temp.name) / 'state.sqlite'); self.store.initialize()
        self.commit = 'f'*40
        self.head = self.commit
        self.run = {'id': 1, 'name': 'verify', 'app': {'id': 7}, 'head_sha': self.commit,
                    'status': 'completed', 'conclusion': 'success'}
        self.entries = [{'issue': 1, 'sha': 'a'*40}, {'issue': 2, 'sha': 'b'*40}, {'issue': 3, 'sha': 'c'*40}]
        self.plan = {'kind': 'ready', 'count': 2, 'sha': 'b'*40}

    def transport(self, path, token):
        if '/branches/' in path:
            return {'commit': {'sha': self.head}}, None
        return {'total_count': 1, 'check_runs': [self.run]}, None

    def test_approved_scope_reaches_executor_and_current_version_unblocks(self):
        scope = approved_scope(self.entries, self.plan)
        request = {'id': 'main-promoted', 'repository_id': 20, 'target': 'main',
                   'commit': self.commit, 'changes': scope['changes']}
        calls = []
        def execute(req):
            calls.append(req['changes'])
            return {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                    'observed_commit': req['commit'], 'status': 'succeeded'}
        verify = lambda req: verify_head_and_ci(self.transport, 'fixture', 'example', 'repo',
                                                 req['target'], req['commit'], (('verify', 7),))
        self.assertEqual(run_deployment_once(self.store, request, verify, execute), 'succeeded')
        self.assertEqual(calls, [['issue-1', 'issue-2']])
        with self.store.promotion_guard(20) as ready:
            self.assertTrue(ready(self.commit)); self.assertFalse(ready('e'*40))
        self.assertEqual(run_deployment_once(self.store, request, verify, execute), 'succeeded')
        self.assertEqual(len(calls), 1)

    def test_stale_or_failed_ci_never_dispatches(self):
        request = {'id': 'smoke', 'repository_id': 20, 'target': 'smoke', 'commit': self.commit, 'changes': []}
        verify = lambda req: verify_head_and_ci(self.transport, 'fixture', 'example', 'repo',
                                                 req['target'], req['commit'], (('verify', 7),))
        self.run['conclusion'] = 'failure'
        self.assertEqual(run_deployment_once(self.store, request, verify, lambda _: self.fail('unexpected')), 'not-verified')
        self.assertIsNone(self.store.get(20))

    def test_persisted_promotion_receipt_drives_actual_dispatch(self):
        base, candidate = 'd'*40, 'b'*40
        baseline = {'id': 'baseline', 'repository_id': 20, 'target': 'main', 'commit': base, 'changes': []}
        self.store.reserve(baseline); self.store.transition(baseline, 'reserved', 'running'); self.store.transition(baseline, 'running', 'succeeded')
        scope = approved_scope(self.entries, self.plan)
        inventory = {'main': base, 'plan': self.plan, 'accepted_scope': scope}
        with self.store.promotion_guard(20) as ready:
            self.assertTrue(ready(base)); ready.capture(inventory, 17)
        merge_oid = 'e'*40
        def github(path, token, *, body=None):
            if path == '/graphql':
                self.assertEqual(body['variables'], {'owner': 'example', 'repo': 'repo', 'number': 17})
                return {'data': {'repository': {'pullRequest': {
                    'number': 17, 'merged': True, 'mergeCommit': {'oid': merge_oid},
                }}}}, None
            if path == '/repos/example/repo': return {'id': 20}, None
            if path.endswith('/branches/main'): return {'commit': {'sha': self.commit}}, None
            if path.endswith('/commits/' + self.commit):
                return {'sha': self.commit, 'parents': [{'sha': base}, {'sha': candidate}]}, None
            if path.endswith('/pulls/17'):
                return {'number': 17, 'merged': True, 'merge_commit_sha': None,
                        'base': {'ref': 'main', 'repo': {'id': 20}},
                        'head': {'ref': 'agf-promotion/' + candidate, 'sha': candidate, 'repo': {'id': 20}}}, None
            if '/check-runs?' in path: return {'total_count': 1, 'check_runs': [self.run]}, None
            raise AssertionError(path)
        received = []
        def execute(req):
            received.append(req)
            return {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                    'observed_commit': req['commit'], 'status': 'succeeded'}
        execute.status = lambda req: {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                                      'observed_commit': req['commit'], 'status': 'succeeded'}
        with self.assertRaisesRegex(ValueError, 'Promotion pull request does not match merge'):
            dispatch_current(github, 'fixture', 'example', 'repo', 20, 'main',
                             (('verify', 7),), self.store, execute)
        self.assertEqual(received, [])
        merge_oid = self.commit
        self.assertEqual(dispatch_current(github, 'fixture', 'example', 'repo', 20, 'main',
                                          (('verify', 7),), self.store, execute), 'succeeded')
        self.assertEqual(received[0]['changes'], ['issue-1', 'issue-2'])
        self.assertNotIn('issue-3', received[0]['changes'])
        self.assertEqual(dispatch_current(github, 'fixture', 'example', 'repo', 20, 'main',
                                          (('verify', 7),), self.store, execute), 'succeeded')
        self.assertEqual(len(received), 1)

    def test_promotion_without_receipt_never_reaches_executor(self):
        request_count = []
        def github(path, token):
            if path == '/repos/example/repo': return {'id': 20}, None
            if path.endswith('/branches/main'): return {'commit': {'sha': self.commit}}, None
            if path.endswith('/commits/' + self.commit):
                return {'sha': self.commit, 'parents': [{'sha': 'd'*40}, {'sha': 'b'*40}]}, None
            raise AssertionError(path)
        with self.assertRaises(FileNotFoundError):
            dispatch_current(github, 'fixture', 'example', 'repo', 20, 'main', (('verify', 7),), self.store,
                             lambda req: request_count.append(req))
        self.assertEqual(request_count, [])

    def test_runtime_drift_blocks_even_after_a_later_smoke_succeeded(self):
        main = {'id': 'main-baseline', 'repository_id': 20, 'target': 'main', 'commit': self.commit, 'changes': []}
        smoke = {'id': 'smoke-later', 'repository_id': 20, 'target': 'smoke', 'commit': 'c'*40, 'changes': []}
        for req in (main, smoke):
            self.store.reserve(req); self.store.transition(req, 'reserved', 'running'); self.store.transition(req, 'running', 'succeeded')
        def execute(req): self.fail('must not deploy')
        execute.status = lambda req: {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                                      'observed_commit': 'd'*40, 'status': 'succeeded'}
        self.assertEqual(dispatch_current(self.transport, 'fixture', 'example', 'repo', 20, 'main',
                                          (('verify', 7),), self.store, execute), 'unknown')
        with self.store.promotion_guard(20) as ready:
            self.assertFalse(ready(self.commit))
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            self.store.reserve({**smoke, 'id': 'another'})

    def test_bootstrap_requires_matching_live_version_and_ci(self):
        def execute(_): self.fail('bootstrap must not deploy')
        execute.status = lambda req: {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                                      'observed_commit': 'b'*40, 'status': 'succeeded'}
        with self.assertRaises(ValueError):
            bootstrap_current_main(self.transport, 'fixture', 'example', 'repo', 20, (('verify', 7),), self.store, execute)
        self.assertIsNone(self.store.get(20))
        execute.status = lambda req: {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                                      'observed_commit': req['commit'], 'status': 'succeeded'}
        self.assertEqual(bootstrap_current_main(self.transport, 'fixture', 'example', 'repo', 20, (('verify', 7),), self.store, execute), 'succeeded')
        self.assertEqual(self.store.get(20)['request']['commit'], self.commit)

    def test_interrupted_bootstrap_can_resume_without_deploying(self):
        request = {'id': 'bootstrap-main-' + self.commit, 'repository_id': 20,
                   'target': 'main', 'commit': self.commit, 'changes': []}
        self.store.reserve(request)
        def execute(_): self.fail('bootstrap must not deploy')
        execute.status = lambda req: {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                                      'observed_commit': req['commit'], 'status': 'succeeded'}
        self.assertEqual(bootstrap_current_main(self.transport, 'fixture', 'example', 'repo', 20,
                                                (('verify', 7),), self.store, execute), 'succeeded')
        self.assertEqual(self.store.get_attempt(request)['status'], 'succeeded')

    def test_bootstrap_after_superseded_reservation_still_checks_live_state(self):
        old = {'id': 'bootstrap-main-' + 'a'*40, 'repository_id': 20,
               'target': 'main', 'commit': 'a'*40, 'changes': []}
        self.store.reserve(old); self.store.transition(old, 'reserved', 'superseded')
        def execute(_): self.fail('bootstrap must not deploy')
        execute.status = lambda req: {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                                      'observed_commit': req['commit'], 'status': 'succeeded'}
        self.assertEqual(bootstrap_current_main(self.transport, 'fixture', 'example', 'repo', 20,
                                                (('verify', 7),), self.store, execute), 'succeeded')
        self.assertEqual(self.store.get(20)['request']['commit'], self.commit)

    def _paged_check_runs(self, second_total):
        filler = [{'id': 1000 + i, 'name': f'synthetic-{i}', 'app': {'id': 99}, 'head_sha': self.commit,
                   'status': 'completed', 'conclusion': 'success'} for i in range(100)]
        pages = {1: {'total_count': 101, 'check_runs': filler},
                 2: {'total_count': second_total, 'check_runs': [self.run]}}
        requested = []
        def transport(path, token):
            if '/branches/' in path:
                return {'commit': {'sha': self.head}}, None
            if '/check-runs?' in path:
                page = int(path.rsplit('page=', 1)[1])
                requested.append(page)
                return pages[page], None
            raise AssertionError(path)
        verify = lambda req: verify_head_and_ci(transport, 'fixture', 'example', 'repo',
                                                 req['target'], req['commit'], (('verify', 7),))
        request = {'id': 'paged-smoke', 'repository_id': 20, 'target': 'smoke',
                   'commit': self.commit, 'changes': []}
        return request, verify, requested

    def test_changing_total_across_check_run_pages_blocks_before_reservation(self):
        request, verify, requested = self._paged_check_runs(102)
        reserves, executed = [], []
        real_reserve = self.store.reserve
        def spy(req):
            reserves.append(req); return real_reserve(req)
        self.store.reserve = spy
        with self.assertRaisesRegex(ValueError, '^Changing check-run listing$'):
            run_deployment_once(self.store, request, verify, executed.append)
        self.assertEqual(requested, [1, 2])
        self.assertEqual(reserves, [])
        self.assertEqual(executed, [])
        self.assertIsNone(self.store.get(20))
        self.assertIsNone(self.store.get_attempt(request))

    def test_consistent_total_across_check_run_pages_deploys(self):
        request, verify, requested = self._paged_check_runs(101)
        executed = []
        def execute(req):
            executed.append(req)
            return {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                    'observed_commit': req['commit'], 'status': 'succeeded'}
        self.assertEqual(run_deployment_once(self.store, request, verify, execute), 'succeeded')
        self.assertEqual(requested, [1, 2, 1, 2])
        self.assertEqual(executed, [request])
        self.assertEqual(self.store.get_attempt(request)['status'], 'succeeded')


class StableDispatchReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = DeploymentState(Path(temp.name) / 'state.sqlite'); self.store.initialize()
        self.commit = 'f'*40
        self.heads = []
        self.reads = []
        self.run = {'id': 1, 'name': 'verify', 'app': {'id': 7}, 'head_sha': self.commit,
                    'status': 'completed', 'conclusion': 'success'}
        self.baseline = {'id': 'smoke-' + self.commit, 'repository_id': 20, 'target': 'smoke',
                         'commit': self.commit, 'changes': []}
        self.store.reserve(self.baseline)
        self.store.transition(self.baseline, 'reserved', 'running')
        self.store.transition(self.baseline, 'running', 'succeeded')
        self.statuses = []

    def transport(self, path, token):
        self.reads.append(path)
        if path.endswith('/branches/smoke'):
            return {'commit': {'sha': self.heads.pop(0)}}, None
        if '/check-runs?' in path:
            return {'total_count': 1, 'check_runs': [self.run]}, None
        raise AssertionError(path)

    def execute(self):
        def execute(_): self.fail('must not deploy')
        def status(req):
            self.statuses.append(req)
            return {'id': req['id'], 'target': req['target'], 'commit': req['commit'],
                    'observed_commit': req['commit'], 'status': 'succeeded'}
        execute.status = status
        return execute

    def dispatch(self):
        return dispatch_current(self.transport, 'fixture', 'example', 'repo', 20, 'smoke',
                                (('verify', 7),), self.store, self.execute())

    def test_stable_uses_three_reads_and_one_runtime_status(self):
        self.heads = [self.commit, self.commit]
        self.assertEqual(self.dispatch(), 'succeeded')
        self.assertEqual(len(self.reads), 3)
        self.assertTrue(self.reads[0].endswith('/branches/smoke'))
        self.assertIn('/check-runs?', self.reads[1])
        self.assertTrue(self.reads[2].endswith('/branches/smoke'))
        self.assertEqual(len(self.statuses), 1)
        self.assertEqual(self.store.get(20)['status'], 'succeeded')

    def test_stale_sha_after_successful_ci_read_is_not_verified(self):
        self.heads = [self.commit, 'e'*40]
        self.assertEqual(self.dispatch(), 'not-verified')
        self.assertIn('/check-runs?', self.reads[1])
        self.assertEqual(self.statuses, [])
        self.assertEqual(self.store.get(20)['status'], 'succeeded')

    def test_failed_ci_never_confirms_or_deploys(self):
        self.heads = [self.commit]
        self.run['conclusion'] = 'failure'
        self.assertEqual(self.dispatch(), 'not-verified')
        self.assertEqual(len(self.reads), 2)
        self.assertEqual(self.statuses, [])
        self.assertEqual(self.store.get(20)['status'], 'succeeded')
