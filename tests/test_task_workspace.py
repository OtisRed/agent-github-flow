import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/github-flow/scripts/task.py"


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.git("commit", "--allow-empty", "-m", "base")
        self.git("branch", "smoke")
        self.git("init", "--bare", "../remote")
        self.git("remote", "add", "origin", str(self.root.parent / "remote"))
        self.git("push", "origin", "main", "smoke")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True,
                                       stderr=subprocess.STDOUT).strip()

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def test_isolated(self):
        self.cli("start", "42")
        self.cli("start", "quickfix-two")
        self.cli("start", "42", ok=False)
        self.cli("start", "../bad", ok=False)
        scratch = self.root / ".tmp/42/example"
        scratch.write_text("test")
        self.cli("register", "42", "--pr", "47", "--disposable", "example")
        self.cli("register", "42", "--pr", "48", ok=False)
        self.cli("register", "quickfix-two", "--issue", "77")
        record = json.loads((self.root / ".worktrees/42.json").read_text())
        self.assertEqual(record["pr"], 47)
        self.assertEqual(record["base"], self.git("rev-parse", "origin/smoke"))
        self.assertTrue((self.root / ".worktrees/42/.git").exists())
        self.assertIn("example", record["files"])
        self.assertFalse(self.git("status", "--porcelain"))

    def test_ahead(self):
        self.git("commit", "--allow-empty", "-m", "local")
        self.cli("start", "42", ok=False)
        self.assertFalse((self.root / ".worktrees/42").exists())
