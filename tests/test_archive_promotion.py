import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agf.archive.promotion_evidence import historical_merges, read_archive_promotion
from agf.controller.store import APPLICATION_ID
from agf.promotion.notice import notice_body


class ArchivePromotionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state.sqlite"
        self.project = dict(owner="Owner", repository="repo", repository_id=1, promotion_enabled=True)
        self.main, self.smoke, self.source, self.base, self.tree = (char * 40 for char in "abcde")
        self.pr = dict(number=2, state="closed", merged_at="2026-11-24T01:00:00Z", body="Refs #3",
                       base={"ref": "smoke", "repo": {"id": 1}}, merge_commit_sha=self.source)
        self.closure = {"id": 4, "event": "closed", "created_at": "2026-11-24T02:00:00Z"}
        self.list_path = "pulls?state=all&base=smoke&sort=created&direction=asc&per_page=100&page="
        self.data = {
            "": {"id": 1, "full_name": "Owner/repo"},
            "git/ref/heads/main": {"object": {"sha": self.main}},
            "git/ref/heads/smoke": {"object": {"sha": self.smoke}},
            "issues/3": {"number": 3, "state": "closed", "state_reason": "completed",
                         "created_at": "2026-11-24T00:00:00Z", "closed_at": self.closure["created_at"]},
            "issues/3/events?per_page=100&page=1": [self.closure],
            self.list_path + "1": [self.pr],
            f"compare/{self.source}...{self.smoke}?per_page=1": {"merge_base_commit": {"sha": self.source}},
            f"compare/{self.source}...{self.main}?per_page=1": {"merge_base_commit": {"sha": self.source}},
            f"git/commits/{self.main}": {"sha": self.main, "tree": {"sha": self.tree},
                                         "parents": [{"sha": self.base}]},
        }

    def transport(self, path, _token, *, body=None):
        if path == "/graphql":
            self.assertTrue(body["query"].startswith("query"))
            number = body["variables"]["number"]
            oid = {2: self.source, 7: self.main}[number]
            return {"data": {"repository": {"pullRequest": {
                "number": number, "merged": True, "mergeCommit": {"oid": oid}}}}}, None
        self.assertIsNone(body)
        self.assertTrue(path == "/repos/Owner/repo" or path.startswith("/repos/Owner/repo/"))
        return self.data[path.removeprefix("/repos/Owner/repo").lstrip("/")], None

    def observe(self, status="done", transport=None):
        return read_archive_promotion(3, self.project, self.state, transport or self.transport, "test",
                                      lambda _: status)

    def selective(self, *, cycle=4, sha=None, confirmed=True):
        self.project["promotion_mode"] = "selective"
        source = dict(issue=3, cycle=cycle, pr=2, sha=sha or self.source, method="merge")
        manifest = dict(repository_id=1, main=self.base, smoke=self.smoke, candidate="f" * 40,
                        tree=self.tree, sources=[source])
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute(f"pragma application_id={APPLICATION_ID}")
            db.execute("create table attempt (repo, pr, manifest, result)")
            db.execute("insert into attempt values (1, 5, ?, ?)",
                       (json.dumps(manifest), self.main if confirmed else None))

    def test_prefix_requires_every_current_source_in_main(self):
        self.assertEqual(self.observe()["source_prs"], [{"pr": 2, "sha": self.source}])
        more = "7" * 40
        self.data[self.list_path + "1"].append(dict(self.pr, number=6, merge_commit_sha=more))
        self.data[f"compare/{more}...{self.smoke}?per_page=1"] = {"merge_base_commit": {"sha": more}}
        self.data[f"compare/{more}...{self.main}?per_page=1"] = {"merge_base_commit": {"sha": self.base}}
        self.assertEqual(self.observe()["reason"], "source-not-on-main")

    def test_two_sources_at_the_same_merge_are_ambiguous(self):
        self.data[self.list_path + "1"].append(dict(self.pr, number=6))
        self.assertEqual(self.observe()["reason"], "ambiguous-source-merge")

    def test_prefix_resolves_missing_rest_merge_commit(self):
        self.pr["merge_commit_sha"] = None
        self.assertEqual(self.observe()["kind"], "confirmed")

    def test_selective_matches_current_cycle_and_source_without_source_on_main(self):
        self.selective()
        del self.data[f"compare/{self.source}...{self.main}?per_page=1"]
        result = self.observe()
        self.assertEqual((result["kind"], result["promotion_pr"], result["squash"]),
                         ("confirmed", 5, self.main))

    def test_archive_requires_a_trusted_notice_only_for_new_selective_merges(self):
        self.selective()
        self.project.update(promotion_notice_since="2026-11-25T00:00:00Z", admission_sync_bot_id=7)
        promoted = {"number": 5, "merged": True, "merged_at": "2026-11-24T23:59:59Z",
                    "base": {"ref": "main", "repo": {"id": 1}}}
        self.data["pulls/5"] = promoted
        self.assertEqual(self.cleanup("code")["kind"], "confirmed")
        promoted["merged_at"] = self.project["promotion_notice_since"]
        self.assertEqual(self.cleanup("code")["reason"], "promotion-notice-missing")
        args = (3, self.project, self.state, self.transport, "test", lambda _: "done")
        notice = {"body": notice_body("Owner", "repo", 4, 5, self.main), "user": {"type": "Bot", "id": 8}}
        self.data["issues/3/comments?per_page=100&page=1"].append(notice)
        self.assertEqual(read_archive_promotion(*args, with_cleanup=True)["reason"], "promotion-notice-missing")
        notice["user"]["id"] = 7
        self.assertEqual(read_archive_promotion(*args, with_cleanup=True)["kind"], "confirmed")

    def test_selective_blocks_pending_or_missing_history(self):
        self.selective(confirmed=False)
        self.assertEqual(self.observe()["reason"], "promotion-not-confirmed")
        self.state.unlink()
        self.assertEqual(self.observe()["reason"], "evidence-unavailable")

    def test_selective_blocks_history_from_old_closed_cycle(self):
        self.selective(cycle=8)
        self.assertEqual(self.observe()["reason"], "promotion-not-confirmed")

    def historical(self, cycle=8):
        self.selective(cycle=cycle, confirmed=False)
        self.project["archive_historical_merges"] = [
            dict(issue=3, cycle=4, source_pr=2, promotion_pr=7, merge=self.main)]
        head = "7" * 40
        self.data["pulls/7"] = dict(number=7, merged=True, merge_commit_sha=self.main,
                                    merged_at="2026-11-24T03:00:00Z",
                                    base=dict(ref="main", sha=self.base, repo=dict(id=1)),
                                    head=dict(sha=head, repo=dict(id=1)))
        for commit, parents in [(self.main, [self.base, head]), (head, [self.base, self.source]),
                                (self.source, [])]:
            self.data["git/commits/" + commit] = dict(sha=commit, tree=dict(sha=self.tree),
                                                      parents=[dict(sha=x) for x in parents])

    def test_historical_bridge_requires_cleanup_and_applicable_notice(self):
        self.historical()
        self.assertEqual(self.cleanup("code")["promotion"], "historical-merge")
        self.assertEqual(self.cleanup("no-code")["reason"], "cleanup-scope-mismatch")
        self.project.update(promotion_notice_since="2026-11-24T00:00:00Z", admission_sync_bot_id=7)
        self.assertEqual(self.cleanup("code")["reason"], "promotion-notice-missing")

    def test_historical_app_resolves_missing_rest_merge(self):
        self.historical()
        del self.data["pulls/7"]["merge_commit_sha"]
        self.assertEqual(self.cleanup("code")["merge"], self.main)

    def test_historical_cannot_override_pending_ledger(self):
        self.historical(cycle=4)
        self.assertEqual(self.observe()["reason"], "promotion-not-confirmed")

    def test_historical_requires_current_cycle_and_exact_source(self):
        self.historical()
        pin = self.project["archive_historical_merges"][0]
        pin["source_pr"] = 9
        self.assertEqual(self.observe()["reason"], "source-set-changed")
        pin["cycle"] = 6
        self.assertEqual(self.observe()["reason"], "promotion-not-confirmed")

    def test_historical_rejects_wrong_tree_parent_or_repo(self):
        self.historical()
        source = self.data["git/commits/" + self.source]
        source["tree"]["sha"] = self.base
        self.assertEqual(self.observe()["reason"], "historical-tree-mismatch")
        source["tree"]["sha"] = self.tree
        self.data["git/commits/" + "7"*40]["parents"].reverse()
        self.assertEqual(self.observe()["reason"], "historical-commit-mismatch")
        self.data["pulls/7"]["head"]["repo"]["id"] = 99
        self.assertEqual(self.observe()["reason"], "historical-pr-mismatch")

    def test_historical_requires_reachable_merge(self):
        self.historical()
        pin = self.project["archive_historical_merges"][0]
        pin["merge"] = self.data["pulls/7"]["merge_commit_sha"] = "9" * 40
        self.data[f"compare/{pin['merge']}...{self.main}?per_page=1"] = {"merge_base_commit": {"sha": self.base}}
        self.assertEqual(self.observe()["reason"], "historical-merge-not-on-main")

    def test_historical_configuration_rejects_duplicate_and_invalid_ids(self):
        self.historical()
        pins = self.project["archive_historical_merges"]
        pins.append(dict(pins[0]))
        with self.assertRaises(ValueError):
            historical_merges(self.project)
        pins.pop()
        pins[0]["issue"] = True
        with self.assertRaises(ValueError):
            historical_merges(self.project)

    def legacy_prefix(self):
        self.selective(cycle=8)
        tip = "8" * 40
        self.project["archive_legacy_prefix_tip"] = tip
        self.data[f"compare/{tip}...{self.main}?per_page=1"] = {"merge_base_commit": {"sha": tip}}
        self.data[f"compare/{self.source}...{tip}?per_page=1"] = {"merge_base_commit": {"sha": self.source}}
        return tip

    def test_legacy_prefix_requires_all_sources_at_the_pinned_tip(self):
        tip = self.legacy_prefix()
        result = self.observe()
        self.assertEqual((result["promotion"], result["legacy_prefix_tip"]), ("legacy-prefix", tip))
        self.data[f"compare/{self.source}...{tip}?per_page=1"]["merge_base_commit"]["sha"] = self.base
        self.assertEqual(self.observe()["reason"], "promotion-not-confirmed")

    def test_legacy_prefix_tip_must_still_be_on_main(self):
        tip = self.legacy_prefix()
        self.data[f"compare/{tip}...{self.main}?per_page=1"]["merge_base_commit"]["sha"] = self.base
        self.assertEqual(self.observe()["reason"], "legacy-prefix-not-on-main")

    def test_legacy_prefix_cannot_override_a_current_pending_receipt(self):
        self.selective(confirmed=False)
        self.project["archive_legacy_prefix_tip"] = self.main
        self.assertEqual(self.observe()["reason"], "promotion-not-confirmed")

    def test_selective_blocks_incomplete_or_different_source_set(self):
        self.selective(sha="9" * 40)
        self.assertEqual(self.observe()["reason"], "source-set-changed")

    def test_open_or_missing_source_blocks(self):
        self.pr["state"] = "open"
        self.assertEqual(self.observe()["reason"], "open-source-pr")
        self.data[self.list_path + "1"] = []
        self.assertEqual(self.observe()["reason"], "no-source-pr")

    def test_missing_done_and_changed_cycle_block(self):
        self.assertEqual(self.observe(status="smoke")["reason"], "issue-not-completed")

        def transport(path, token, *, body=None):
            result = self.transport(path, token, body=body)
            if f"/compare/{self.source}...{self.main}" in path:
                self.closure["id"] = 8
            return result

        self.assertEqual(self.observe(transport=transport)["reason"], "observation-changed")


    def cleanup(self, scope):
        self.project["trusted_author_ids"] = [7]
        self.data["issues/3/comments?per_page=100&page=1"] = [
            {"id": 14, "user": {"id": 7, "type": "User"},
             "created_at": "2026-11-24T03:00:00Z", "updated_at": "2026-11-24T03:00:00Z",
             "body": f"[ARCHIVE-CLEANUP]\nCycle: 4\nScope: {scope}\nWorktrees: not-created"
                     "\nBranches: not-created\nTemporary: not-created\nEnvironment: not-created"}
        ]
        return read_archive_promotion(3, self.project, self.state, self.transport, "test", lambda _: "done",
                                      with_cleanup=True)

    def test_two_proofs_are_bound_to_same_issue_cycle(self):
        result = self.cleanup("code")
        self.assertEqual((result["kind"], result["cycle"], result["cleanup"]["comment_id"]), ("confirmed", 4, 14))
        self.data[f"compare/{self.source}...{self.main}?per_page=1"] = {"merge_base_commit": {"sha": self.base}}
        self.assertEqual(self.cleanup("code")["reason"], "source-not-on-main")

    def test_worktree_recipient_must_be_an_issue_in_the_same_repository(self):
        self.cleanup("code")
        comment = self.data["issues/3/comments?per_page=100&page=1"][0]
        comment["body"] = comment["body"].replace("Worktrees: not-created", "Worktrees: transferred #8")
        self.data["issues/8"] = {"number": 8}
        args = (3, self.project, self.state, self.transport, "test", lambda _: "done")
        self.assertEqual(read_archive_promotion(*args, with_cleanup=True)["kind"], "confirmed")
        self.data["issues/8"]["pull_request"] = {}
        self.assertEqual(read_archive_promotion(*args, with_cleanup=True)["reason"], "invalid-worktree-recipient")

    def test_explicit_no_code_can_confirm_only_without_sources(self):
        self.assertEqual(self.cleanup("no-code")["reason"], "cleanup-scope-mismatch")
        self.data[self.list_path + "1"] = []
        self.assertEqual(self.cleanup("no-code")["promotion"], "not-applicable")

    def test_cancelled_issue_can_archive_with_explicit_no_code_evidence(self):
        self.data["issues/3"]["state_reason"] = "not_planned"
        self.data[self.list_path + "1"] = []
        self.assertEqual(self.cleanup("no-code")["promotion"], "not-applicable")
        self.assertEqual(self.observe()["reason"], "issue-not-completed")

    def test_existing_selective_receipt_prevents_no_code_confirmation(self):
        self.selective()
        self.data[self.list_path + "1"] = []
        self.assertEqual(self.cleanup("no-code")["reason"], "source-set-changed")

    def test_without_cleanup_does_not_scan_promotion_inventory(self):
        self.project["trusted_author_ids"] = [7]
        self.data["issues/3/comments?per_page=100&page=1"] = []

        def no_promotion_inventory(path, token, *, body=None):
            self.assertNotIn("/pulls?", path)
            return self.transport(path, token, body=body)

        result = read_archive_promotion(3, self.project, self.state, no_promotion_inventory, "test",
                                        lambda _: "done", with_cleanup=True)
        self.assertEqual(result["reason"], "cleanup-missing")

    def test_cleanup_revoked_during_promotion_read_blocks(self):
        self.assertEqual(self.cleanup("code")["kind"], "confirmed")

        def revoke_cleanup(path, token, *, body=None):
            if f"/compare/{self.source}...{self.main}" in path:
                self.data["issues/3/comments?per_page=100&page=1"].clear()
            return self.transport(path, token, body=body)

        result = read_archive_promotion(3, self.project, self.state, revoke_cleanup, "test",
                                        lambda _: "done", with_cleanup=True)
        self.assertEqual(result["reason"], "cleanup-changed")

    def test_archive_evidence_rejects_different_close_timestamp(self):
        result = read_archive_promotion(3, self.project, self.state, self.transport, "test",
                                        lambda _: "done", with_cleanup=True,
                                        expected_closed_at="2026-11-24T01:00:00Z")
        self.assertEqual(result["reason"], "closure-cycle-changed")
