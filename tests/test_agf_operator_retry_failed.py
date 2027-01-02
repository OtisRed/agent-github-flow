"""Synthetic ledger + versioned executor: once-only retry after a confirmed rollback."""
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import agf.deployment.controller_executor as executor
import agf.deployment.release_runtime as pilot
from agf.deployment.operator_retry import authorize, run_authorized
from agf.deployment.schedule import run_deployments
from agf.deployment.state import DeploymentState
from agf.deployment.worker import reconcile_deployment
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agf_controller_executor import archive, request  # noqa: E402

APPROVAL = 'https://github.com/example/project/issues/1015#issuecomment-1'
REPO = pilot.REPOSITORY


class Guard:
    """Stands in for the socket client; calls the executor under test directly."""
    def __init__(self, lost=False):
        self.lost = lost
        self.deploys = 0

    def operator_retry_proof(self, req):
        return executor.execute('operator-retry-proof', req, port=4300)

    def operator_retry_deploy(self, req, proof):
        self.deploys += 1
        result = executor.execute('operator-retry-deploy', req, port=4300, proof=proof)
        if self.lost:
            raise TimeoutError('reply lost')
        return result


class FailedRetryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.baseline, self.sha = 'a' * 40, 'b' * 40
        self.pin = self.root / 'pin'
        self.enterContext(patch.multiple(executor, STATE=self.root, HANDOVER=self.root / 'handover.json'))
        self.enterContext(patch.multiple(pilot, PIN=self.pin, RELEASES=self.root,
                                         POSTGRES_MODE=self.root / 'postgres-selector.json'))
        self.pin.write_bytes(pilot.pin_text(self.baseline))
        self.enterContext(patch.object(pilot, '_trusted_path'))
        self.enterContext(patch.object(pilot, 'check_release'))
        self.command = self.enterContext(patch.object(pilot, 'command'))
        self.ready = self.enterContext(patch.object(pilot, 'ready', side_effect=lambda c, *_: c != self.sha))
        self.authorization = b'{"confirmed":true}'
        self.helper = self.enterContext(patch.object(executor, 'helper', side_effect=self.fetch))
        # Ledger mirrors the executor: baseline succeeded, candidate failed after rollback.
        self.store = DeploymentState(self.root / 'ledger.sqlite')
        self.store.initialize()
        self.previous, self.current = request(self.baseline), request(self.sha)
        self.store.reserve(self.previous)
        self.store.transition(self.previous, 'reserved', 'running')
        self.store.transition(self.previous, 'running', 'succeeded')
        self.store.reserve(self.current)
        self.store.transition(self.current, 'reserved', 'running')
        first = executor.execute('deploy', self.current, port=4300)
        self.assertEqual((first['status'], first['observed_commit']), ('failed', self.baseline))
        self.store.transition(self.current, 'running', 'failed')
        self.receipt = self.root / (self.sha + '.json')
        self.original = self.receipt.read_bytes()
        self.backup = DeploymentState(self.root / 'backup.sqlite')
        self.copy_backup()
        self.calls = self.command.call_count

    def copy_backup(self):
        self.backup.path.unlink(missing_ok=True)
        self.backup.path.touch(mode=0o600)
        with closing(sqlite3.connect(self.store.path)) as source, closing(sqlite3.connect(self.backup.path)) as copy:
            source.backup(copy)

    def fetch(self, name, data, *, timeout, output=None):
        if name == 'deployment_attestation.py':
            payload = json.loads(data)
            if payload.get('purpose') == 'retry-in-flight':
                in_flight = self.store.operator_retry_in_flight(payload['request'])
                return json.dumps({'in_flight': in_flight}).encode()
            if payload.get('purpose') == 'operator-retry' and not self.store.operator_retry_started(
                    payload['request'], payload['proof']):
                return b'{"confirmed":false}'
            return self.authorization
        output.write((json.loads(data)['request']['commit'] + '\n').encode() + archive())

    def approve(self, guard):
        authorize(self.store, self.backup, REPO, self.current['id'], APPROVAL, lambda _: True, guard)
        return self.store.pending_operator_retry(self.current)

    def decision_row(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            return db.execute('SELECT previous_status,status FROM deployment_operator_retry').fetchall()

    def history(self):
        return self.root / executor.HISTORY / (self.sha + '.failed.json')

    def test_retry_succeeds_once_and_preserves_original_failure(self):
        guard = Guard()
        decision = self.approve(guard)
        self.ready.side_effect = None
        self.ready.return_value = True
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed'),
                         'succeeded')
        self.assertEqual(self.store.get(REPO)['status'], 'succeeded')
        self.assertEqual(executor.current_pin(), self.sha)
        self.assertEqual(self.decision_row(), [('failed', 'used')])
        self.assertEqual(self.history().read_bytes(), self.original)
        self.assertEqual(json.loads(self.original)['status'], 'failed')
        self.assertEqual(json.loads(self.receipt.read_bytes())['status'], 'succeeded')
        # Replay of the consumed decision and of the executor request cannot restart.
        with self.assertRaises((ValueError, RuntimeError)):
            run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed')
        with self.assertRaises(RuntimeError):
            executor.execute('operator-retry-deploy', self.current, port=4300, proof=decision[1])
        self.assertEqual(guard.deploys, 1)
        self.assertEqual(self.command.call_count, self.calls + 2)
        self.assertEqual(executor.execute('status', self.current, port=4300)['status'], 'succeeded')

    def test_second_rollback_is_final_and_the_decision_cannot_be_reused(self):
        guard = Guard()
        decision = self.approve(guard)
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed'), 'failed')
        self.assertEqual(self.store.get(REPO)['status'], 'failed')
        self.assertEqual(executor.current_pin(), self.baseline)
        self.assertIn('retry', json.loads(self.receipt.read_bytes()))
        self.assertEqual(self.history().read_bytes(), self.original)
        with self.assertRaises(RuntimeError):
            guard.operator_retry_proof(self.current)  # marked retry is no longer the original failed receipt
        self.copy_backup()
        with self.assertRaises((ValueError, RuntimeError)):
            self.approve(guard)
        self.assertEqual(guard.deploys, 1)

    def test_changed_proof_sha_or_absent_receipt_never_restarts(self):
        guard = Guard()
        decision = self.approve(guard)
        proof = decision[1]
        for bad in ({**proof, 'evidence': '0' * 64}, {**proof, 'baseline': 'c' * 40}, None):
            with self.assertRaises((ValueError, RuntimeError)):
                executor.execute('operator-retry-deploy', self.current, port=4300, proof=bad)
        other = request('c' * 40)
        with self.assertRaisesRegex(RuntimeError, 'No failed receipt'):
            executor.execute('operator-retry-proof', other, port=4300)
        with self.assertRaises(RuntimeError):
            executor.execute('operator-retry-deploy', other, port=4300, proof={**proof, 'request': other})
        # Baseline drift between authorization and dispatch blocks before any claim.
        self.pin.write_bytes(pilot.pin_text('d' * 40))
        with self.assertRaisesRegex(RuntimeError, 'confirmed rollback'):
            run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed')
        self.assertEqual(self.store.pending_operator_retry(self.current), decision)
        self.pin.write_bytes(pilot.pin_text(self.baseline))
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: False, guard, 'failed'),
                         'invalidated')
        self.assertEqual(self.store.get(REPO)['status'], 'failed')
        self.assertFalse(self.history().exists())
        self.assertEqual((self.command.call_count, guard.deploys), (self.calls, 0))

    def test_executor_rejects_proof_before_recovery_decision_is_used(self):
        guard = Guard()
        proof = self.approve(guard)[1]
        with self.assertRaisesRegex(ValueError, 'Deployment authorization changed'):
            guard.operator_retry_deploy(self.current, proof)
        self.assertEqual(self.receipt.read_bytes(), self.original)
        self.assertEqual(self.decision_row(), [('failed', 'pending')])
        self.assertFalse(self.history().exists())
        self.assertEqual(self.command.call_count, self.calls)

    def test_stale_attestation_under_lock_changes_nothing(self):
        guard = Guard()
        decision = self.approve(guard)
        self.authorization = b'{"confirmed":false}'
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed'), 'unknown')
        self.assertEqual(self.receipt.read_bytes(), self.original)
        self.assertFalse(self.history().exists())
        self.assertEqual(self.command.call_count, self.calls)

    def test_lost_reply_is_uncertain_then_proven_by_status(self):
        guard = Guard(lost=True)
        decision = self.approve(guard)
        self.ready.side_effect = None
        self.ready.return_value = True
        self.assertEqual(run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed'), 'unknown')
        self.assertIsNone(self.store.pending_operator_retry(self.current))
        reconcile_deployment(self.store, self.current, executor.execute('status', self.current, port=4300))
        self.assertEqual(self.store.get(REPO)['status'], 'succeeded')
        self.assertEqual(guard.deploys, 1)

    def test_crash_mid_retry_reports_in_flight_not_original_failure(self):
        guard = Guard()
        decision = self.approve(guard)
        self.command.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run_authorized(self.store, self.current, decision, lambda _: True, guard, 'failed')
        self.command.side_effect = None
        self.assertEqual(self.store.get(REPO)['status'], 'running')
        self.assertEqual(json.loads(self.receipt.read_bytes())['status'], 'running')
        with self.assertRaisesRegex(RuntimeError, 'reconciliation'):
            executor.execute('status', self.current, port=4300)  # in flight: neither old failure nor success
        with self.assertRaises(RuntimeError):
            executor.execute('operator-retry-deploy', self.current, port=4300, proof=decision[1])
        self.assertEqual(self.history().read_bytes(), self.original)
        self.ready.side_effect = None
        self.ready.return_value = True
        self.assertEqual(executor.execute('status', self.current, port=4300)['status'], 'succeeded')

    def test_scheduler_does_not_let_the_original_failed_status_swallow_the_decision(self):
        guard = Guard()
        self.approve(guard)
        self.ready.side_effect = None
        self.ready.return_value = True
        normal = Mock()
        normal.status.side_effect = lambda req: executor.execute('status', req, port=4300)
        factory = Mock(side_effect={'/fixed/normal': normal, '/fixed/operator': guard}.__getitem__)
        project = dict(repository_id=REPO, owner='example', repository='project', deployment_enabled=True,
                       deployment_executor='/fixed/normal', deployment_operator_retry_guard='/fixed/operator')
        config = dict(app_id=1, installation_id=2, deployment_state_path=str(self.store.path), projects=[project])
        stop = threading.Event()
        with (patch.object(stop, 'wait', side_effect=lambda _: stop.set()),
              patch('agf.deployment.schedule.AppToken', return_value=lambda: 'synthetic'),
              patch('agf.deployment.schedule.attest', return_value=True) as attest,
              patch('agf.deployment.schedule.bootstrap_current_main'),
              patch('agf.deployment.schedule.dispatch_current')):
            run_deployments(stop, config, b'synthetic', executor_factory=factory)
        self.assertEqual(attest.call_args.kwargs, {'recovery': True, 'failed': True})
        normal.status.assert_not_called()
        self.assertEqual((guard.deploys, self.store.get(REPO)['status']), (1, 'succeeded'))


class LegacyDecisionTableTests(unittest.TestCase):
    LEGACY = ("CREATE TABLE deployment_operator_retry (repository_id INTEGER NOT NULL,"
              " deployment_id TEXT NOT NULL, sequence INTEGER NOT NULL, request TEXT NOT NULL, proof TEXT NOT NULL,"
              " approval TEXT NOT NULL, backup TEXT NOT NULL, previous_status TEXT NOT NULL CHECK(previous_status='unknown'),"
              " authorized_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','used','invalidated')),"
              " PRIMARY KEY(repository_id,deployment_id))")

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = DeploymentState(root / 'ledger.sqlite')
        self.store.initialize()
        self.legacy_row = (7, 'main-' + 'e' * 40, 1, '{}', '{}', APPROVAL, '/b', 'unknown', '2026-01-01', 'used')
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute(self.LEGACY)
            db.execute('INSERT INTO deployment_operator_retry VALUES(?,?,?,?,?,?,?,?,?,?)', self.legacy_row)
        self.ok = dict(id='main-' + 'a' * 40, repository_id=7, target='main', commit='a' * 40, changes=['issue-1'])
        self.req = dict(self.ok, id='main-' + 'b' * 40, commit='b' * 40)
        for req, outcome in ((self.ok, 'succeeded'), (self.req, None)):
            self.store.reserve(req)
            self.store.transition(req, 'reserved', 'running')
            if outcome:
                self.store.transition(req, 'running', outcome)

    def rows(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            return (db.execute('SELECT * FROM deployment_operator_retry ORDER BY deployment_id DESC').fetchall(),
                    db.execute("SELECT sql FROM sqlite_master WHERE name='deployment_operator_retry'").fetchone()[0])

    def test_unknown_route_keeps_legacy_table_untouched(self):
        self.store.transition(self.req, 'running', 'unknown')
        seq = self.store.operator_retry_context(self.req)
        self.store.authorize_operator_retry(self.req, seq, {'p': 1}, APPROVAL, '/backup')
        rows, sql = self.rows()
        self.assertIn("CHECK(previous_status='unknown')", sql)
        self.assertEqual(rows[0], self.legacy_row)
        self.assertEqual(self.store.pending_operator_retry(self.req), (seq, {'p': 1}))
        self.store.finish_operator_retry(self.req, seq, {'p': 1}, start=True)
        self.assertEqual(self.store.get(7)['status'], 'running')

    def test_failed_route_widens_table_and_preserves_rows(self):
        self.store.transition(self.req, 'running', 'failed')
        self.assertIsNone(self.store.operator_retry_context(self.req))
        seq = self.store.operator_retry_context(self.req, previous='failed')
        self.store.authorize_operator_retry(self.req, seq, {'p': 2}, APPROVAL, '/backup', previous='failed')
        rows, sql = self.rows()
        self.assertIn("previous_status IN ('unknown','failed')", sql)
        self.assertEqual(rows[0], self.legacy_row)
        self.assertEqual(rows[1][7:], ('failed', rows[1][8], 'pending'))
        self.store.finish_operator_retry(self.req, seq, {'p': 2}, start=True)
        self.assertEqual(self.store.get(7)['status'], 'running')
        with self.assertRaisesRegex(ValueError, 'no longer eligible'):
            self.store.finish_operator_retry(self.req, seq, {'p': 2}, start=True)


if __name__ == '__main__':
    unittest.main()
