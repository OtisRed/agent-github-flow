import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import DEFAULT, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mvp_errors import GitHubRequestError
from promotion_notice import notice_body, publish_promotion_notices
from selective_promotion_executor import forward_sync_retry_due, notice_retry_due, run_prepared_promotion
from selective_promotion_merge import SelectiveMergeJournal


class PromotionNoticeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name, "state.sqlite")
        self.project = {"repository_id": 1, "owner": "Owner", "repository": "repo",
                        "promotion_notice_since": "2026-11-26T03:00:00Z", "admission_sync_bot_id": 7}
        self.manifest = {"repository_id": 1, "main": "b" * 40, "smoke": "c" * 40,
                         "candidate": "d" * 40, "tree": "e" * 40,
                         "sources": [{"issue": 3, "cycle": 4, "pr": 2, "sha": "f" * 40, "method": "merge"},
                                     {"issue": 3, "cycle": 4, "pr": 6, "sha": "1" * 40, "method": "merge"}]}
        self.comments = []
        self.posts = 0
        self.closure = 4
        self.squash = "a" * 40
        self.merged_at = "2026-11-26T03:00:00Z"
        self.failure = None
        journal = SelectiveMergeJournal(self.db)
        self.assertTrue(journal.reserve(1, 5, self.manifest))
        self.assertTrue(journal.confirm(1, 5, self.squash))

    def transport(self, path, token, *, body=None):
        if path == "/graphql":
            return {"data": {"repository": {"pullRequest": {"number": 5, "merged": True,
                     "mergeCommit": {"oid": self.squash}}}}}, None
        suffix = path.removeprefix("/repos/Owner/repo/")
        if suffix == "pulls/5":
            return {"number": 5, "merged": True, "merged_at": self.merged_at,
                    "base": {"ref": "main", "repo": {"id": 1}}}, None
        if suffix == "git/ref/heads/main":
            return {"object": {"sha": self.squash}}, None
        if suffix == "issues/3":
            return {"number": 3, "node_id": "issue-fixture", "state": "closed", "state_reason": "completed",
                    "created_at": "2026-11-24T00:00:00Z", "closed_at": "2026-11-25T00:00:00Z"}, None
        if suffix.startswith("issues/3/events?"):
            return [{"id": self.closure, "event": "closed", "created_at": "2026-11-25T00:00:00Z"}], None
        if suffix.startswith("issues/3/comments?"):
            return list(self.comments), None
        if suffix == "issues/3/comments":
            self.posts += 1
            if self.failure != "lost-without-comment":
                self.comments.append({"body": body["body"], "user": {"type": "Bot", "id": 7}})
            if self.failure:
                raise GitHubRequestError("timeout")
            return self.comments[-1], None
        raise AssertionError(path)

    def publish(self):
        return publish_promotion_notices(self.transport, "fixture", self.project, SelectiveMergeJournal(self.db),
                                         self.manifest, 5, self.squash, lambda _: "done")

    def test_lost_response_and_restart_recover_without_duplicate(self):
        self.failure = "lost-after-post"
        self.assertFalse(self.publish())
        self.assertTrue(self.publish())
        self.assertTrue(self.publish())
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.comments[0]["body"], notice_body("Owner", "repo", 4, 5, self.squash))

    def test_absence_after_uncertain_send_does_not_authorize_retry(self):
        self.failure = "lost-without-comment"
        self.assertFalse(self.publish())
        self.assertFalse(self.publish())
        self.assertEqual(self.posts, 1)

    def test_old_promotion_and_reclosed_issue_do_not_create_notice(self):
        self.merged_at = "2026-11-26T02:59:59Z"
        self.assertTrue(self.publish())
        self.merged_at = self.project["promotion_notice_since"]
        self.closure = 8
        self.assertTrue(self.publish())
        self.assertEqual(self.posts, 0)

    def notice_executor(self, *, sync=False):
        project = dict(self.project, project_owner="Owner", project_number=1,
                       selective_request_path="fixture", selective_sync_enabled=sync)
        staged = {"manifest": self.manifest, "pr": 5, "policy": {"app_id": 9}, "run_id": 12, "job_id": 11}
        return project, json.dumps(staged).encode()

    def test_confirmed_squash_and_pending_notice_survive_restart_together(self):
        journal = SelectiveMergeJournal(self.db, queue_notices=True)
        self.assertTrue(journal.reserve(1, 8, dict(self.manifest, sources=[])))
        self.assertIsNone(journal.due_notice_retry(1))
        self.assertTrue(journal.confirm(1, 8, self.squash))
        restarted = SelectiveMergeJournal(self.db)
        self.assertEqual(restarted.due_notice_retry(1), 8)
        self.assertEqual(restarted.read(1, 8)[1], self.squash)

    def test_notice_retries_after_sync_and_after_staged_request_is_removed(self):
        project, staged = self.notice_executor(sync=True)
        now = 100

        def transport(path, token, *, body=None):
            if path.endswith("/pulls/5") and now < 200:
                raise GitHubRequestError("http-5xx")
            return self.transport(path, token, body=body)

        def run(*, retry_only=False):
            return run_prepared_promotion(transport, "fixture", project, project_token="fixture",
                                          journal_path=self.db, notice_token=lambda: "fixture",
                                          retry_only=retry_only)

        with patch("selective_promotion_executor.read_private_file", return_value=staged) as staged_file, patch(
            "selective_promotion_executor.verify_and_squash", return_value="merged"
        ) as merge, patch("selective_promotion_executor.GitHub.active_project_status", return_value="done"), patch(
            "selective_promotion_executor.publish_forward_sync",
            side_effect=[GitHubRequestError("http-5xx"), "merged"]
        ) as sync, patch("selective_promotion_merge.time", side_effect=lambda: now), patch(
            "selective_promotion_executor.time", side_effect=lambda: now
        ):
            self.assertEqual(run(), "forward-sync-retry")
            journal = SelectiveMergeJournal(self.db)
            self.assertFalse(notice_retry_due(project, journal))
            now = 160
            self.assertTrue(notice_retry_due(project, journal))
            self.assertEqual(run(retry_only=True), "notice-retry")
            self.assertEqual(self.posts, 0)
            self.assertTrue(forward_sync_retry_due(project, journal))
            now = 161
            self.assertEqual(run(retry_only=True), "merged")
            self.assertEqual(self.posts, 0)
            staged_file.side_effect = FileNotFoundError
            now = 220
            journal = SelectiveMergeJournal(self.db)
            self.assertTrue(notice_retry_due(project, journal))
            self.assertEqual(run(retry_only=True), "notice-complete")
            self.assertEqual(run(retry_only=True), "idle")
            self.assertFalse(notice_retry_due(project, journal))
            self.assertEqual(self.posts, 1)
            self.assertEqual(len(self.comments), 1)
            self.assertEqual(sync.call_count, 2)
            merge.assert_called_once()

    def test_notice_publisher_exception_allows_sync_and_retries_after_restart(self):
        project, staged = self.notice_executor(sync=True)
        now = 100

        def run(*, retry_only=False):
            return run_prepared_promotion(self.transport, "fixture", project, project_token="fixture",
                                          journal_path=self.db, notice_token=lambda: "fixture",
                                          retry_only=retry_only)

        with patch("selective_promotion_executor.read_private_file", return_value=staged) as staged_file, patch(
            "selective_promotion_executor.verify_and_squash", return_value="merged"
        ) as merge, patch("selective_promotion_executor.GitHub.active_project_status", return_value="done"), patch(
            "selective_promotion_executor.publish_forward_sync", return_value="merged"
        ) as sync, patch(
            "selective_promotion_executor.publish_promotion_notices", wraps=publish_promotion_notices,
            side_effect=[GitHubRequestError("http-5xx"), DEFAULT],
        ) as publish, patch("selective_promotion_merge.time", side_effect=lambda: now):
            self.assertEqual(run(), "notice-retry")
            publish.assert_called_once()
            sync.assert_called_once()
            self.assertEqual(sync.call_args.args[-3:], (5, self.squash, 9))
            self.assertEqual(self.posts, 0)

            staged_file.side_effect = FileNotFoundError
            restarted = SelectiveMergeJournal(self.db, require_existing=True)
            self.assertEqual(restarted.read(1, 5)[1], self.squash)
            now = 159
            self.assertFalse(notice_retry_due(project, restarted))
            self.assertEqual(run(retry_only=True), "idle")
            now = 160
            self.assertTrue(notice_retry_due(project, restarted))
            self.assertEqual(run(retry_only=True), "notice-complete")
            self.assertFalse(notice_retry_due(project, restarted))
            self.assertEqual(run(retry_only=True), "idle")

        self.assertEqual(publish.call_count, 2)
        merge.assert_called_once()
        sync.assert_called_once()
        self.assertEqual(self.posts, 1)
        self.assertEqual([comment["body"] for comment in self.comments],
                         [notice_body("Owner", "repo", 4, 5, self.squash)])

    def test_uncertain_notice_is_read_only_on_every_retry_until_exhausted(self):
        project, staged = self.notice_executor()
        self.failure = "lost-without-comment"
        now = 100
        def run(*, retry_only=False):
            return run_prepared_promotion(self.transport, "fixture", project, project_token="fixture",
                                          journal_path=self.db, notice_token=lambda: "fixture",
                                          retry_only=retry_only)

        with patch("selective_promotion_executor.read_private_file", return_value=staged), patch(
            "selective_promotion_executor.verify_and_squash", return_value="merged"
        ), patch("selective_promotion_executor.GitHub.active_project_status", return_value="done"), patch(
            "selective_promotion_merge.time", side_effect=lambda: now
        ):
            self.assertEqual(run(), "notice-retry")
            for now, expected in ((160, "notice-retry"), (220, "notice-retry"), (280, "notice-exhausted")):
                self.assertEqual(run(retry_only=True), expected)
                self.assertEqual(self.posts, 1)
            now = 1000
            journal = SelectiveMergeJournal(self.db)
            self.assertFalse(notice_retry_due(project, journal))
            self.assertEqual(run(), "notice-exhausted")
            self.assertEqual(self.posts, 1)
            self.assertEqual(self.comments, [])

    def test_conflicting_notice_from_same_app_blocks_a_second_comment(self):
        self.comments.append({"body": notice_body("Owner", "repo", 4, 5, "b" * 40),
                              "user": {"id": 7, "type": "Bot"}})
        self.assertFalse(self.publish())
        self.assertEqual(self.posts, 0)
