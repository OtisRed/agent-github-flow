"""Isolate operator decisions from the live deployment ledger and executor."""
import io
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agf.deployment.client import ProjectExecutor
from agf.deployment.operator_retry import authorize, main, run_authorized
from agf.deployment.schedule import run_deployments
from agf.deployment.state import DeploymentState
from agf.deployment.worker import reconcile_deployment


class OperatorRetryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = DeploymentState(root / 'ledger.sqlite')
        self.backup = DeploymentState(root / 'backup.sqlite')
        self.store.initialize()
        self.previous = self.request('a')
        self.current = self.request('b')
        for request, outcome in ((self.previous, 'succeeded'), (self.current, 'unknown')):
            self.store.reserve(request)
            self.store.transition(request, 'reserved', 'running')
            self.store.transition(request, 'running', outcome)
        self.backup.path.touch(mode=0o600)
        with closing(sqlite3.connect(self.store.path)) as source, closing(sqlite3.connect(self.backup.path)) as copy:
            source.backup(copy)
        self.approval = 'https://github.com/example/project/issues/42#issuecomment-43'
        self.proof = dict(request=self.current, status='code-only-repeatable',
                          baseline=self.previous['commit'], evidence='f'*64)
        self.guard = Mock()
        self.guard.operator_retry_proof.return_value = self.proof
        self.result = dict(id=self.current['id'], target='main', commit=self.current['commit'],
                           observed_commit=self.current['commit'], status='succeeded')
        self.guard.operator_retry_deploy.return_value = self.result

    def request(self, char):
        return dict(id='main-'+char*40, repository_id=7, target='main', commit=char*40, changes=['issue-4'])

    def approve(self, verify=lambda _: True, backup=None):
        authorize(self.store, backup or self.backup, 7, self.current['id'], self.approval, verify, self.guard)

    def cli(self, *, backup=None, confirmed=True, approval=None):
        root = self.store.path.parent
        config = root / 'config.json'
        project = {
            'repository_id': 7, 'owner': 'example', 'repository': 'project',
            'promotion_enabled': True, 'deployment_enabled': True, 'deployment_guarded': True,
            'deployment_executor': str(root / 'normal'), 'deployment_operator_retry_guard': str(root / 'operator'),
            'deployment_checks': [{'context': 'verify', 'app_id': 8}],
            'trusted_author_ids': [9], 'enrolled_at': '2026-01-01T00:00:00Z',
        }
        config.write_text(json.dumps({
            'app_id': 1, 'installation_id': 2, 'port': 4300,
            'state_path': str(root / 'controller.sqlite'), 'deployment_state_path': str(self.store.path),
            'webhook_secret_path': str(root / 'webhook'), 'project_token_path': str(root / 'project-token'),
            'app_key_path': str(root / 'app-key'), 'projects': [project],
        }), encoding='utf-8')
        args = ['deployment_operator_retry.py', str(config), '7', self.current['id'],
                '--approval', approval if approval is not None else self.approval,
                '--backup', str(backup or self.backup.path)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(sys, 'argv', args),
              patch('agf.deployment.schedule.trusted_executor', return_value=self.guard) as executor,
              patch('agf.deployment.operator_retry.read_private_file', return_value=b'fixture'),
              patch('agf.deployment.operator_retry.AppToken', return_value=lambda: 'fixture-token'),
              patch('agf.deployment.operator_retry.attest', return_value=confirmed) as attest,
              redirect_stdout(stdout), redirect_stderr(stderr)):
            try:
                main()
            except SystemExit as error:
                return error.code, stdout.getvalue(), stderr.getvalue()
        executor.assert_called_once_with(project['deployment_operator_retry_guard'])
        self.assertEqual(attest.call_args.args[1:3], (self.current, 'fixture-token'))
        self.assertEqual(attest.call_args.kwargs, {'recovery': True})
        return 0, stdout.getvalue(), stderr.getvalue()

    def test_cli_records_only_the_pending_decision_for_the_exact_request(self):
        code, stdout, stderr = self.cli()
        self.assertEqual((code, stderr), (0, ''))
        self.assertEqual(json.loads(stdout), {'id': self.current['id'], 'status': 'authorized'})
        self.guard.operator_retry_proof.assert_called_once_with(self.current)
        self.assertEqual(self.store.pending_operator_retry(self.current),
                         (self.store.operator_retry_context(self.current), self.proof))
        self.assertEqual(self.store.get(7)['status'], 'unknown')
        self.guard.operator_retry_deploy.assert_not_called()

    def assert_cli_refused_without_decision(self, **kwargs):
        code, stdout, stderr = self.cli(**kwargs)
        self.assertEqual((code, stdout), (1, ''))
        self.assertIn('Operator retry was not authorized', stderr)
        self.assertIsNone(self.store.pending_operator_retry(self.current))
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployment_operator_retry'"
            ).fetchone())
        self.assertEqual(self.store.get(7)['status'], 'unknown')
        self.guard.operator_retry_deploy.assert_not_called()

    def test_cli_rejects_missing_or_live_backup_and_unrecorded_approval(self):
        for backup in (self.backup.path.with_suffix('.missing'), self.store.path):
            with self.subTest(backup=backup):
                self.assert_cli_refused_without_decision(backup=backup)
        self.assert_cli_refused_without_decision(approval='unrecorded')
        self.guard.operator_retry_proof.assert_not_called()

    def test_cli_rejects_stale_attestation_and_mismatched_project_proof(self):
        self.assert_cli_refused_without_decision(confirmed=False)
        self.guard.operator_retry_proof.return_value = {**self.proof, 'request': self.previous}
        self.assert_cli_refused_without_decision()

    def test_decision_is_distinct_from_historical_proof(self):
        self.approve()
        self.assertEqual(self.store.get(7)['status'], 'unknown')
        decision = self.store.pending_operator_retry(self.current)
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, self.guard), 'succeeded')
        self.guard.operator_retry_deploy.assert_called_once_with(self.current, self.proof)
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('SELECT previous_status,status,approval FROM deployment_operator_retry').fetchone(),
                             ('unknown', 'used', self.approval))

    def test_proven_requeue_expires_an_existing_operator_decision(self):
        self.approve()
        saved = self.store.pending_operator_retry(self.current)
        self.store.requeue_unstarted(self.current)
        self.store.transition(self.current, 'reserved', 'running')
        self.store.transition(self.current, 'running', 'unknown')
        self.assertNotEqual(self.store.operator_retry_context(self.current), saved[0])
        self.assertIsNone(self.store.pending_operator_retry(self.current))
        with self.assertRaisesRegex(ValueError, 'no longer eligible'):
            run_authorized(self.store, self.current, saved, lambda _: True, self.guard)
        self.guard.operator_retry_deploy.assert_not_called()

    def test_proven_requeue_rejects_backup_from_the_prior_attempt(self):
        self.store.requeue_unstarted(self.current)
        self.store.transition(self.current, 'reserved', 'running')
        self.store.transition(self.current, 'running', 'unknown')
        with self.assertRaisesRegex(ValueError, 'Backup'):
            self.approve()
        self.guard.operator_retry_proof.assert_not_called()

    def test_exact_private_copy_required_before_authorization(self):
        for backup in (self.store, DeploymentState(self.backup.path.with_suffix('.missing'))):
            with self.assertRaises((ValueError, FileNotFoundError)):
                self.approve(backup=backup)
        with closing(sqlite3.connect(self.backup.path)) as db, db:
            db.execute("UPDATE deployment SET result='inexact' WHERE deployment_id=?", (self.current['id'],))
        with self.assertRaisesRegex(ValueError, 'Backup'):
            self.approve()
        self.guard.operator_retry_proof.assert_not_called()

    def test_stale_branch_scope_or_ci_invalidates_without_sending(self):
        self.approve()
        decision = self.store.pending_operator_retry(self.current)
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: False, self.guard), 'invalidated')
        self.assertIsNone(self.store.pending_operator_retry(self.current))
        self.assertEqual(self.store.get(7)['status'], 'unknown')
        self.guard.operator_retry_deploy.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.approve()

    def test_changed_executor_proof_invalidates_the_decision(self):
        self.approve()
        decision = self.store.pending_operator_retry(self.current)
        self.guard.operator_retry_proof.return_value = {**self.proof, 'evidence': 'e'*64}
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, self.guard), 'invalidated')
        self.guard.operator_retry_deploy.assert_not_called()

    def test_interruption_after_send_blocks_automatic_reuse(self):
        self.approve()
        decision = self.store.pending_operator_retry(self.current)
        self.guard.operator_retry_deploy.side_effect = TimeoutError
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, self.guard), 'unknown')
        self.assertIsNone(DeploymentState(self.store.path).pending_operator_retry(self.current))
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.approve()
        self.guard.operator_retry_deploy.assert_called_once()

    def test_two_workers_consume_exactly_one_decision(self):
        self.approve()
        decision = self.store.pending_operator_retry(self.current)
        def run():
            try:
                return run_authorized(self.store, self.current, decision, lambda _: True, self.guard)
            except ValueError:
                return 'blocked'
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual([future.result() for future in (pool.submit(run), pool.submit(run))],
                                  ['succeeded', 'blocked'])
        self.guard.operator_retry_deploy.assert_called_once()

    def test_positive_receipt_between_review_and_cas_blocks_repeat(self):
        self.approve()
        decision = self.store.pending_operator_retry(self.current)
        def verify(request):
            reconcile_deployment(self.store, request, self.result)
            return True
        with self.assertRaisesRegex(ValueError, 'no longer eligible'):
            run_authorized(self.store, self.current, decision, verify, self.guard)
        self.guard.operator_retry_deploy.assert_not_called()
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('SELECT status FROM deployment_operator_retry').fetchone(), ('invalidated',))

    def test_failure_during_cas_rolls_back_both_rows(self):
        self.approve()
        decision = self.store.pending_operator_retry(self.current)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("CREATE TRIGGER refused_start BEFORE UPDATE ON deployment WHEN NEW.status='running' "
                       "BEGIN SELECT RAISE(IGNORE); END")
        with self.assertRaisesRegex(ValueError, 'state changed'):
            run_authorized(self.store, self.current, decision, lambda _: True, self.guard)
        self.assertEqual(self.store.pending_operator_retry(self.current), decision)
        self.assertEqual(self.store.get(7)['status'], 'unknown')
        self.guard.operator_retry_deploy.assert_not_called()

    def test_client_sends_proof_to_guarded_action_only(self):
        guard = ProjectExecutor((sys.executable, '-c',
                                 'import json,sys; print(json.dumps(json.load(sys.stdin)))'))
        self.assertEqual(guard.operator_retry_deploy(self.current, self.proof),
                         dict(action='operator-retry-deploy', request=self.current, proof=self.proof))

    def test_controller_consumes_a_decision_only_with_the_configured_guard(self):
        self.approve()
        normal = Mock()
        normal.status.side_effect = ValueError('No matching receipt')
        factory = Mock(side_effect={'/fixed/normal': normal, '/fixed/operator': self.guard}.__getitem__)
        project = dict(repository_id=7, owner='example', repository='project',
                       deployment_enabled=True, deployment_executor='/fixed/normal')
        config = dict(app_id=1, installation_id=2, deployment_state_path=str(self.store.path),
                      projects=[project])

        def poll():
            stop = threading.Event()
            with (patch.object(stop, 'wait', side_effect=lambda _: stop.set()),
                  patch('agf.deployment.schedule.AppToken', return_value=lambda: 'synthetic'),
                  patch('agf.deployment.schedule.attest', return_value=True) as attest,
                  patch('agf.deployment.schedule.bootstrap_current_main'),
                  patch('agf.deployment.schedule.dispatch_current')):
                run_deployments(stop, config, b'synthetic', executor_factory=factory)
            return attest

        poll().assert_not_called()
        self.assertIsNotNone(self.store.pending_operator_retry(self.current))
        self.guard.operator_retry_deploy.assert_not_called()

        project['deployment_operator_retry_guard'] = '/fixed/operator'
        poll().assert_called_once()
        normal.assert_not_called()
        self.guard.operator_retry_deploy.assert_called_once_with(self.current, self.proof)
        self.assertEqual(self.store.get(7)['status'], 'succeeded')
