import importlib.util
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/github-flow/scripts"
spec = importlib.util.spec_from_file_location("delivery_inventory", SCRIPTS / "delivery_inventory.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
spec = importlib.util.spec_from_file_location("controller_inventory", SCRIPTS / "controller_inventory.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "mikrus",
       "sudo", "-n", "-u", "agent-flow", "python3", "-"]
RECEIPT = {"latest": "succeeded", "last_success": "s1", "requested": "s1"}


def project(name, rid, ledger):
    return {"repository": "o/" + name, "repository_id": rid, "pr_flow": True, "admission": True,
            "promotion": True, "targets": ["smoke", "main"], "ledger": ledger}


def graphql(rid):
    commit = lambda oid: {"target": {"oid": oid}}
    return {"data": {"repository": {"databaseId": rid, "smoke": commit("s1"), "main": commit("m2"),
                                    "defaultBranchRef": {"name": "main", "target": {
                                        "oid": "m2", "tree": {"oid": "t%d" % rid}}}}}}


TREE = [{"type": "blob", "path": ".github/ISSUE_TEMPLATE/bug.yml"},
        {"type": "blob", "path": ".github/ISSUE_TEMPLATE/config.yml"},
        {"type": "tree", "path": ".github/ISSUE_TEMPLATE"},
        {"type": "blob", "path": "README.md"}]


def done(args, payload, code=0):
    return subprocess.CompletedProcess(args, code, json.dumps(payload), "")


class Main(unittest.TestCase):
    def test_full_truncated_and_unavailable_ledger(self):
        projects = [project("full", 1, {"smoke": RECEIPT, "main": RECEIPT}),
                    project("cut", 2, {}),
                    project("dark", 3, None)]
        replies = {"t1": {"truncated": False, "tree": TREE},
                   "t2": {"truncated": True, "tree": TREE},
                   "t3": {"truncated": False, "tree": []}}

        def run(args, **kwargs):
            if args[0] == "ssh":
                return done(args, projects)
            if args[2] == "graphql":
                return done(args, graphql({"name=full": 1, "name=cut": 2, "name=dark": 3}[args[-1]]))
            return done(args, replies[args[2].split("/")[-1].split("?")[0]])

        out = io.StringIO()
        with patch.object(d.subprocess, "run", side_effect=run) as call, redirect_stdout(out):
            d.main()

        self.assertEqual(call.call_count, 7)
        first = call.call_args_list[0]
        self.assertEqual(first.args[0], SSH)
        self.assertEqual(first.kwargs["input"], (SCRIPTS / "controller_inventory.py").read_text(encoding="utf-8"))
        for i, name in enumerate(("full", "cut", "dark")):
            gql, tree = call.call_args_list[1 + 2 * i:3 + 2 * i]
            self.assertEqual(gql.args[0], ["gh", "api", "graphql", "-f", "query=" + d.QUERY,
                                           "-f", "owner=o", "-f", "name=" + name])
            self.assertEqual(tree.args[0], ["gh", "api", "repos/o/%s/git/trees/t%d?recursive=1" % (name, i + 1)])
            self.assertIsNone(gql.kwargs["input"])
            self.assertIsNone(tree.kwargs["input"])

        full, cut, dark = json.loads(out.getvalue())["projects"]
        self.assertEqual(full["issue_templates_on_default"], [".github/ISSUE_TEMPLATE/bug.yml"])
        self.assertEqual({k: v["state"] for k, v in full["deployment"].items()},
                         {"smoke": "recorded-success-at-head", "main": "head-without-confirmation"})
        self.assertIsNone(cut["issue_templates_on_default"])
        self.assertEqual(dark["issue_templates_on_default"], [])
        self.assertEqual({k: v["state"] for k, v in dark["deployment"].items()},
                         {"smoke": "ledger-unavailable", "main": "ledger-unavailable"})
        for p in (cut, dark):
            self.assertEqual({k: v["head"] for k, v in p["deployment"].items()}, {"smoke": "s1", "main": "m2"})

    def test_unavailable_controller_stops_before_github(self):
        with patch.object(d.subprocess, "run", return_value=done(SSH, None, 255)) as call, \
                redirect_stdout(io.StringIO()) as out:
            self.assertRaises(ValueError, d.main)
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0], SSH)
        self.assertEqual(out.getvalue(), "")


class Ledger(unittest.TestCase):
    def test_retained_receipts_and_unresolved_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite"
            registered = dict(owner="owner", repository="repo", repository_id=42, project_owner="owner",
                              project_number=1, deployment_enabled=True)
            config = dict(projects=[registered], deployment_state_path=str(path))
            self.assertIsNone(c.inventory(config)[0]["ledger"])
            self.assertFalse(path.exists())
            db = sqlite3.connect(path)
            db.execute("pragma application_id=0x41474450")
            db.execute("pragma user_version=1")
            db.execute("create table deployment(sequence integer,repository_id integer,request text,status text)")
            for seq, sha, status in [(1, "a", "succeeded"), (2, "b", "unknown")]:
                db.execute("insert into deployment values(?,42,?,?)",
                           (seq, json.dumps(dict(target="main", commit=sha)), status))
            db.commit()
            db.close()
            entry = c.inventory(config)[0]["ledger"]["main"]
        self.assertEqual((entry["last_success"], entry["requested"]), ("a", "b"))
        self.assertEqual(d.assess(True, entry, "a")["state"], "latest-unknown")
        self.assertEqual(d.assess(True, {}, "a")["state"], "no-recorded-success")
        self.assertEqual(d.assess(True, RECEIPT, None)["state"], "branch-unverified")
        self.assertEqual(d.assess(False, RECEIPT, "s1")["state"], "outside-central-deployment")


if __name__ == "__main__":
    unittest.main()
