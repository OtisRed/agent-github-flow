"""Only the exact running attempt or explicit unknown-state recovery is attested."""
import sys
import io
import json
from contextlib import redirect_stdout
from types import SimpleNamespace
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agf.deployment import attestation
from agf.deployment.attestation import attest
from agf.deployment.state import DeploymentState


class AttestationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store = DeploymentState(Path(self.temp.name) / 'state.sqlite'); self.store.initialize()
        self.config = {'projects': [{'repository_id': 42, 'owner': 'owner', 'repository': 'repo',
                                    'deployment_enabled': True, 'deployment_checks': [{'context': 'verify', 'app_id': 1}]}]}
        self.req = {'id': 'main-1', 'repository_id': 42, 'target': 'main', 'commit': 'a' * 40, 'changes': ['issue-1']}
        self.store.reserve(self.req)
        self.store.transition(self.req, 'reserved', 'running')

    @unittest.skipUnless(sys.platform != "win32", "deployment operator runs on POSIX")
    def test_cli_preserves_request_and_explicit_recovery_mode(self):
        config = {**self.config, "app_id": 1, "installation_id": 2, "app_key_path": "synthetic",
                  "deployment_state_path": str(self.store.path)}
        config_file = self.store.path.with_name("config.json")
        config_file.write_text(json.dumps(config), encoding="utf-8")
        with patch("agf.controller.service.validate_config", side_effect=lambda value: value), \
                patch.object(attestation, "read_private_file", return_value=b"synthetic"), \
                patch.object(attestation, "AppToken", return_value=lambda: "token") as token, \
                patch.object(attestation, "attest", return_value=True) as verify, \
                patch.object(sys, "argv", ["deployment_attestation", str(config_file)]):
            for payload in ({"purpose": "unsupported", "request": self.req}, {**self.req, "commit": "invalid"}):
                with self.subTest(payload=payload), patch.object(sys, "stdin", SimpleNamespace(
                        buffer=io.BytesIO(json.dumps(payload).encode()))):
                    with self.assertRaises(ValueError):
                        attestation.main()
            token.assert_not_called()
            verify.assert_not_called()

            for payload, recovery in ((self.req, False), ({"purpose": "recovery", "request": self.req}, True)):
                with self.subTest(recovery=recovery), patch.object(sys, "stdin", SimpleNamespace(
                        buffer=io.BytesIO(json.dumps(payload).encode()))), redirect_stdout(io.StringIO()) as out:
                    attestation.main()
                    self.assertEqual(json.loads(out.getvalue()), {"confirmed": True})
                    self.assertEqual(verify.call_args.args[1:3], (self.req, "token"))
                    self.assertEqual(verify.call_args.kwargs, {"recovery": recovery})

    def test_only_running_exact_request_and_scope_are_confirmed(self):
        with patch('agf.deployment.attestation.verify_head_and_ci', return_value=True), \
             patch('agf.deployment.attestation.promoted_scope', return_value={'changes': ['issue-1'], 'commits': ['b' * 40]}):
            self.assertTrue(attest(self.config, self.req, 'token', self.store))
            self.assertFalse(attest(self.config, {**self.req, 'changes': ['issue-2']}, 'token', self.store))
            self.store.transition(self.req, 'running', 'succeeded')
            self.assertFalse(attest(self.config, self.req, 'token', self.store))

    def test_stale_ci_or_mismatched_promotion_is_not_confirmed(self):
        with patch('agf.deployment.attestation.verify_head_and_ci', return_value=False):
            self.assertFalse(attest(self.config, self.req, 'token', self.store))
        with patch('agf.deployment.attestation.verify_head_and_ci', return_value=True), \
             patch('agf.deployment.attestation.promoted_scope', return_value={'changes': ['issue-2'], 'commits': ['b' * 40]}):
            self.assertFalse(attest(self.config, self.req, 'token', self.store))

    def test_smoke_requires_empty_scope_and_enabled_project(self):
        self.store.transition(self.req, 'running', 'succeeded')
        smoke = {'id': 'smoke-1', 'repository_id': 42, 'target': 'smoke', 'commit': 'b' * 40, 'changes': []}
        self.store.reserve(smoke); self.store.transition(smoke, 'reserved', 'running')
        with patch('agf.deployment.attestation.verify_head_and_ci', return_value=True):
            self.assertTrue(attest(self.config, smoke, 'token', self.store))
            self.config['projects'][0]['deployment_enabled'] = False
            self.assertFalse(attest(self.config, smoke, 'token', self.store))

    def test_unknown_attempt_requires_explicit_recovery_and_exact_ci(self):
        self.store.transition(self.req, 'running', 'unknown')
        with patch('agf.deployment.attestation.verify_head_and_ci', return_value=True), \
             patch('agf.deployment.attestation.promoted_scope', return_value={'changes': ['issue-1'], 'commits': ['b' * 40]}):
            self.assertFalse(attest(self.config, self.req, 'token', self.store))
            self.assertTrue(attest(self.config, self.req, 'token', self.store, recovery=True))
            self.assertFalse(attest(self.config, {**self.req, 'changes': ['issue-2']}, 'token', self.store, recovery=True))
        with patch('agf.deployment.attestation.verify_head_and_ci', return_value=False):
            self.assertFalse(attest(self.config, self.req, 'token', self.store, recovery=True))


    def test_smoke_only_rejects_attestation_for_main(self):
        self.config['projects'][0]['deployment_smoke_only'] = True
        with patch('agf.deployment.attestation.verify_head_and_ci') as verify:
            self.assertFalse(attest(self.config, self.req, 'token', self.store))
            self.assertFalse(attest(self.config, self.req, 'token', self.store, recovery=True))
            verify.assert_not_called()


if __name__ == '__main__':
    unittest.main()
