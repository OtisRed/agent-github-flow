import io
import json
import subprocess
import tempfile
import sys
from contextlib import redirect_stderr
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mvp_errors import GitHubRequestError
from agf.promotion.forward_sync import fetch_refs, publish_forward_sync
from agf.promotion.executor import forward_sync_retry_due, run_prepared_promotion
from agf.promotion.merge import SelectiveMergeJournal


class ForwardSyncTests(unittest.TestCase):
    main, smoke = "a" * 40, "b" * 40
    project = {"owner": "Owner", "repository": "repo", "repository_id": 1, "admission_sync_bot_id": 2}

    def test_unprotected_smoke_does_not_fetch_or_write(self):
        def fake(path, token):
            if path.endswith("/git/ref/heads/smoke"):
                return {"object": {"sha": self.smoke}}, None
            if "/compare/" in path:
                return {"status": "diverged"}, None
            if path.endswith("/branches/smoke/protection"):
                return {"required_status_checks": {"strict": False}}, None
            return {"id": 1, "allow_merge_commit": True, "allow_auto_merge": True}, None

        transport, fetch = Mock(side_effect=fake), Mock()
        self.assertEqual(publish_forward_sync(transport, "fixture", self.project, Mock(),
                                              3, self.main, 4, fetch=fetch), "forward-sync-blocked")
        fetch.assert_not_called()
        self.assertTrue(all(not call.kwargs for call in transport.call_args_list))

    def test_already_reachable_is_idempotent(self):
        def fake(path, token):
            if path.endswith("/git/ref/heads/smoke"):
                return {"object": {"sha": self.smoke}}, None
            if "/compare/" in path:
                return {"status": "ahead", "merge_base_commit": {"sha": self.main}}, None
            return {"id": 1, "allow_merge_commit": True, "allow_auto_merge": True}, None

        transport, fetch = Mock(side_effect=fake), Mock()
        self.assertEqual(publish_forward_sync(transport, "fixture", self.project, Mock(),
                                              3, self.main, 4, fetch=fetch), "merged")
        fetch.assert_not_called()
        self.assertTrue(all(not call.kwargs for call in transport.call_args_list))

    def publication(self, *, move_smoke=False, lose_pr_response=False, existing_tree=None,
                    lose_auto_merge_response=False, refuse_auto_merge=False, fetcher=None,
                    pull_rows=None, reads=None):
        root = "/repos/Owner/repo"
        branch = f"sync-main/{self.main}"
        head, tree = "c" * 40, "d" * 40
        writes = []
        refs = {"main": self.main, "smoke": self.smoke}
        if existing_tree is not None:
            refs[branch] = head
        pull = None
        protection = {"required_status_checks": {"strict": True, "checks": [{"context": "verify", "app_id": 4}]},
                      "enforce_admins": {"enabled": True}}
        def request(path, token, *, body=None):
            nonlocal pull
            self.assertEqual(token, "fixture")
            if reads is not None:
                reads.append(path)
            if body is not None:
                writes.append((path, body))
                if path == root + "/git/commits":
                    if move_smoke:
                        refs["smoke"] = "e" * 40
                    return {"sha": head}, None
                if path == root + "/git/refs":
                    refs[branch] = body["sha"]
                    return {"ref": body["ref"]}, None
                if path == root + "/pulls":
                    def endpoint(ref, sha):
                        return {"ref": ref, "sha": sha, "repo": {"id": 1}}
                    pull = {"number": 7, "node_id": "sync-pr", "state": "open", "draft": False,
                            "user": {"id": 2}, "auto_merge": None, "head": endpoint(branch, head),
                            "base": endpoint("smoke", self.smoke)}
                    if lose_pr_response:
                        raise GitHubRequestError("timeout")
                    return {"number": 7}, None
                if path == "/graphql":
                    if refuse_auto_merge:
                        return {"errors": [{"message": "fixture API error details"}]}, None
                    pull["auto_merge"] = {"enabled_by": {"id": 2}, "merge_method": "merge"}
                    if lose_auto_merge_response:
                        raise GitHubRequestError("http-5xx")
                    return {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"id": "sync-pr"}}}}, None
            if path == root:
                return {"id": 1, "allow_merge_commit": True, "allow_auto_merge": True}, None
            if path.startswith(root + "/git/ref/heads/"):
                ref = path.removeprefix(root + "/git/ref/heads/")
                if ref not in refs:
                    raise GitHubRequestError("http-404")
                return {"object": {"sha": refs[ref]}}, None
            if path.startswith(root + "/compare/"):
                return {"status": "diverged"}, None
            if path == root + "/branches/smoke/protection":
                return protection, None
            if path == root + "/rules/branches/smoke":
                return [], None
            if path == root + "/git/commits/" + head:
                return {"sha": head, "tree": {"sha": tree if existing_tree is None else existing_tree},
                        "parents": [{"sha": self.smoke}, {"sha": self.main}]}, None
            if path.startswith(root + "/pulls?"):
                if pull_rows is not None:
                    return pull_rows, None
                return ([pull] if pull else []), None
            if path == root + "/pulls/7":
                return pull, None
            self.fail(f"unexpected request: {path}")

        def publish(journal=None):
            journal = Mock() if journal is None else journal
            fetch = Mock(wraps=fetcher)
            prepared = {"kind": "sync-ready", "main": self.main, "tree": tree}
            with patch("agf.promotion.forward_sync.prepare_forward_sync", return_value=prepared) as prepare:
                result = publish_forward_sync(request, "fixture", self.project, journal, 3, self.main, 4,
                                              fetch=fetch)
                folder = fetch.call_args.args[0]
                fetch.assert_called_once_with(folder, "Owner/repo", "fixture")
                if fetcher is None:
                    prepare.assert_called_once_with(folder, journal, 1, 3, self.smoke)
            return result
        return publish, writes, root, branch, head, tree

    def test_git_fetch_timeout_uses_the_durable_retry_budget(self):
        for exhausted in (False, True):
            with self.subTest(exhausted=exhausted), tempfile.TemporaryDirectory() as tmp:
                publish, writes, *_ = self.publication(fetcher=fetch_refs)
                project = dict(self.project, project_owner="Owner", project_number=1,
                               selective_request_path="fixture", selective_sync_enabled=True)
                manifest = {"repository_id": 1, "main": "e" * 40, "smoke": self.smoke,
                            "candidate": "c" * 40, "tree": "d" * 40,
                            "sources": [{"issue": 1, "cycle": 7, "pr": 2, "sha": "f" * 40, "method": "merge"}]}
                staged = {"manifest": manifest, "pr": 3, "policy": {"app_id": 4}, "run_id": 12, "job_id": 11}
                path = Path(tmp) / "selective.sqlite"
                journal = SelectiveMergeJournal(path)
                self.assertTrue(journal.reserve(1, 3, manifest))
                self.assertTrue(journal.confirm(1, 3, self.main))
                now, fetches = 100, 0

                def git(args, **_kwargs):
                    nonlocal fetches
                    if "fetch" in args:
                        fetches += 1
                        if exhausted or fetches == 1:
                            raise subprocess.TimeoutExpired(args, 120, stderr=b"private git output")

                def sync(_transport, _token, _project, journal, _pr, _main, _app_id):
                    return publish(journal)

                def run(retry_only=False):
                    return run_prepared_promotion(Mock(), "fixture", project, project_token="fixture",
                                                  journal_path=path, retry_only=retry_only)

                with patch("agf.promotion.executor.read_private_file",
                           return_value=json.dumps(staged).encode()), patch(
                    "agf.promotion.executor.publish_forward_sync", side_effect=sync
                ), patch("agf.promotion.forward_sync.subprocess.run", side_effect=git), patch(
                    "agf.promotion.merge.time", side_effect=lambda: now
                ), patch("agf.promotion.executor.time", side_effect=lambda: now), redirect_stderr(io.StringIO()) as log:
                    self.assertEqual(run(), "forward-sync-retry")
                    self.assertEqual(writes, [])
                    self.assertIn("stage=candidate cause=git-fetch-timeout", log.getvalue())
                    self.assertNotIn("private git output", log.getvalue())
                    now = 159
                    journal = SelectiveMergeJournal(path)
                    self.assertFalse(forward_sync_retry_due(project, journal))
                    self.assertEqual(run(retry_only=True), "forward-sync-retry")
                    self.assertEqual(fetches, 1)
                    if exhausted:
                        for now, expected in ((160, "forward-sync-retry"), (220, "forward-sync-retry"),
                                              (280, "forward-sync-exhausted")):
                            self.assertTrue(forward_sync_retry_due(project, journal))
                            self.assertEqual(run(retry_only=True), expected)
                        self.assertEqual(fetches, 4)
                        self.assertEqual(writes, [])
                    else:
                        now = 160
                        self.assertTrue(forward_sync_retry_due(project, journal))
                        self.assertEqual(run(retry_only=True), "waiting-checks")
                        self.assertEqual(fetches, 2)
                        self.assertEqual(len(writes), 4)
                    self.assertFalse(forward_sync_retry_due(project, journal))

    def test_git_init_timeout_and_nonzero_fetch_still_block(self):
        for operation, error in (("init", subprocess.TimeoutExpired(["git", "init"], 20)),
                                 ("fetch", subprocess.CalledProcessError(128, ["git", "fetch"]))):
            with self.subTest(operation=operation):
                publish, writes, *_ = self.publication(fetcher=fetch_refs)

                def git(args, **_kwargs):
                    if operation in args:
                        raise error

                with patch("agf.promotion.forward_sync.subprocess.run", side_effect=git), redirect_stderr(io.StringIO()) as log:
                    self.assertEqual(publish(), "forward-sync-blocked")
                self.assertEqual(writes, [])
                self.assertIn("stage=candidate cause=local-operation-failed", log.getvalue())

    def test_publishes_expected_commit_ref_pr_and_auto_merge_once(self):
        publish, writes, root, branch, head, tree = self.publication()
        self.assertEqual(publish(), "waiting-checks")
        self.assertEqual(publish(), "waiting-checks")
        self.assertEqual([path for path, _ in writes],
                         [root + "/git/commits", root + "/git/refs", root + "/pulls", "/graphql"])
        self.assertEqual(writes[0][1]["parents"], [self.smoke, self.main])
        self.assertEqual(writes[0][1]["tree"], tree)
        self.assertEqual(writes[1][1], {"ref": "refs/heads/" + branch, "sha": head})
        self.assertEqual({key: writes[2][1][key] for key in ("base", "head", "draft")},
                         {"base": "smoke", "head": branch, "draft": False})
        self.assertEqual(writes[3][1]["variables"], {"id": "sync-pr"})
        self.assertIn("mergeMethod:MERGE", writes[3][1]["query"])

    def test_existing_sync_branch_with_wrong_tree_blocks_publication(self):
        publish, writes, *_ = self.publication(existing_tree="f" * 40)
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(publish(), "forward-sync-blocked")
        self.assertEqual(log.getvalue().strip(),
                         "FLOW attention: forward-sync-blocked stage=sync-branch cause=tree-mismatch")
        self.assertEqual(writes, [])

    def test_smoke_change_prevents_publishing_ref(self):
        publish, writes, root, *_ = self.publication(move_smoke=True)
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(publish(), "forward-sync-blocked")
        self.assertEqual(log.getvalue().strip(),
                         "FLOW attention: forward-sync-blocked stage=sync-branch cause=smoke-sha-changed")
        self.assertEqual([path for path, _ in writes], [root + "/git/commits"])

    def test_auto_merge_refusal_logs_cause_without_api_details(self):
        publish, writes, root, *_ = self.publication(refuse_auto_merge=True)
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(publish(), "forward-sync-blocked")
        self.assertEqual(log.getvalue().strip(),
                         "FLOW attention: forward-sync-blocked stage=auto-merge cause=api-refused")
        self.assertEqual([path for path, _ in writes],
                         [root + "/git/commits", root + "/git/refs", root + "/pulls", "/graphql"])

    def test_recovers_pr_after_lost_create_response(self):
        publish, writes, root, *_ = self.publication(lose_pr_response=True)
        with self.assertRaises(GitHubRequestError) as error:
            publish()
        self.assertEqual(error.exception.category, "timeout")
        self.assertEqual(publish(), "waiting-checks")
        self.assertEqual([path for path, _ in writes],
                         [root + "/git/commits", root + "/git/refs", root + "/pulls", "/graphql"])

    def test_recovers_auto_merge_after_transient_api_failure(self):
        publish, writes, root, *_ = self.publication(lose_auto_merge_response=True)
        with self.assertRaises(GitHubRequestError) as error:
            publish()
        self.assertEqual(error.exception.category, "http-5xx")
        self.assertEqual(publish(), "waiting-checks")
        self.assertEqual([path for path, _ in writes],
                         [root + "/git/commits", root + "/git/refs", root + "/pulls", "/graphql"])

    def pr_row(self, number, state, sha):
        return {"number": number, "state": state, "head": {"ref": f"sync-main/{self.main}", "sha": sha},
                "base": {"ref": "smoke", "sha": self.smoke}}

    def test_existing_sync_branch_with_two_relevant_prs_blocks_as_ambiguous(self):
        head = "c" * 40
        rows = [self.pr_row(41, "open", head), self.pr_row(40, "closed", head)]
        reads = []
        publish, writes, root, *_ = self.publication(existing_tree="d" * 40, pull_rows=rows, reads=reads)
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(publish(), "forward-sync-blocked")
        self.assertEqual(log.getvalue().strip(),
                         "FLOW attention: forward-sync-blocked stage=pull-request cause=ambiguous-pr")
        self.assertEqual(writes, [])
        self.assertNotIn("/graphql", reads)
        self.assertFalse([path for path in reads if path.startswith(root + "/pulls/")])

    def test_full_pr_page_blocks_before_filtering_to_one_relevant_row(self):
        head = "c" * 40
        rows = [self.pr_row(41, "open", head)] + [
            self.pr_row(number, "closed", f"{number:040x}") for number in range(100, 199)]
        self.assertEqual(len(rows), 100)
        self.assertEqual(len([r for r in rows if r["state"] == "open" or r["head"]["sha"] == head]), 1)
        reads = []
        publish, writes, root, *_ = self.publication(existing_tree="d" * 40, pull_rows=rows, reads=reads)
        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(publish(), "forward-sync-blocked")
        self.assertEqual(log.getvalue().strip(),
                         "FLOW attention: forward-sync-blocked stage=pull-request cause=pr-list-incomplete")
        self.assertEqual(writes, [])
        self.assertNotIn("/graphql", reads)
        self.assertFalse([path for path in reads if path.startswith(root + "/pulls/")])
