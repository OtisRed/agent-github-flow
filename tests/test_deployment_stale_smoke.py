import contextlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agf.deployment.stale_smoke import supersede_stale_smoke
from agf.deployment.state import DeploymentState
from agf.deployment.worker import run_deployment_once


def smoke(commit, repository_id=23):
    return {'id': 'smoke-' + commit, 'target': 'smoke', 'repository_id': repository_id,
            'commit': commit, 'changes': []}


class StaleSmokeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)
        self.store = DeploymentState(path / 'ledger.sqlite')
        self.store.initialize()
        self.baseline, self.attempt, self.next = (smoke(letter * 40) for letter in 'abc')
        self.store.reserve(self.baseline)
        self.store.transition(self.baseline, 'reserved', 'running')
        self.store.transition(self.baseline, 'running', 'succeeded')
        self.store.reserve(self.attempt)
        self.store.transition(self.attempt, 'reserved', 'running')
        self.store.transition(self.attempt, 'running', 'unknown')
        self.backup = DeploymentState(path / 'backup.sqlite')
        self.backup.path.touch(mode=0o600, exist_ok=False)
        with contextlib.closing(sqlite3.connect(self.store.path)) as source, \
                contextlib.closing(sqlite3.connect(self.backup.path)) as target:
            source.backup(target)
        self.sequence = self.store.operator_retry_context(self.attempt)
        self.proof = {'request': self.attempt, 'baseline': self.baseline, 'sequence': self.sequence,
                      'evidence': '5' * 64, 'status': 'pre-activation-failure'}
        self.review = 'https://github.com/example/agf/issues/1070#issuecomment-42'

    @contextlib.contextmanager
    def observe(self, request, baseline):
        self.assertEqual((request, baseline), (self.attempt, self.baseline))
        yield self.proof

    def reconcile(self, *, request=None, verify=lambda _head: True):
        return supersede_stale_smoke(self.store, self.backup, request or self.attempt,
                                     self.sequence, self.next['commit'], self.review, verify, self.observe)

    def test_records_history_and_only_freshly_verified_dispatch_can_run(self):
        self.assertEqual(self.reconcile(), 'superseded')
        self.assertEqual(self.store.get_attempt(self.attempt),
                         {'request': self.attempt, 'status': 'superseded',
                          'result': 'confirmed-pre-activation-failure'})
        self.assertEqual(self.backup.get_attempt(self.attempt)['status'], 'unknown')
        with contextlib.closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('SELECT sequence, next_head, review FROM deployment_stale_smoke').fetchall(),
                             [(self.sequence, self.next['commit'], self.review)])
        self.assertEqual(self.store.last_success(23, 'smoke'), self.baseline)
        checks = iter((True, False))
        self.assertEqual(run_deployment_once(self.store, self.next, lambda _request: next(checks),
                                             lambda _: self.fail('Launched without fresh CI')),
                         'not-verified')
        seen = []

        def execute(request):
            seen.append(request)
            return {'id': request['id'], 'commit': request['commit'], 'target': 'smoke',
                    'status': 'succeeded', 'observed_commit': request['commit']}

        self.assertEqual(run_deployment_once(self.store, self.next, lambda _request: True, execute), 'succeeded')
        self.assertEqual(seen, [self.next])

    def test_rejects_mismatched_target_repository_head_and_evidence(self):
        for request in ({**self.attempt, 'target': 'main'}, smoke(self.attempt['commit'], 24), smoke('d' * 40)):
            with self.subTest(request=request), self.assertRaises(ValueError):
                self.reconcile(request=request)
        with self.assertRaises(ValueError):
            self.reconcile(verify=lambda _head: False)
        for mutation in ({'request': self.next}, {'baseline': self.next}, {'sequence': self.sequence + 1},
                         {'evidence': ''}, {'status': 'rollback-observed'}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                previous = self.proof
                try:
                    self.proof = {**previous, **mutation}
                    self.reconcile()
                finally:
                    self.proof = previous
        self.assertEqual(self.store.get_attempt(self.attempt)['status'], 'unknown')

    def test_old_proof_is_rejected_if_attempt_was_requeued(self):
        self.store.requeue_unstarted(self.attempt)
        self.store.transition(self.attempt, 'reserved', 'running')
        self.store.transition(self.attempt, 'running', 'unknown')
        with self.assertRaisesRegex(ValueError, 'no longer eligible'):
            self.reconcile()
        self.assertEqual(self.store.get_attempt(self.attempt)['status'], 'unknown')
