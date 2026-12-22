import io
import json
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mvp_errors import GitHubRequestError
from selective_promotion_executor import forward_sync_retry_due, read_job_log, run_prepared_promotion
from selective_promotion_merge import SelectiveMergeJournal


JOB = "/repos/test/repo/actions/jobs/12/logs"


class TestSelectivePromotionExecutor(unittest.TestCase):
    def redirect(self, target):
        headers = Message()
        headers["Location"] = target
        return HTTPError("https://api.github.com" + JOB, 302, "Found", headers, io.BytesIO())

    def test_signed_log_redirect_does_not_forward_token(self):
        log = io.BytesIO(b"test log")
        log.status = 200
        opener = Mock(side_effect=[
            self.redirect("https://productionresultssa31.blob.core.windows.net/log?sig=example"), log,
        ])
        self.assertEqual(read_job_log(JOB, "fixture", opener=opener), "test log")
        first, second = [call.args[0] for call in opener.call_args_list]
        self.assertEqual(first.get_header("Authorization"), "Bearer fixture")
        self.assertIsNone(second.get_header("Authorization"))

    def test_untrusted_redirect_is_never_contacted(self):
        for target in ("http://productionresultssa31.blob.core.windows.net/log?sig=example",
                       "https://productionresultssa31.blob.core.windows.net.example.org/log?sig=example"):
            with self.subTest(target=target):
                opener = Mock(side_effect=self.redirect(target))
                with self.assertRaises(GitHubRequestError):
                    read_job_log(JOB, "fixture", opener=opener)
                opener.assert_called_once()

    def test_rejects_foreign_manifest_before_contacting_github(self):
        project = {"repository_id": 1, "selective_request_path": "fixture"}
        staged = {"manifest": {"repository_id": 2, "main": "a"*40, "smoke": "b"*40,
                               "candidate": "c"*40, "tree": "d"*40,
                               "sources": [{"pr": 2, "issue": 1, "cycle": 7, "sha": "e"*40, "method": "merge"}]},
                  "pr": 3, "policy": {}, "run_id": 12, "job_id": 11}
        transport = Mock()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "selective_promotion_executor.read_private_file", return_value=json.dumps(staged).encode()
        ):
            path = Path(tmp) / "selective.sqlite"
            self.assertEqual(run_prepared_promotion(transport, "fixture", project,
                                                    project_token="fixture", journal_path=path), "blocked")
            self.assertFalse(path.exists())
        transport.assert_not_called()

    def test_routes_only_the_two_staged_jobs_through_the_log_reader(self):
        project = {"repository_id": 2, "selective_request_path": "fixture", "owner": "test",
                   "repository": "repo", "project_owner": "test", "project_number": 1}
        staged = {"manifest": {"repository_id": 2, "main": "a"*40, "smoke": "b"*40,
                               "candidate": "c"*40, "tree": "d"*40,
                               "sources": [{"pr": 2, "issue": 1, "cycle": 7, "sha": "e"*40, "method": "merge"}]},
                  "pr": 3, "policy": {"workflow_change": {"job_id": 13}}, "run_id": 11, "job_id": 12}
        trusted = "/repos/test/repo/actions/jobs/13/logs"
        unstaged = "/repos/test/repo/actions/jobs/14/logs"
        transport = Mock(return_value=({"standard": True}, None))

        def verify(*_args, read_ci, **_kwargs):
            self.assertEqual(read_ci(unstaged[1:]), {"standard": True})
            self.assertEqual(read_ci(JOB[1:]), "ordinary log")
            self.assertEqual(read_ci(trusted[1:]), "trusted log")
            return "waiting-or-stale"

        with tempfile.TemporaryDirectory() as tmp, patch(
            "selective_promotion_executor.read_private_file", return_value=json.dumps(staged).encode()
        ), patch("selective_promotion_executor.verify_and_squash", side_effect=verify), patch(
            "selective_promotion_executor.read_job_log", side_effect=["ordinary log", "trusted log"]
        ) as log_reader:
            self.assertEqual(run_prepared_promotion(transport, "fixture", project, project_token="fixture",
                                                    journal_path=Path(tmp) / "selective.sqlite"), "waiting-checks")
        self.assertEqual([item.args for item in log_reader.call_args_list],
                         [(JOB, "fixture"), (trusted, "fixture")])
        transport.assert_called_once_with(unstaged, "fixture")

    def test_deployment_guard_blocks_new_attempt_but_allows_reconciliation(self):
        project = {"repository_id": 2, "selective_request_path": "fixture", "owner": "test",
                   "repository": "repo", "project_owner": "test", "project_number": 1}
        staged = {"manifest": {"repository_id": 2, "main": "a"*40, "smoke": "b"*40,
                               "candidate": "c"*40, "tree": "d"*40,
                               "sources": [{"pr": 2, "issue": 1, "cycle": 7, "sha": "e"*40, "method": "merge"}]},
                  "pr": 3, "policy": {}, "run_id": 12, "job_id": 11}
        with tempfile.TemporaryDirectory() as tmp, patch(
            "selective_promotion_executor.read_private_file", return_value=json.dumps(staged).encode()
        ), patch("selective_promotion_executor.verify_and_squash", return_value="unknown") as verify:
            path = Path(tmp) / "selective.sqlite"
            ready = Mock(return_value=False)
            guard = Mock(side_effect=lambda: nullcontext(ready))
            def run():
                return run_prepared_promotion(Mock(), "fixture", project, project_token="fixture",
                                              journal_path=path, deployment_guard=guard)

            self.assertEqual(run(), "deployment-blocked")
            ready.assert_called_once_with(staged["manifest"]["main"])
            verify.assert_not_called()
            journal = SelectiveMergeJournal(path)
            self.assertIsNone(journal.read(2, 3))
            journal.reserve(2, 3, staged["manifest"])
            self.assertEqual(run(), "unknown")
            guard.assert_called_once()
            verify.assert_called_once()

    def test_previous_promotion_comparison_retries_only_temporary_read_failures(self):
        project = {"repository_id": 2, "selective_request_path": "fixture", "owner": "test",
                   "repository": "repo", "project_owner": "test", "project_number": 1}
        previous = "f"*40
        manifest = {"repository_id": 2, "main": previous, "smoke": "b"*40,
                    "candidate": "c"*40, "tree": "d"*40,
                    "sources": [{"pr": 2, "issue": 1, "cycle": 7, "sha": "e"*40, "method": "merge"}]}
        staged = {"manifest": manifest, "pr": 3, "policy": {}, "run_id": 11, "job_id": 12}
        old_manifest = {**manifest, "main": "a"*40}
        ahead = {"status": "ahead", "merge_base_commit": {"sha": previous}}, None
        diverged = {**ahead[0], "status": "diverged"}, None
        wrong_base = {**ahead[0], "merge_base_commit": {"sha": "a"*40}}, None
        server_error = GitHubRequestError("http-5xx")
        rate_limit = GitHubRequestError("http-429", retry_seconds=17)
        long_limit = GitHubRequestError("rate-deferred", retry_seconds=61)
        forbidden = GitHubRequestError("http-403")
        cases = [
            ("recovers", [server_error, ahead], [2], False, "waiting-checks"),
            ("exhausted", [server_error] * 3, [2, 4], False, "failed"),
            ("diverged", [server_error, diverged], [2], False, "forward-sync-required"),
            ("wrong merge base", [wrong_base], [], False, "forward-sync-required"),
            ("rate limit", [rate_limit, ahead], [17], False, "waiting-checks"),
            ("server cooldown", [GitHubRequestError("http-5xx", retry_seconds=27), ahead],
             [27], False, "waiting-checks"),
            ("long cooldown", [long_limit], [], False, "failed"),
            ("cumulative cooldown", [server_error, GitHubRequestError("http-429", retry_seconds=60)],
             [2], False, "failed"),
            ("forbidden", [forbidden], [], False, "failed"),
            ("shutdown", [server_error], [2], True, "failed"),
        ]
        for name, responses, delays, cancelled, expected in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp, patch(
                "selective_promotion_executor.read_private_file", return_value=json.dumps(staged).encode()
            ), patch("selective_promotion_executor.verify_and_squash", return_value="waiting-or-stale") as verify, redirect_stderr(io.StringIO()) as log:
                path = Path(tmp) / "selective.sqlite"
                journal = SelectiveMergeJournal(path)
                self.assertTrue(journal.reserve(2, 4, old_manifest))
                self.assertTrue(journal.confirm(2, 4, previous))
                transport = Mock(side_effect=responses)
                wait = Mock(return_value=cancelled)
                self.assertEqual(run_prepared_promotion(transport, "fixture", project,
                                                        project_token="fixture", journal_path=path, wait=wait),
                                 expected)
                if expected == "waiting-checks":
                    verify.assert_called_once()
                else:
                    verify.assert_not_called()
                self.assertIsNone(journal.read(2, 3))
                endpoint = f"/repos/test/repo/compare/{previous}...{manifest['smoke']}"
                self.assertEqual([call.args for call in transport.call_args_list],
                                 [(endpoint, "fixture")] * len(responses))
                self.assertEqual([call.args for call in wait.call_args_list], [(delay,) for delay in delays])
                if isinstance(responses[0], GitHubRequestError):
                    self.assertIn(f"stage=preflight cause={responses[0].category}", log.getvalue())
                    self.assertNotIn(endpoint, log.getvalue())

    def test_confirmed_forward_sync_retry_is_durable_and_bounded(self):
        project = {"repository_id": 2, "selective_request_path": "fixture", "owner": "test",
                   "repository": "repo", "project_owner": "test", "project_number": 1,
                   "selective_sync_enabled": True}
        staged = {"manifest": {"repository_id": 2, "main": "a"*40, "smoke": "b"*40,
                               "candidate": "c"*40, "tree": "d"*40,
                               "sources": [{"pr": 2, "issue": 1, "cycle": 7, "sha": "e"*40, "method": "merge"}]},
                  "pr": 3, "policy": {"app_id": 4}, "run_id": 11, "job_id": 12}
        main = "f"*40
        terminal_outcomes = ("forward-sync-blocked", "forward-sync-exhausted")
        for outcome in ("merged", "waiting-checks", *terminal_outcomes):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as tmp, patch(
                "selective_promotion_executor.read_private_file", return_value=json.dumps(staged).encode()
            ), patch("selective_promotion_executor.time") as clock, patch(
                "selective_promotion_merge.time", clock
            ), patch("selective_promotion_executor.publish_forward_sync") as publish:
                path = Path(tmp) / "selective.sqlite"
                journal = SelectiveMergeJournal(path)
                self.assertTrue(journal.reserve(2, 3, staged["manifest"]))
                self.assertTrue(journal.confirm(2, 3, main))
                transport = Mock()
                def run(**kwargs):
                    return run_prepared_promotion(transport, "fixture", project,
                                                  project_token="fixture", journal_path=path, **kwargs)
                clock.return_value = 100
                if outcome == "merged":
                    publish.return_value = "merged"
                    self.assertEqual(run(), "merged")
                    publish.assert_called_once()
                    self.assertEqual(publish.call_args.args[-3:], (3, main, 4))
                    self.assertIsNone(journal.forward_sync_retry(2, 3))
                    self.assertFalse(forward_sync_retry_due(project, journal))
                    transport.assert_not_called()
                    continue

                error = GitHubRequestError("http-5xx", retry_seconds=90)
                publish.side_effect = [error, error, error, error] if outcome == "forward-sync-exhausted" else [error, outcome]
                self.assertEqual(run(), "forward-sync-retry")
                self.assertEqual(run(), "forward-sync-retry")
                self.assertEqual(publish.call_count, 1)
                # Reopen the journal as after a restart.
                journal = SelectiveMergeJournal(path)
                clock.return_value = 189
                self.assertFalse(forward_sync_retry_due(project, journal))
                self.assertEqual(run(retry_only=True), "forward-sync-retry")
                self.assertEqual(publish.call_count, 1)
                for index in range(3 if outcome == "forward-sync-exhausted" else 1):
                    clock.return_value = 190 + index * 90
                    self.assertTrue(forward_sync_retry_due(project, journal))
                    expected = "forward-sync-retry" if outcome == "forward-sync-exhausted" and index < 2 else outcome
                    self.assertEqual(run(retry_only=True), expected)
                self.assertFalse(forward_sync_retry_due(project, journal))
                self.assertEqual(run(retry_only=True), outcome)
                if outcome in terminal_outcomes:
                    clock.return_value = 1000
                    journal = SelectiveMergeJournal(path, require_existing=True)
                    self.assertEqual(journal.forward_sync_retry(2, 3), (None, outcome))
                    publish.side_effect = None
                    publish.return_value = "merged"
                    self.assertEqual(run(), outcome)
                    self.assertEqual(journal.forward_sync_retry(2, 3), (None, outcome))
                self.assertEqual(publish.call_count, 4 if outcome == "forward-sync-exhausted" else 2)
                self.assertTrue(all(call.args[-3:] == (3, main, 4) for call in publish.call_args_list))
                transport.assert_not_called()

    def test_outdated_forward_sync_retry_stays_blocked_after_restart(self):
        repository_id = 2
        pr = 3
        confirmed = "f"*40
        newer = "1"*40
        project = {
            "repository_id": repository_id, "selective_request_path": "fixture",
            "selective_sync_enabled": True,
        }
        manifest = {
            "repository_id": repository_id, "main": "a"*40, "smoke": "b"*40,
            "candidate": "c"*40, "tree": "d"*40,
            "sources": [{"pr": 2, "issue": 1, "cycle": 7, "sha": "e"*40, "method": "merge"}],
        }
        staged = {"manifest": manifest, "pr": pr, "policy": {"app_id": 4}, "run_id": 11, "job_id": 12}

        for changed in ("manifest", "confirmed SHA"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as tmp, patch(
                "selective_promotion_executor.read_private_file"
            ) as staged_file, patch("selective_promotion_merge.time") as clock, patch("selective_promotion_executor.time", clock), patch(
                "selective_promotion_executor.publish_forward_sync"
            ) as publish, patch("selective_promotion_executor.verify_and_squash") as squash:
                publish.return_value = "waiting-checks"
                path = Path(tmp) / "selective.sqlite"
                clock.return_value = 100
                journal = SelectiveMergeJournal(path)
                self.assertTrue(journal.reserve(repository_id, pr, manifest))
                self.assertTrue(journal.confirm(repository_id, pr, confirmed))
                journal.defer_forward_sync(repository_id, pr, 60, reattempt=False)

                if changed == "manifest":
                    current = {**staged, "manifest": {**manifest, "smoke": "2"*40}}
                else:
                    current = staged
                    later_manifest = {**manifest, "main": confirmed,
                                      "sources": [{"pr": 5, "issue": 4, "cycle": 8, "sha": "3"*40,
                                                   "method": "merge"}]}
                    self.assertTrue(journal.reserve(repository_id, pr + 1, later_manifest))
                    self.assertTrue(journal.confirm(repository_id, pr + 1, newer))
                staged_file.return_value = json.dumps(current).encode()
                transport = Mock()

                def retry():
                    return run_prepared_promotion(transport, "fixture", project, project_token="fixture",
                                                  journal_path=path, retry_only=True)

                clock.return_value = 159
                self.assertFalse(forward_sync_retry_due(project, journal))
                clock.return_value = 160
                self.assertTrue(forward_sync_retry_due(project, journal))
                self.assertEqual(retry(), "forward-sync-blocked")

                clock.return_value = 1000
                reopened = SelectiveMergeJournal(path, require_existing=True)
                self.assertEqual(reopened.forward_sync_retry(repository_id, pr), (None, "forward-sync-blocked"))
                self.assertFalse(forward_sync_retry_due(project, reopened))
                self.assertEqual(reopened.read(repository_id, pr)[1], confirmed)
                staged_file.return_value = json.dumps(staged).encode()
                self.assertEqual(retry(), "forward-sync-blocked")
                transport.assert_not_called()
                publish.assert_not_called()
                squash.assert_not_called()
