"""Synthetic race: a stale status query must not resurrect a consumed failed verdict."""
import io
import json
import sqlite3
import sys
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agf_operator_retry_failed import FailedRetryTests, Guard, REPO  # noqa: E402

import agf.deployment.attestation as attestation  # noqa: E402
import agf.deployment.controller_executor as executor  # noqa: E402
from agf.deployment.state import DeploymentState  # noqa: E402


class RetryInFlightTests(FailedRetryTests):
    # Reuses the synthetic ledger + executor fixture; inherited scenarios rerun here too.

    def consume(self, status='running'):
        """Operator consumed the failed-route consent; dispatch has not yet taken deploy.lock."""
        guard = Guard()
        sequence, proof = self.approve(guard)
        self.store.finish_operator_retry(self.current, sequence, proof, start=True)
        if status == 'unknown':
            self.store.transition(self.current, 'running', 'unknown')
        return guard, sequence, proof

    def set_row(self, sql, *args):
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute(sql, args)

    # Ledger lookup -------------------------------------------------------
    def test_ledger_paired_used_running_and_unknown_are_in_flight(self):
        for status in ('running', 'unknown'):
            with self.subTest(status=status):
                self.setUp()
                self.consume(status)
                self.assertEqual(self.store.get(REPO)['status'], status)
                self.assertIs(self.store.operator_retry_in_flight(self.current), True)

    def test_ledger_absent_pending_or_wrong_request_is_not_in_flight(self):
        self.assertIs(self.store.operator_retry_in_flight(self.current), False)  # no table
        guard = Guard()
        self.approve(guard)
        self.assertIs(self.store.operator_retry_in_flight(self.current), False)  # pending
        other = dict(self.current, changes=['other-change'])
        self.assertIs(self.store.operator_retry_in_flight(other), False)  # wrong request
        self.assertIs(self.store.operator_retry_in_flight(self.previous), False)

    def test_ledger_rejects_mismatched_sequence_or_route(self):
        self.consume()
        self.set_row('UPDATE deployment_operator_retry SET sequence=sequence+100')
        self.assertIs(self.store.operator_retry_in_flight(self.current), False)
        self.set_row('UPDATE deployment_operator_retry SET sequence=sequence-100, previous_status=?', 'unknown')
        self.assertIs(self.store.operator_retry_in_flight(self.current), False)

    def test_ledger_malformed_state_raises(self):
        self.consume()
        self.set_row("UPDATE deployment_operator_retry SET sequence='x'")
        with self.assertRaises(ValueError):
            self.store.operator_retry_in_flight(self.current)

    def test_ledger_lookup_is_read_only(self):
        self.consume()
        with patch.object(DeploymentState, '_connect', autospec=True,
                          side_effect=DeploymentState._connect) as connect:
            self.store.operator_retry_in_flight(self.current)
        self.assertTrue(all(c.kwargs.get('readonly') is True for c in connect.call_args_list))

    # Executor ------------------------------------------------------------
    def test_stale_status_after_consumed_consent_gets_no_reply(self):
        for status in ('running', 'unknown'):
            with self.subTest(status=status):
                self.setUp()
                self.consume(status)
                before = self.receipt.read_bytes()
                for action in ('status', 'deploy'):
                    with self.assertRaisesRegex(RuntimeError, 'superseded by an operator retry'):
                        executor.execute(action, self.current, port=4300)
                self.assertEqual(self.receipt.read_bytes(), before)
                self.assertEqual(self.store.get(REPO)['status'], status)

    def test_race_then_retry_still_attests_and_succeeds(self):
        guard, sequence, proof = self.consume()
        with self.assertRaises(RuntimeError):
            executor.execute('status', self.current, port=4300)  # older scheduler: no reply
        self.assertEqual(self.store.get(REPO)['status'], 'running')  # left in progress
        self.ready.side_effect = None
        self.ready.return_value = True
        from agf.deployment.worker import execute_started
        result = execute_started(self.store, self.current, lambda c: guard.operator_retry_deploy(c, proof))
        self.assertEqual(result, 'succeeded')
        self.assertEqual(executor.execute('status', self.current, port=4300)['status'], 'succeeded')

    def test_no_retry_or_pending_keeps_historical_failure(self):
        self.assertEqual(executor.execute('status', self.current, port=4300)['status'], 'failed')
        self.approve(Guard())
        self.assertEqual(executor.execute('status', self.current, port=4300)['status'], 'failed')

    def test_helper_failure_or_malformed_reply_fails_closed(self):
        self.consume()
        self.set_row("UPDATE deployment_operator_retry SET status='invalidated'")  # ledger alone would allow
        replies = [OSError('helper down'), b'not json', b'{"in_flight":"no"}', b'{"confirmed":true}',
                   b'{"in_flight":false,"x":1}', b'[]']
        for reply in replies:
            with self.subTest(reply=reply):
                def fetch(name, data, *, timeout, output=None, reply=reply):
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
                with patch.object(executor, 'helper', side_effect=fetch):
                    with self.assertRaises(RuntimeError):
                        executor.execute('status', self.current, port=4300)

    def test_marked_outcomes_skip_the_check(self):
        for final in ('succeeded', 'failed'):
            with self.subTest(final=final):
                self.setUp()
                guard, sequence, proof = self.consume()
                if final == 'succeeded':
                    self.ready.side_effect = None
                    self.ready.return_value = True
                executor.execute('operator-retry-deploy', self.current, port=4300, proof=proof)
                self.assertIn('retry', json.loads(self.receipt.read_bytes()))
                self.helper.reset_mock()
                self.helper.side_effect = AssertionError('no lookup for marked outcomes')
                self.assertEqual(executor.execute('status', self.current, port=4300)['status'], final)

    # Helper CLI purpose ---------------------------------------------------
    def run_cli(self, payload):
        config = {'projects': [], 'deployment_state_path': str(self.store.path)}
        path = self.root / 'config.json'
        path.write_text(json.dumps(config))
        out = io.StringIO()
        with patch('agf.controller.service.validate_config', side_effect=lambda v: v), \
                patch.object(attestation, 'read_private_file', side_effect=AssertionError('key read')), \
                patch.object(attestation, 'AppToken', side_effect=AssertionError('token')), \
                patch.object(attestation, 'github_request', side_effect=AssertionError('github')), \
                patch.object(sys, 'argv', ['deployment_attestation', str(path)]), \
                patch.object(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(json.dumps(payload).encode()))), \
                redirect_stdout(out):
            attestation.main()
        return json.loads(out.getvalue())

    def test_cli_purpose_is_ledger_only(self):
        payload = {'purpose': 'retry-in-flight', 'request': self.current}
        self.assertEqual(self.run_cli(payload), {'in_flight': False})
        self.consume()
        self.assertEqual(self.run_cli(payload), {'in_flight': True})
        with self.assertRaises(ValueError):
            self.run_cli(payload | {'proof': {}})


del FailedRetryTests  # keep discovery from collecting the base class a second time here

if __name__ == '__main__':
    unittest.main()
