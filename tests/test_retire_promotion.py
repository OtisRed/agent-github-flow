import json
import unittest
from unittest.mock import patch

from scripts import retire_promotion as retire


class Retention(unittest.TestCase):
    def setUp(self):
        self.sync, bridge, self.main, self.head, base, tree = [s * 40 for s in "abcdef"]
        self.branch = "codex/selective-example"
        self.ref = "refs/heads/" + self.branch
        self.tip = self.head + "\t" + self.ref
        manifest = dict(main=base, tree=tree, repository_id=retire.RID, sources=[{"pr": 1}])

        def pull(target, result, branch, head, author):
            return dict(merged=True, merge_commit_sha=result, user=dict(login=author), commits=1,
                        base=dict(ref=target, repo=dict(id=retire.RID)),
                        head=dict(ref=branch, sha=head, repo=dict(id=retire.RID)))

        def commit(sha, message, *parents):
            return dict(sha=sha, message=message, parents=[dict(sha=p) for p in parents],
                        tree=dict(sha=tree))

        name = "sync-main/" + self.main
        self.rows = {
            "git/commits/" + self.sync: commit(self.sync, "Merge pull request #3 from OtisRed/" + name,
                                               base, bridge),
            "pulls/3": pull("smoke", self.sync, name, bridge, "agent-github-flow[bot]"),
            "git/commits/" + bridge: commit(bridge, "", base, self.main),
            "git/commits/" + self.main: commit(self.main, json.dumps(manifest) + " (#2)\n\nCo-authored-by: AGF", base),
            "pulls/2": pull("main", self.main, self.branch, self.head, "OtisRed"),
            "git/commits/" + self.head: commit(self.head, "", base),
            f"compare/{self.sync}...smoke?per_page=1": dict(merge_base_commit=dict(sha=self.sync)),
            f"compare/{self.main}...main?per_page=1": dict(merge_base_commit=dict(sha=self.main)),
            "branches/" + self.branch: dict(protected=False, commit=dict(sha=self.head)),
            "pulls?state=open&head=OtisRed:" + self.branch: [],
            "pulls?state=open&base=" + self.branch: [],
        }
        self.cmd = self.enterContext(patch.object(retire, "subprocess"))

    def check(self, apply=True):
        return retire.retire(self.sync, apply, self.rows.__getitem__)

    def test_exact_lease_and_retry(self):
        self.cmd.check_output.side_effect = [self.tip, b"", ""]
        self.assertEqual(self.check(), "removed")
        self.assertEqual(self.check(), "absent")
        self.cmd.run.assert_called_once_with(
            ["git", "push", "--force-with-lease=" + self.ref + ":" + self.head, "origin", ":" + self.ref],
            check=True)

    def test_preview_changed_head_protected_and_busy(self):
        self.cmd.check_output.return_value = self.tip
        self.assertEqual(self.check(False), "eligible")
        self.cmd.check_output.return_value = "0" * 40 + "\t" + self.ref
        self.assertEqual(self.check(), "changed")
        self.cmd.check_output.return_value = self.tip
        info = self.rows["branches/" + self.branch]
        info["protected"] = True
        self.assertEqual(self.check(), "protected-or-changed")
        info["protected"] = False
        for key in ("base=", "head=OtisRed:"):
            open_pr = self.rows["pulls?state=open&" + key + self.branch]
            open_pr.append(1)
            self.assertEqual(self.check(), "in-use")
            open_pr.clear()
        self.cmd.run.assert_not_called()

    def test_invalid_evidence(self):
        pr = self.rows["pulls/2"]
        for obj, key, wrong in [
            (pr["head"], "ref", "main"), (pr["head"]["repo"], "id", 1),
            (pr, "merged", False), (pr, "commits", 2),
            (self.rows["pulls/3"]["user"], "login", "someone"),
            (self.rows["git/commits/" + self.head]["tree"], "sha", "0" * 40),
        ]:
            with patch.dict(obj, {key: wrong}):
                self.assertEqual(self.check(), "unverified")
        self.rows[f"compare/{self.sync}...smoke?per_page=1"]["merge_base_commit"]["sha"] = self.head
        self.assertEqual(self.check(), "diverged")
        self.cmd.run.assert_not_called()
