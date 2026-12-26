import json
import io
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agf.deployment.client import ProjectExecutor
from agf.deployment import retry
from agf.deployment.retry import requeue_unstarted
from agf.deployment.state import DeploymentState
from agf.deployment.worker import reconcile_deployment, run_deployment_once


class DeploymentRetryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = DeploymentState(Path(temporary.name) / 'agf.sqlite')
        self.store.initialize()
        self.request = {'id': 'main-' + 'a'*40, 'repository_id': 7, 'target': 'main',
                        'commit': 'a'*40, 'changes': ['issue-63']}
        self.success = {'id': self.request['id'], 'target': 'main', 'commit': self.request['commit'],
                        'observed_commit': self.request['commit'], 'status': 'succeeded'}
        self.store.reserve(self.request)
        self.store.transition(self.request, 'reserved', 'running')

    def requeue(self, *, verify=lambda _: True, execute=None, attempt_id=None):
        if execute is None:
            execute = SimpleNamespace(retry_status=lambda request: {'request': request, 'status': 'not-started'})
        return requeue_unstarted(self.store, 7, attempt_id or self.request['id'], verify, execute)

    @unittest.skipUnless(sys.platform != "win32", "deployment operator runs on POSIX")
    def test_cli_rejects_wrong_repository_and_can_retry_exact_attempt(self):
        self.store.transition(self.request, "running", "unknown")
        config_file = self.store.path.with_name("config.json")
        config = {"app_id": 1, "installation_id": 2, "app_key_path": "synthetic",
                  "deployment_state_path": str(self.store.path),
                  "projects": [{"repository_id": 7, "deployment_enabled": True, "deployment_executor": "/fixture"}]}
        config_file.write_text(json.dumps(config), encoding="utf-8")
        executor = SimpleNamespace(retry_status=lambda req: {"request": req, "status": "not-started"})
        args = ["deployment_retry", str(config_file), "8", self.request["id"]]
        with patch("agf.controller.service.validate_config", side_effect=lambda value: value), \
                patch.object(retry, "read_private_file", return_value=b"synthetic"), \
                patch.object(retry, "AppToken", return_value=lambda: "synthetic-token") as token, \
                patch.object(retry, "trusted_executor", return_value=executor), \
                patch.object(retry, "attest", return_value=False) as attest, \
                patch.object(sys, "argv", args), redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as wrong_project:
                retry.main()
            self.assertEqual(wrong_project.exception.code, 1)
            token.assert_not_called()
            self.assertEqual(self.store.get(7)["status"], "unknown")

            args[2] = "7"
            with self.assertRaises(SystemExit) as stale_proof:
                retry.main()
            self.assertEqual(stale_proof.exception.code, 1)
            self.assertEqual(self.store.get(7)["status"], "unknown")

            attest.return_value = True
            retry.main()
        self.assertEqual(json.loads(out.getvalue()), {"id": self.request["id"], "status": "reserved"})
        self.assertEqual(self.store.get(7)["status"], "reserved")
        self.assertEqual(attest.call_args.kwargs, {"recovery": True})

    def test_requeues_same_request_and_keeps_promotion_blocked_until_deploy(self):
        self.store.transition(self.request, 'running', 'unknown')
        with self.assertRaisesRegex(ValueError, 'Previous deployment'):
            self.store.reserve({**self.request, 'id': 'other'})
        script = ("import json,sys; envelope=json.load(sys.stdin); assert envelope['action']=='retry-status'; "
                  "print(json.dumps({'request':envelope['request'],'status':'not-started'}))")
        self.assertEqual(self.requeue(execute=ProjectExecutor((sys.executable, '-c', script))), 'reserved')
        with self.store.promotion_guard(7) as can_promote:
            self.assertFalse(can_promote(self.request['commit']))
        self.assertEqual(run_deployment_once(self.store, self.request, lambda _: True,
                                             lambda _: self.success), 'succeeded')
        with self.store.promotion_guard(7) as can_promote:
            self.assertTrue(can_promote(self.request['commit']))

    def test_refuses_running_and_runtime_status_regression(self):
        with self.assertRaisesRegex(ValueError, 'matching interrupted dispatch'):
            self.requeue()
        self.store.transition(self.request, 'running', 'succeeded')
        self.store.transition(self.request, 'succeeded', 'unknown', 'runtime-unconfirmed')
        with self.assertRaisesRegex(ValueError, 'matching interrupted dispatch'):
            self.requeue()

    def test_refuses_stale_scope_wrong_identity_and_nonpositive_proof(self):
        self.store.transition(self.request, 'running', 'unknown')
        with self.assertRaisesRegex(ValueError, 'No matching'):
            self.requeue(attempt_id='another')
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            self.requeue(verify=lambda _: False)
        for change in ({'changes': []}, {'commit': 'b'*40}, {'repository_id': 8}):
            executor = SimpleNamespace(retry_status=lambda request: {
                'request': {**request, **change}, 'status': 'not-started'})
            with self.assertRaisesRegex(ValueError, 'No proof'):
                self.requeue(execute=executor)
        executor = SimpleNamespace(retry_status=lambda request: {'request': request, 'status': 'in-progress'})
        with self.assertRaisesRegex(ValueError, 'No proof'):
            self.requeue(execute=executor)
        self.assertEqual(self.store.get(7)['status'], 'unknown')

    def test_concurrent_reconciliation_prevents_requeue(self):
        self.store.transition(self.request, 'running', 'unknown')

        def proof(request):
            reconcile_deployment(self.store, request, self.success)
            return {'request': request, 'status': 'not-started'}

        with self.assertRaisesRegex(ValueError, 'no longer eligible'):
            self.requeue(execute=SimpleNamespace(retry_status=proof))
        self.assertEqual(self.store.get(7)['status'], 'succeeded')
