import contextlib
import importlib.util
import os
from types import SimpleNamespace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/github-flow/scripts/task.py"


class PostgreSQLReleaseGrantReader(unittest.TestCase):
    def test_release_entrypoint_uses_the_deployed_git_sha_format(self):
        import io
        from unittest.mock import Mock, patch

        spec = importlib.util.spec_from_file_location("release_grants", SCRIPT)
        task = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(task)
        with patch.object(task.subprocess, "check_output", return_value="[]") as ssh:
            self.assertEqual(task.ready_snapshot(), {})
        program = compile(ssh.call_args.kwargs["input"], "<remote grant reader>", "exec")

        def run(entry, *, resolved=None):
            profile = "/etc/agent-github-flow-mvp/postgres-release.json"
            config = "/etc/agent-github-flow-mvp/config.json"
            argv = ["python3", entry, "run", config, "--postgres-release-profile", profile]
            proc = io.BytesIO(("\0".join(argv) + "\0").encode())
            db = Mock()
            db.execute.return_value.fetchone.return_value = (1,)

            def command(args, *, timeout):
                if args[0] == "/usr/bin/systemctl":
                    return b"42\n"
                self.assertEqual(args[4:9], [entry, "workspace-ready-postgres-release", config,
                                             "--postgres-release-profile", profile])
                return json.dumps([[task.SECOSYSTEM_NEXT_ID, 41, 141]]).encode()

            modules = {
                "os": SimpleNamespace(stat=lambda _: SimpleNamespace(st_uid=0, st_mode=0o644),
                                      path=SimpleNamespace(realpath=lambda value: resolved or value)),
                "sqlite3": SimpleNamespace(connect=lambda *args, **kwargs: db),
                "subprocess": SimpleNamespace(check_output=command),
            }
            stdout = io.StringIO()
            with patch.dict(sys.modules, modules), contextlib.redirect_stdout(stdout):
                exec(program, {"open": lambda *args: proc})
            return task.split_snapshot(json.loads(stdout.getvalue()))

        prefix = "/opt/agent-github-flow-mvp/releases/main-"
        suffix = "/src/mvp_service.py"
        entry = prefix + "a" * 40 + suffix
        self.assertEqual(run(entry), {task.SECOSYSTEM_NEXT_ID: {41: 141}})
        with self.assertRaises(ValueError):
            run(prefix + "a" * 64 + suffix)
        with self.assertRaises(ValueError):
            run("/tmp/main-" + "a" * 40 + suffix)
        with self.assertRaisesRegex(RuntimeError, "Untrusted entrypoint"):
            run(entry, resolved="/tmp/mvp_service.py")


class CleanupGuards(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("guards", SCRIPT)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        root = SCRIPT.parents[3] / ".tmp"
        root.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "scratch"
        self.path.write_bytes(b"synthetic")
        self.digest = self.m.inventory(self.path.parent)[self.path.name]

    def test_contention(self):
        from unittest.mock import patch
        m = self.m
        task = SimpleNamespace(record=self.path)
        with m.exclusive(task), patch.object(m.time, "sleep") as pause:
            with self.assertRaisesRegex(ValueError, "repository busy"):
                with m.exclusive(task, delays=(1, 2)):
                    self.fail("overlap")
            self.assertEqual(pause.call_count, 2)
        with patch.object(m, "lock_once", side_effect=[BlockingIOError(11, "busy"), None]) as lock:
            with self.assertRaises(PermissionError):
                with m.exclusive(task, delays=(0,)):
                    raise PermissionError("operation")
            self.assertEqual(lock.call_count, 2)

    def test_hardlink(self):
        self.path.with_suffix(".alias").hardlink_to(self.path)
        with self.assertRaises(ValueError):
            self.m.remove_scratch(self.path, self.digest)
        self.assertTrue(self.path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows disposition")
    def test_readonly(self):
        self.path.chmod(0o444)
        try:
            with self.assertRaisesRegex(ValueError, "changed scratch"):
                self.m.remove_scratch(self.path, "0" * 64)
            with self.path.open("rb"), self.assertRaises(PermissionError):
                self.m.remove_scratch(self.path, self.digest)
            self.assertFalse(self.path.stat().st_mode & 0o200)
            self.m.remove_scratch(self.path, self.digest)
            self.assertFalse(self.path.exists())
        finally:
            if self.path.exists():
                self.path.chmod(0o600)


class Workspace(unittest.TestCase):
    def setUp(self):
        scratch = SCRIPT.parents[3] / ".tmp"
        scratch.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=scratch)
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

    def test_project_plan_and_repeat(self):
        slug = "example/repo"
        self.git("remote", "set-url", "origin", "https://github.com/" + slug + ".git")
        unchanged = self.root / "work.txt"
        unchanged.write_text("keep")
        before = self.git("worktree", "list", "--porcelain")
        self.cli("project", "example/other", "--apply", ok=False)
        plan = json.loads(self.cli("project", slug))
        self.assertEqual(plan["pending"], [".tmp", ".worktrees"])
        self.assertFalse((self.root / ".tmp").exists())
        self.assertEqual(self.git("status", "--porcelain"), "?? work.txt")
        self.assertEqual(json.loads(self.cli("project", slug, "--apply"))["pending"], [])
        exclude = self.root / ".git/info/exclude"
        after = exclude.read_bytes()
        self.cli("project", slug, "--apply")
        self.assertEqual(exclude.read_bytes(), after)
        self.assertEqual(unchanged.read_text(), "keep")
        self.assertEqual(before, self.git("worktree", "list", "--porcelain"))

    def test_project_vsone_registration(self):
        slug = "OtisRed/VSonenote-plugin"
        self.git("remote", "set-url", "origin", "https://github.com/" + slug + ".git")
        self.git("worktree", "add", "--detach", "../VSone-3943", "HEAD")
        marker = self.root.parent / "VSone-3943" / "legacy"
        marker.write_text("keep")
        before = self.git("worktree", "list", "--porcelain")
        args = ("project", slug, "--prepare-agf")
        plan = json.loads(self.cli(*args))
        self.assertEqual(plan["route"], "task")
        self.assertEqual(plan["pending"], [".tmp", ".worktrees"])
        self.assertFalse((self.root / ".tmp").exists())
        applied = json.loads(self.cli(*args, "--apply"))
        self.assertEqual(applied, dict(plan, pending=[]))
        exclude = self.root / ".git/info/exclude"
        after = exclude.read_bytes()
        self.assertEqual(json.loads(self.cli(*args, "--apply")), applied)
        self.assertEqual(exclude.read_bytes(), after)
        self.assertEqual(json.loads(self.cli("project", slug))["route"], "agent:worktree")
        self.assertEqual(self.git("worktree", "list", "--porcelain"), before)
        self.assertEqual(marker.read_text(), "keep")

    def test_project_registration_guard(self):
        (self.root / "scripts").mkdir()
        (self.root / "scripts/agent-worktree.mjs").touch()
        for slug in ("example/repo", "OtisRed/VSonenote-plugin"):
            self.git("remote", "set-url", "origin", "https://github.com/" + slug + ".git")
            if slug.startswith("OtisRed"):
                folder = self.root / ".worktrees"
                folder.mkdir()
                (folder / "legacy").write_text("keep")
            self.cli("project", slug, "--prepare-agf", "--apply", ok=False)
            self.assertFalse((self.root / ".tmp").exists())
        self.assertEqual((folder / "legacy").read_text(), "keep")

    def test_project_adapter_and_collision(self):
        for slug in ("OtisRed/VSonenote-plugin", "example/repo"):
            self.git("remote", "set-url", "origin", "https://github.com/" + slug + ".git")
            if slug.startswith("OtisRed"):
                self.assertEqual(json.loads(self.cli("project", slug))["route"], "agent:worktree")
            else:
                folder = self.root / ".worktrees"
                folder.mkdir()
                (folder / "legacy").write_text("keep")
            self.cli("project", slug, "--apply", ok=False)
            self.assertFalse((self.root / ".tmp").exists())

    def test_scheduled_python(self):
        spec = importlib.util.spec_from_file_location("agf_task", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        exe = self.root / "python.exe"
        exe.touch()
        script = self.root / "trusted folder/task.py"
        action = (f"<Exec><Command>{exe}</Command>"
                  f'<Arguments>-I -B "{script}" retry</Arguments>'
                  f"<WorkingDirectory>{script.parent}</WorkingDirectory></Exec>")
        xml = f'<Task xmlns="urn:task"><Actions>{action}</Actions></Task>'
        self.assertEqual(mod.scheduled_python(xml, script), exe)
        windowless = exe.with_name("pythonw.exe")
        windowless.touch()
        self.assertEqual(mod.scheduled_python(xml.replace(str(exe), str(windowless)), script), exe)
        for bad in ("invalid", xml.replace(action, action * 2),
                    xml.replace("retry", "start"), xml.replace("task.py", "other.py"),
                    xml.replace(str(exe), "python.exe"),
                    xml.replace("<WorkingDirectory>", "<WorkingDirectory>wrong")):
            with self.subTest(xml=bad), self.assertRaises(ValueError):
                mod.scheduled_python(bad, script)

    def test_hidden_scheduler(self):
        from unittest.mock import patch
        r = self.label_fixture()
        r.inbox = lambda: self.root / "logs" / "cleanup"
        exe = self.root / "pythonw.exe"
        with patch.object(r.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                patch.object(r.subprocess, "run") as child:
            for action in ("prepare", "retry", "poll-ready"):
                child.return_value.returncode = 1
                self.assertEqual(r.scheduled_run(exe, SCRIPT, action), 1)
                child.assert_called_with(
                    [str(exe.with_name("python.exe")), "-I", "-B", str(SCRIPT), action],
                    creationflags=0x08000000, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                child.return_value.returncode = 0
                self.assertEqual(r.scheduled_run(exe, SCRIPT, action), 0)
                for prefix, code in (("last", 0), ("error", 1)):
                    result = r.inbox().parent / f"{prefix}-{action}.json"
                    self.assertEqual(json.loads(result.read_text())["exit"], code)
            with self.assertRaises(ValueError):
                r.scheduled_run(exe, SCRIPT, "start")
            self.assertEqual(child.call_count, 6)

    def test_interpreter_switch(self):
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("agf_task", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with patch.object(mod.os, "environ", dict(os.environ, SystemRoot=str(self.root))), \
             patch.object(mod.subprocess, "check_output", return_value="<Task/>".encode("utf-16")), \
             patch.object(mod, "scheduled_python", return_value=Path(sys.executable)) as lookup, \
             patch.object(mod.subprocess, "run", return_value=SimpleNamespace(returncode=7)) as call:
            os.environ.pop("AGF_CLEANUP_REEXEC", None)
            mod.use_cleanup_python()
            call.assert_not_called()
            lookup.return_value = self.root / "python.exe"
            with self.assertRaises(SystemExit) as exit_status:
                mod.use_cleanup_python()
            self.assertEqual(exit_status.exception.code, 7)
            self.assertEqual(call.call_args.args[0],
                             [str(lookup.return_value), "-I", "-B", str(SCRIPT), *sys.argv[1:]])
            os.environ["AGF_CLEANUP_REEXEC"] = "1"
            with self.assertRaises(ValueError):
                mod.use_cleanup_python()
            call.assert_called_once()

    def test_isolated(self):
        self.cli("start", "42")
        self.cli("start", "quickfix-two")
        self.cli("register", "42", "--attachment", "failed", ok=False)
        self.cli("start", "42", ok=False)
        self.cli("start", "../bad", ok=False)
        scratch = self.root / ".tmp/42/example"
        scratch.write_text("test")
        self.cli("register", "42", "--pr", "47", "--disposable", "example")
        self.cli("register", "42", "--pr", "48", ok=False)
        self.cli("register", "quickfix-two", "--issue", "77")
        record = json.loads((self.root / ".worktrees/42.json").read_text())
        self.assertEqual(record["pr"], 47)
        self.assertEqual(record["created_by"], "git")
        self.assertEqual(record["attachment"], "not-applicable")
        self.assertEqual(record["base"], self.git("rev-parse", "origin/smoke"))
        self.assertTrue((self.root / ".worktrees/42/.git").exists())
        self.assertIn("example", record["files"])
        self.assertFalse(self.git("status", "--porcelain"))

    def test_register_cli_rejection_leaves_record_unchanged(self):
        self.cli("start", "42")
        (self.root / ".tmp/42/known").write_text("test")
        record = self.root / ".worktrees/42.json"
        before = record.read_bytes()
        for args in (("--issue", "42", "--disposable", "missing"),
                     ("--pr", "47", "--disposable", "missing"),
                     ("--pr", "not-a-number"),
                     ("--attachment", "bogus")):
            result = subprocess.run([sys.executable, str(SCRIPT), "register", "42", *args],
                                    cwd=self.root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            if "--disposable" in args:
                self.assertIn("blocked: unknown or already registered file", result.stderr)
            else:
                self.assertIn("invalid", result.stderr)
            self.assertEqual(record.read_bytes(), before)
        self.cli("register", "42", "--pr", "47", "--disposable", "known")
        data = json.loads(record.read_text())
        self.assertEqual(data["pr"], 47)
        self.assertIn("known", data["files"])

    def test_claim_missing_checkout_and_release_pending_request(self):
        r = self.label_fixture()
        r.ready_snapshot = lambda: {r.AGF_ID: {41: 141}}
        r.poll_ready()
        task = r.Task("41-ready-141")
        path = Path(task.read()["path"])
        self.git("worktree", "remove", str(path))
        before = task.record.read_bytes()
        with self.assertRaisesRegex(ValueError, "^missing workspace$"):
            r.claim(task, "alice")
        self.assertEqual(task.record.read_bytes(), before)
        self.git("worktree", "add", str(path), task.branch)
        r.claim(task, "alice")
        pending = task.record.with_suffix(".request")
        pending.write_text("bob")
        held = task.record.read_bytes()
        with self.assertRaisesRegex(ValueError, "^pending request$"):
            r.release(task, "alice")
        self.assertEqual(task.record.read_bytes(), held)
        self.assertEqual(task.read()["reservation"], dict(owner="alice", state="held"))
        with self.assertRaisesRegex(ValueError, "worktree reserved"):
            r.check_release(task.read())
        pending.unlink()
        r.release(task, "alice")
        self.assertEqual(task.read()["reservation"]["state"], "released")

    def test_cleanup_rejects_changed_pr_source(self):
        clean, work = self.fixture()
        scratch = self.root / ".tmp/42/out"
        scratch.write_text("test")
        self.cli("register", "42", "--disposable", "out")
        record = self.task.record
        base = self.mod.api

        def snapshot():
            return (self.git("rev-parse", "codex/42"),
                    self.git("ls-remote", "origin", "refs/heads/codex/42"),
                    self.git("worktree", "list", "--porcelain"),
                    scratch.read_bytes(), record.read_bytes(), list(self.receipts))

        before = snapshot()
        changes = (dict(body="Refs #43"), dict(merged=False), dict(base=dict(ref="main")),
                   dict(head=dict(repo=dict(full_name="other/repo"), ref="codex/42")),
                   dict(head=dict(repo=dict(full_name="owner/repo"), ref="codex/99")))
        for change in changes:
            def api(repo, endpoint, pages=False, change=change):
                value = base(repo, endpoint, pages)
                if endpoint == "pulls/47":
                    head = {**value["head"], **change.get("head", {})}
                    return {**value, **change, "head": head}
                return value
            self.mod.api = api
            for apply in (False, True):
                with self.subTest(change=change, apply=apply), \
                        self.assertRaisesRegex(ValueError, "^PR mismatch$"):
                    clean(apply)
                self.assertEqual(snapshot(), before)
        self.mod.api = base
        self.assertTrue(work.exists() and scratch.exists())
        clean()
        self.assertFalse(work.exists() or scratch.exists())
        self.assertEqual(len(self.receipts), 1)

    def test_ahead(self):
        self.git("commit", "--allow-empty", "-m", "local")
        self.cli("start", "42", ok=False)
        self.assertFalse((self.root / ".worktrees/42").exists())

    def fixture(self, prepared=False):
        if not prepared:
            self.cli("start", "42")
        work = self.root / ".worktrees/42"
        (work / "change").write_text("ok")
        self.git("-C", str(work), "add", "change")
        self.git("-C", str(work), "commit", "-m", "change")
        sha = self.git("rev-parse", "codex/42")
        self.git("push", "origin", "codex/42", "codex/42:smoke")
        self.cli("register", "42", "--pr", "47")
        self.git("fetch", "origin")
        spec = importlib.util.spec_from_file_location("agf_task", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        old = Path.cwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.root)
        self.receipts = []
        self.event = 123

        def api(repo, endpoint, pages=False):
            if "events?" in endpoint:
                return [dict(event="closed", created_at="2026-12-17T14:37:36Z", id=self.event)]
            if "comments?" in endpoint:
                return self.receipts
            if endpoint == "issues/42":
                return dict(number=42, state="closed", created_at="2026-12-16T00:00:00Z",
                            closed_at="2026-12-17T14:37:35Z")
            if endpoint == "branches/codex/42":
                return dict(protected=getattr(self, "protected", False), commit=dict(sha=sha))
            if endpoint == "pulls/47":
                head = dict(repo=dict(full_name=repo), ref="codex/42", sha=sha)
                return dict(merged=True, base=dict(ref="smoke"), head=head,
                            merge_commit_sha=sha, body="Refs #42")
            self.assertTrue(endpoint.startswith("pulls?"))
            return []

        real = mod.run

        def run(*args, **kwargs):
            if args[0] != "gh":
                return real(*args, **kwargs)
            if args[-1] == ".id":
                return "7"
            self.assertTrue(args[-1].startswith("body="))
            self.receipts.append(dict(user=dict(id=7), body=args[-1][5:],
                                      created_at="now", updated_at="now"))
            return ""

        mod.run = run
        mod.api = api
        mod.repository = lambda: "owner/repo"
        task = mod.Task("42")

        def clean(apply=True):
            opts = SimpleNamespace(apply=apply, released=True, environment="not-created")
            mod.cleanup(task, task.read(), opts)

        mod.inbox = lambda: self.root.parent / "queue"
        self.mod, self.task = mod, task
        return clean, work

    def test_cleanup(self):
        clean, work = self.fixture()
        scratch = self.root / ".tmp/42/out"
        scratch.write_text("test")
        self.cli("register", "42", "--disposable", "out")
        clean(False)
        self.assertTrue(work.exists() and scratch.exists())
        self.assertFalse(self.receipts)
        scratch.write_text("changed")
        with self.assertRaises(ValueError):
            clean()
        scratch.write_text("test")
        (work / "mine").write_text("local")
        with self.assertRaises(ValueError):
            clean()
        (work / "mine").unlink()
        clean()
        self.assertFalse(work.exists() or scratch.exists())
        self.assertFalse(self.git("branch", "--list", "codex/42"))
        self.assertFalse(self.git("ls-remote", "origin", "refs/heads/codex/42"))
        clean()
        self.assertEqual(len(self.receipts), 1)
        self.assertIn("Cycle: 123\nScope: code", self.receipts[0]["body"])
        self.event += 1
        with self.assertRaises(ValueError):
            clean()

    def test_moved_remote(self):
        clean, work = self.fixture()
        self.git("push", "--force", "origin", "main:codex/42")
        with self.assertRaisesRegex(ValueError, "branch moved"):
            clean()
        self.assertTrue(work.exists())
        self.assertFalse(self.receipts)

    def queue(self):
        _, work = self.fixture()
        opts = SimpleNamespace(released=True, environment="not-created")
        self.mod.enqueue(self.task, self.task.read(), opts)
        return work

    def test_managed_release_and_diagnostics(self):
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        _, original = self.fixture()
        m = self.mod
        home = self.root.parent / "home"
        path = home / ".codex/worktrees/42/project"
        path.parent.mkdir(parents=True)
        self.git("worktree", "move", str(original), str(path))
        data = self.task.read()
        data.update(managed=True, path=str(path))
        # Simulate both a legacy record and its pre-upgrade ticket.
        del data["created_by"], data["attachment"]
        m.write(self.task.record, data)
        m.enqueue(self.task, data, SimpleNamespace(released=True, environment="not-created"))
        ticket, = m.inbox().glob("*.json")
        before = ticket.read_bytes()

        def status(*flags):
            stream = StringIO()
            with patch.object(sys, "argv", ["task.py", "queue-status", *flags]), \
                    patch.object(m, "use_cleanup_python"), redirect_stdout(stream):
                m.main()
            return json.loads(stream.getvalue())

        def blocked(reason):
            waiting = reason == "waiting for host"
            snapshot = status()["last_retry"]
            with patch.object(m, "api", side_effect=AssertionError("unexpected network")), \
                    patch.object(m, "write", side_effect=AssertionError("unexpected write")):
                diagnostic = status("--inspect-local")
            self.assertEqual(diagnostic["last_retry"], snapshot)
            local, = diagnostic["local"]
            self.assertEqual(local["outcome"], "waiting-host" if waiting else "blocked")
            with contextlib.nullcontext() if waiting else self.assertRaisesRegex(ValueError, "pending"):
                m.retry()
            result = status()
            self.assertEqual(result["last_retry"]["blocked"], int(not waiting))
            self.assertEqual(result["last_retry"]["waiting_host"], int(waiting))
            self.assertEqual(result["queued"], [ticket.stem])
            row, = result["last_retry"]["pending"]
            self.assertEqual((row["key"], row["reason"]), ("42", reason))
            self.assertEqual(ticket.read_bytes(), before)
            self.assertTrue(self.git("branch", "--list", "codex/42"))
            self.assertTrue(self.git("ls-remote", "origin", "refs/heads/codex/42"))
            self.assertFalse(self.receipts)
            return row

        with patch.object(Path, "home", return_value=home):
            self.assertIsNone(status()["last_retry"])
            row = blocked("waiting for host")
            self.assertEqual(row["attachment"], "unknown")
            self.assertEqual(row["created_by"], "unknown")
            for outcome in ("pending", "attached", "failed", "unknown"):
                self.cli("register", "42", "--attachment", outcome)
                row = blocked("waiting for host")
                self.assertEqual(row["attachment"], outcome)
                self.assertEqual(row["host_release"], "waiting")
            broken = ticket.with_name("broken.json")
            broken.write_text("{")
            with self.assertRaisesRegex(ValueError, "1 cleanup"):
                m.retry()
            mixed = status()["last_retry"]
            self.assertEqual((mixed["waiting_host"], mixed["blocked"]), (1, 1))
            self.assertEqual(ticket.read_bytes(), before)
            broken.unlink()
            self.task.temp.mkdir(exist_ok=True)
            extra = self.task.temp / "unregistered"
            extra.write_text("keep")
            blocked("unknown or changed scratch files")
            extra.unlink()
            self.git("worktree", "lock", str(path))
            blocked("git lock")
            self.git("worktree", "unlock", str(path))
            (path / "local").write_text("keep")
            blocked("dirty or ignored files")
            self.assertEqual((path / "local").read_text(), "keep")
            (path / "local").unlink()
            self.git("-C", str(path), "switch", "--detach")
            blocked("detached checkout")
            self.git("worktree", "remove", str(path))
            path.mkdir()
            blocked("unregistered directory")
            path.rmdir()
            ready, = status("--inspect-local")["local"]
            self.assertEqual(ready["outcome"], "needs-verification")
            self.assertTrue(ticket.exists())
            self.assertFalse(self.receipts)
            with patch.object(m, "run", side_effect=ValueError("private secret")):
                with self.assertRaises(ValueError):
                    m.retry()
            self.assertNotIn("private secret", str(status()))
            m.retry()
            m.retry()
            self.assertEqual(status()["queued"], [])
            self.assertEqual(status()["last_retry"]["pending"], [])
            self.assertEqual(self.task.read()["host_release"], "absent")
            self.assertEqual(len(self.receipts), 1)
            self.assertFalse(self.git("branch", "--list", "codex/42"))
            self.assertFalse(self.git("ls-remote", "origin", "refs/heads/codex/42"))

    def label_fixture(self):
        spec = importlib.util.spec_from_file_location("labels", SCRIPT)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        runner.ensure_ignored(self.root)
        runner.repository = lambda: runner.PILOT
        runner.extra_roots = lambda: {}
        self.row = dict(number=42, state="open", labels=[dict(name=runner.LABEL)],
                        url=f"https://api.github.com/repos/{runner.PILOT}/issues/42")
        self.grant = dict(id=9, actor=dict(id=runner.OWNER_ID), event="labeled",
                          label=dict(name=runner.LABEL), created_at="2026-12-17T14:37:36Z")
        self.rows, self.events, self.reads = [], [self.grant], []

        def api(repo, path, pages=False):
            self.assertEqual(repo, runner.PILOT)
            self.reads.append(path)
            if path.startswith("issues?"):
                return self.rows
            if "/events?" in path:
                return self.events
            self.assertEqual(path, "issues/42")
            return self.row
        runner.api = api
        return runner

    def test_codex_start_requires_host_in_enrolled_projects(self):
        from unittest.mock import patch
        r = self.label_fixture()
        r.github_slug = lambda url: r.repository()
        args = ["task.py", "start", "42-fix", "--codex"]
        with patch.object(r.Task, "start") as start, patch.object(r, "ensure_ignored") as prepare:
            with patch.object(sys, "argv", args), self.assertRaisesRegex(ValueError, "agent-ready"):
                r.main()
            prepare.assert_not_called()
            start.assert_not_called()
            with patch.object(sys, "argv", args + ["--host-required"]):
                r.main()
            start.assert_called_once_with(True)
            start.reset_mock()
            r.repository = lambda: r.PROJECTS[r.AUTOMATYZACJE_ID]
            r.extra_roots = lambda: {r.AUTOMATYZACJE_ID: self.root}
            with patch.object(sys, "argv", args), self.assertRaisesRegex(ValueError, "agent-ready"):
                r.main()
            start.assert_not_called()
            with patch.object(sys, "argv", args[:-1]):
                r.main()
            start.assert_called_once_with(False)
            with patch.object(sys, "argv", args[:-1] + ["--host-required"]), self.assertRaisesRegex(
                    ValueError, "requires --codex"):
                r.main()
            r.extra_roots = lambda: {}
            with patch.object(sys, "argv", args):
                r.main()
            start.assert_called_with(True)

    def test_host_exception_preserves_existing_issue_workspace(self):
        from unittest.mock import patch
        r = self.label_fixture()
        task = r.Task("42-ready-123")
        r.write(task.record, dict(issue=42, state="active", reservation=dict(state="ready")))
        args = ["task.py", "start", "42-fix", "--codex", "--host-required"]
        with patch.object(sys, "argv", args), patch.object(r.Task, "start") as start:
            with self.assertRaisesRegex(ValueError, "existing issue workspace"):
                r.main()
            start.assert_not_called()
            self.assertFalse(r.Task("42-fix").record.exists())

    def test_idle_and_invalid_labels(self):
        r = self.label_fixture()
        r.watch_once()
        self.assertEqual(len(self.reads), 1)
        self.rows.extend([dict(self.row, pull_request={}), dict(self.row, state="closed"),
                          dict(self.row, labels=[]), dict(self.row, url="other")])
        r.watch_once()
        self.assertEqual(len(self.reads), 2)
        self.rows.append(self.row)
        for event in [dict(self.grant, actor=dict(id=1)), dict(self.grant, event="unlabeled"),
                      dict(self.grant, event="reopened"), dict(self.grant, actor=None)]:
            self.events = [self.grant, dict(event, id=10)]
            with self.assertRaisesRegex(ValueError, "blocked"):
                r.watch_once()
        self.assertFalse((self.root / ".worktrees/42-workspace").exists())

    def test_pending_label_retry_and_claim(self):
        r = self.label_fixture()
        self.rows.append(self.row)
        task = r.Task("42-workspace")
        real = r.run
        deletes = []

        def run(*args, **kwargs):
            if args[0] != "gh":
                return real(*args, **kwargs)
            self.assertEqual(args[-2], f"repos/{r.PILOT}/issues/42/labels/{r.LABEL}")
            self.assertIn("DELETE", args)
            deletes.append(args)
            if len(deletes) == 1:
                raise subprocess.CalledProcessError(1, args)
            self.rows.clear()
        r.run = run
        with self.assertRaises(subprocess.CalledProcessError):
            r.watch_once()
        self.assertEqual(task.read()["reservation"], {"state": "ready"})
        with self.assertRaisesRegex(ValueError, "reserved"):
            r.check_release(task.read())
        r.watch_once()
        r.watch_once()
        self.assertEqual(len(deletes), 2)
        self.assertEqual(len(list(r.trees())), 2)
        r.claim(task, "first")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            r.claim(task, "second")
        r.release(task, "first")
        r.check_release(task.read())
        with self.assertRaisesRegex(ValueError, "unavailable"):
            r.claim(task, "first")

    def test_label_existing_issue(self):
        r = self.label_fixture()
        self.cli("start", "42-other")
        self.rows.append(self.row)
        with self.assertRaisesRegex(ValueError, "blocked"):
            r.watch_once()
        self.assertEqual(len(list(r.trees())), 2)

    def test_automatic_capacity_fresh_claim_and_expiry(self):
        r = self.label_fixture()
        grants = {41: 141, 42: 142, 43: 143, 44: 144}
        r.ready_snapshot = lambda: {r.AGF_ID: grants}
        r.poll_ready()
        first, second, third, fourth = [r.Task(f"{n}-ready-{i}") for n, i in grants.items()]
        self.assertFalse(fourth.record.exists())
        self.git("commit", "--allow-empty", "-m", "next")
        self.git("push", "origin", "HEAD:main", "HEAD:smoke")
        r.claim(first, "alice")
        self.assertEqual(first.read()["base"], self.git("rev-parse", "HEAD").strip())
        r.reconcile_ready(self.root, grants, third.read()["prepared_at"] + 86401)
        self.assertEqual(first.read()["reservation"]["state"], "held")
        for task in (second, third):
            self.assertEqual(task.read()["state"], "complete")
            self.assertFalse(Path(task.read()["path"]).exists())
        self.assertTrue(fourth.record.exists())
        self.assertEqual(self.reads, [])

    def test_automatic_protects_work_and_checks_handoff(self):
        r = self.label_fixture()
        r.ready_snapshot = lambda: {}
        r.poll_ready()
        self.assertEqual(self.reads, [])
        r.ready_snapshot = lambda: {r.AGF_ID: {41: 141}}
        r.poll_ready()
        task = r.Task("41-ready-141")
        r.ready_snapshot = lambda: {}
        with self.assertRaisesRegex(ValueError, "changed handoff"):
            r.claim(task, "alice")
        file = Path(task.read()["path"]) / "work.txt"
        file.write_text("keep")
        with self.assertRaisesRegex(ValueError, "dirty"):
            r.expire_ready(task, task.read()["prepared_at"] + 86401)
        self.assertEqual(file.read_text(), "keep")

    def test_automatic_register_pr_requires_held_claim(self):
        from unittest.mock import patch

        r = self.label_fixture()
        r.ready_snapshot = lambda: {r.AGF_ID: {41: 141}}
        r.poll_ready()
        task = r.Task("41-ready-141")

        def register(pr):
            with patch.object(sys, "argv", ["task.py", "register", "--pr", str(pr), task.key]):
                r.main()

        before = task.record.read_bytes()
        self.assertEqual(task.read()["reservation"], dict(state="ready"))
        with self.assertRaisesRegex(ValueError, "^claim workspace first$"):
            register(77)
        self.assertEqual(task.record.read_bytes(), before)
        r.claim(task, "alice")
        register(77)
        data = task.read()
        self.assertEqual(data["pr"], 77)
        self.assertEqual(data["grant"], 141)
        self.assertEqual(data["reservation"], dict(owner="alice", state="held"))
        held = task.record.read_bytes()
        with self.assertRaisesRegex(ValueError, "^invalid or conflicting pr$"):
            register(78)
        self.assertEqual(task.record.read_bytes(), held)

        r.release(task, "alice")
        released = task.record.read_bytes()
        with self.assertRaisesRegex(ValueError, "^claim workspace first$"):
            register(77)
        with self.assertRaisesRegex(ValueError, "^claim workspace first$"):
            register(78)
        self.assertEqual(task.record.read_bytes(), released)
        data = task.read()
        self.assertEqual((data["pr"], data["state"], data["reservation"]),
                         (77, "active", dict(owner="alice", state="released")))
        self.assertEqual(self.reads, [])

    def test_fleet_budget_and_bad_config(self):
        from unittest.mock import patch
        r = self.label_fixture()
        roots = {i: self.root.parent / str(i) for i in (101, 102)}
        for path in roots.values():
            path.mkdir()
        r.extra_roots = lambda: roots
        counts = {self.root: 3, roots[101]: 3, roots[102]: 1}
        ready = dict(state="active", reservation=dict(state="ready"))
        with patch.object(r, "pilot_root"), patch.object(r, "records",
                side_effect=lambda root: [ready] * counts[root]), patch.object(
                    r, "reconcile_ready", return_value=[]) as reconcile:
            self.assertEqual(r.reconcile_projects(self.root, {}, 0), [])
            self.assertEqual(reconcile.call_args.args[-1], 1)
        with patch.object(r, "extra_roots", side_effect=ValueError("invalid")):
            self.assertEqual(r.reconcile_projects(self.root, {}, 0), ["config/ValueError"])

    def test_separate_roots_and_handoffs(self):
        r = self.label_fixture()
        roots = {r.AGF_ID: self.root}
        second = 1444254170
        for repo, folder in [(second, "other"), (r.DYDAKTYKA_ID, "third"),
                             (r.CHEF_ID, "Jedzenie"), (r.UEP_ID, "Przewodnik UEP"),
                             (r.SECOSYSTEM_ID, "SEcosystem"),
                             (r.AUTOMATYZACJE_ID, "automatyzacje"),
                             (r.VSONE_ID, "onenote"), (r.SECOSYSTEM_NEXT_ID, "SEcosystem-Next")]:
            path = self.root.parent / folder
            self.git("clone", "--branch", "main", str(self.root.parent / "remote"), str(path))
            with contextlib.chdir(path):
                r.ensure_ignored(path)
            roots[repo] = path
        other, third = roots[second], roots[r.DYDAKTYKA_ID]
        r.extra_roots = lambda: {k: v for k, v in roots.items() if k != r.AGF_ID}
        r.repository = lambda: next(r.PROJECTS[k] for k, v in roots.items() if v == Path.cwd())
        r.api = lambda *args, **kwargs: [{"body": "Refs #410"}]
        rows = [[r.AGF_ID, 41, 141], [r.DYDAKTYKA_ID, 41, 341],
                [r.CHEF_ID, 41, 441], [r.UEP_ID, 41, 541],
                [r.SECOSYSTEM_ID, 41, 641], [r.SECOSYSTEM_NEXT_ID, 41, 941], [r.AUTOMATYZACJE_ID, 41, 741],
                [r.VSONE_ID, 41, 841], [second, 41, 241]]
        r.ready_snapshot = lambda: r.split_snapshot(rows)
        r.poll_ready()
        self.assertEqual(len(list(r.records(self.root))), 1)
        self.assertEqual(len(list(r.records(other))), 1)
        self.assertTrue(r.Task("41-ready-141").record.exists())
        for project, grant in [(r.CHEF_ID, 441), (r.UEP_ID, 541),
                               (r.SECOSYSTEM_ID, 641),
                               (r.AUTOMATYZACJE_ID, 741), (r.VSONE_ID, 841)]:
            with contextlib.chdir(roots[project]):
                task = r.Task(f"41-ready-{grant}")
                self.assertEqual(task.read()["grant"], grant)
                r.claim(task, "owner")
                r.release(task, "owner")
                self.assertEqual(task.read()["reservation"]["state"], "released")
        with contextlib.chdir(third):
            ready = r.Task("41-ready-341")
            r.api = lambda *args, **kwargs: [{"body": "Refs #41"}]
            with self.assertRaisesRegex(ValueError, "open PR"):
                r.claim(ready, "owner")
            self.assertEqual(ready.read()["reservation"], {"state": "ready"})
            r.api = lambda *args, **kwargs: []
            r.claim(ready, "owner")
            r.release(ready, "owner")
            self.assertEqual(ready.read()["reservation"]["state"], "released")
        with contextlib.chdir(roots[r.SECOSYSTEM_NEXT_ID]):
            next_task = r.Task("41-ready-941")
            self.assertFalse(next_task.record.exists())
        r.poll_ready()
        with contextlib.chdir(roots[r.SECOSYSTEM_NEXT_ID]):
            self.assertEqual(next_task.read()["grant"], 941)
            self.assertEqual(r.git("rev-parse", "origin/smoke"),
                             r.git("-C", next_task.read()["path"], "rev-parse", "HEAD"))
        os.chdir(other)
        task = r.Task("41-ready-241")
        self.assertEqual(task.read()["grant"], 241)
        rows.pop()
        with self.assertRaisesRegex(ValueError, "changed handoff"):
            r.claim(task, "owner")
        with self.assertRaises(ValueError):
            r.pilot_root()
        with self.assertRaises(ValueError):
            r.split_snapshot(rows * 2)

    def test_dydaktyka_legacy_pr_and_idle(self):
        from unittest.mock import Mock
        r = self.label_fixture()
        project = r.DYDAKTYKA_ID
        r.api = Mock(return_value=[{"body": None}, {"body": "opis\r\nRefs #41"}, {"body": "refs #42"}])
        self.assertEqual(r.reconcile_ready(self.root, {}, 0, project), [])
        r.api.assert_not_called()
        blocked = r.reconcile_ready(self.root, {41: 141, 42: 142}, 0, project)
        self.assertEqual(blocked, ["41-ready-141", "42-ready-142"])
        r.api.assert_called_once_with("OtisRed/dydaktyka", "pulls?state=open&per_page=100", pages=True)
        self.assertFalse(list(r.records(self.root)))

    def test_vsone_existing_directory_blocks_duplicate_before_pr_lookup(self):
        from unittest.mock import Mock
        r = self.label_fixture()
        self.git("worktree", "add", "--detach", "../VSone-3943", "HEAD")
        r.api = Mock()
        self.assertEqual(r.reconcile_ready(self.root, {3943: 141}, 0, r.VSONE_ID), [])
        r.api.assert_not_called()
        self.assertFalse(list(r.records(self.root)))
        self.assertFalse(r.legacy_checkout(394))

    def test_project_pr_scope(self):
        from unittest.mock import Mock
        r = self.label_fixture()
        for project, slug in [(r.CHEF_ID, "OtisRed/Jedzenie"), (r.UEP_ID, "OtisRed/przewodnik-uep"),
                              (r.SECOSYSTEM_ID, "OtisRed/SEcosystem"),
                              (r.SECOSYSTEM_NEXT_ID, "OtisRed/SEcosystem-Next"),
                              (r.AUTOMATYZACJE_ID, "OtisRed/automatyzacje"),
                              (r.VSONE_ID, "OtisRed/VSonenote-plugin")]:
            r.api = Mock(return_value=[{"body": "Refs #41"}])
            self.assertEqual(r.reconcile_ready(self.root, {}, 0, project), [])
            r.api.assert_not_called()
            self.assertEqual(r.reconcile_ready(self.root, {41: 141}, 0, project), ["41-ready-141"])
            r.api.assert_called_once_with(slug, "pulls?state=open&per_page=100", pages=True)
            self.assertFalse(list(r.records(self.root)))

    def test_missing_root_and_legacy_checkout(self):
        r = self.label_fixture()
        r.extra_roots = lambda: {1444254170: self.root.parent / "missing"}
        self.git("worktree", "add", "-b", "codex/legacy-43", "../legacy")
        r.ready_snapshot = lambda: {r.AGF_ID: {43: 143, 44: 144}}
        with self.assertRaisesRegex(ValueError, "blocked"):
            r.poll_ready()
        self.assertFalse(r.Task("43-ready-143").record.exists())
        self.assertTrue(r.Task("44-ready-144").record.exists())

    def test_protect_occupied_checkout(self):
        r = self.label_fixture()
        self.git("commit", "--allow-empty", "-m", "ahead")
        self.git("push", "origin", "HEAD:main")
        self.git("switch", "--detach")
        self.git("branch", "-f", "main", "HEAD~1")
        self.git("switch", "main")
        head = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "occupied"):
            r.sync(protect_occupied=True)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_independent_worker(self):
        spec = importlib.util.spec_from_file_location("runner", SCRIPT)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        runner.ensure_ignored(self.root)
        with self.assertRaises(ValueError):
            runner.prepare()
        runner.repository = lambda: "OtisRed/agent-github-flow"
        task = runner.Task("42")
        runner.reserve(task, "chat1")
        runner.reserve(task, "chat1")
        with self.assertRaisesRegex(ValueError, "already reserved"):
            runner.reserve(task, "chat2")
        self.cli("start", "42", ok=False)
        runner.prepare()
        runner.prepare()
        runner.reserve(task, "chat1")
        data = task.read()
        self.assertEqual(data["attachment"], "not-applicable")
        self.assertEqual(data["base"], self.git("rev-parse", "origin/smoke"))
        clean, work = self.fixture(prepared=True)
        opts = SimpleNamespace(released=True, environment="not-created")
        with self.assertRaisesRegex(ValueError, "worktree reserved"):
            clean()
        with self.assertRaisesRegex(ValueError, "worktree reserved"):
            self.mod.enqueue(self.task, self.task.read(), opts)
        with self.assertRaisesRegex(ValueError, "reservation mismatch"):
            runner.release(task, "chat2")
        runner.release(task, "chat1")
        with self.assertRaisesRegex(ValueError, "task unavailable"):
            runner.reserve(task, "chat1")
        self.mod.enqueue(self.task, self.task.read(), opts)
        self.mod.retry()
        self.mod.retry()
        self.assertFalse(work.exists())
        self.assertEqual(len(self.receipts), 1)
        self.assertFalse(self.git("branch", "--list", "codex/42"))
        self.assertFalse(self.git("ls-remote", "origin", "refs/heads/codex/42"))

    def test_queue_busy_then_readonly_cleanup(self):
        from unittest.mock import patch
        self.fixture()
        m = self.mod
        path = self.task.temp / "out"
        path.write_text("test")
        self.cli("register", "42", "--disposable", "out")
        m.enqueue(self.task, self.task.read(), SimpleNamespace(released=True, environment="not-created"))
        path.chmod(0o444)
        try:
            with m.exclusive(self.task), patch.object(m.time, "sleep"), self.assertRaises(ValueError):
                m.retry()
            report = json.loads((m.inbox().parent / "cleanup-last-retry.json").read_text())
            row, = report["pending"]
            self.assertEqual((row["key"], row["reason"]), ("42", "repository busy"))
            self.assertFalse(self.receipts)
            m.retry()
            m.retry()
            self.assertFalse(path.exists())
            self.assertEqual(len(self.receipts), 1)
        finally:
            if path.exists():
                path.chmod(0o600)

    def test_release_and_retry(self):
        work = self.queue()
        self.git("worktree", "lock", str(work))
        with self.assertRaisesRegex(ValueError, "pending"):
            self.mod.retry()
        self.assertTrue(work.exists())
        self.assertFalse(self.receipts)
        self.git("worktree", "unlock", str(work))
        self.mod.retry()
        self.mod.retry()
        self.assertFalse(work.exists())
        self.assertEqual(len(self.receipts), 1)
        self.assertFalse(list(self.mod.inbox().iterdir()))

    def test_retry_one_ticket_after_receipt_failure(self):
        from unittest.mock import patch

        work = self.queue()
        m = self.mod
        ticket, = m.inbox().glob("*.json")
        other = ticket.with_name("a" * 64 + ".json")
        other.write_text("unreadable sibling")
        report = m.inbox().parent / "cleanup-last-retry.json"
        previous = dict(ticket=other.stem, outcome="waiting-host", reason="waiting for host")
        m.write_retry_report(report, [previous], None)
        (m.inbox().parent / "docker.enabled").touch()
        secret = "PRIVATE RECEIPT ERROR"
        error = subprocess.CalledProcessError(1, ["gh", secret], stderr=secret)

        def retry(ticket_id):
            with patch.object(sys, "argv", ["task.py", "retry", "--ticket", ticket_id]), \
                    patch.object(m, "use_cleanup_python"):
                m.main()

        with patch.object(m, "docker_report", side_effect=AssertionError("bulk Docker retention")):
            with patch.object(m, "publish", side_effect=error):
                with self.assertRaisesRegex(ValueError, "1 cleanup"):
                    retry(ticket.stem)
            self.assertFalse(work.exists())
            self.assertFalse(self.git("branch", "--list", "codex/42"))
            self.assertFalse(self.git("ls-remote", "origin", "refs/heads/codex/42"))
            self.assertTrue(ticket.exists())
            self.assertEqual(self.task.read()["state"], "cleaning")
            self.assertNotIn(secret, report.read_text())
            snapshot = json.loads(report.read_text())
            self.assertEqual(snapshot["pending"][0], previous)
            self.assertEqual(snapshot["pending"][1]["stage"], "publish-receipt")
            self.assertEqual(snapshot["pending"][1]["reason"], "CalledProcessError")
            retry(ticket.stem)
            with self.assertRaisesRegex(ValueError, "ticket missing"):
                retry(ticket.stem)
            with self.assertRaisesRegex(ValueError, "invalid cleanup ticket ID"):
                retry("../cleanup")

        self.assertEqual(other.read_text(), "unreadable sibling")
        self.assertFalse(ticket.exists())
        self.assertEqual(self.task.read()["state"], "complete")
        self.assertEqual(len(self.receipts), 1)
        snapshot = json.loads(report.read_text())
        self.assertEqual(snapshot["scope"], ticket.stem)
        self.assertEqual(snapshot["pending"], [previous])
        self.assertEqual((snapshot["waiting_host"], snapshot["blocked"]), (1, 0))

    def test_interrupted_after_post(self):
        self.queue()
        real = self.mod.publish

        def interrupted(*args):
            real(*args)
            raise OSError("lost response")

        self.mod.publish = interrupted
        with self.assertRaisesRegex(ValueError, "pending"):
            self.mod.retry()
        self.mod.publish = real
        self.mod.retry()
        self.assertEqual(len(self.receipts), 1)
        self.assertEqual(self.task.read()["state"], "complete")

    def test_new_cycle_blocks_ticket(self):
        work = self.queue()
        self.event += 1
        with self.assertRaisesRegex(ValueError, "pending"):
            self.mod.retry()
        self.assertTrue(work.exists())
        self.assertFalse(self.receipts)

    def test_reopened_last(self):
        self.fixture()
        api = self.mod.api

        def reopened(repo, endpoint, pages=False):
            rows = api(repo, endpoint, pages)
            if "events?" in endpoint:
                rows.append(dict(event="reopened", created_at="2026-12-17T14:38:00Z", id=124))
            return rows

        self.mod.api = reopened
        with self.assertRaisesRegex(ValueError, "no verified closure"):
            self.mod.cycle("owner/repo", 42)

    def test_protected_after_queue(self):
        work = self.queue()
        self.protected = True
        with self.assertRaisesRegex(ValueError, "pending"):
            self.mod.retry()
        self.assertTrue(work.exists())
        self.assertFalse(self.receipts)

    def test_no_implicit_consent(self):
        _, work = self.fixture()
        self.mod.retry()
        self.assertTrue(work.exists())
        self.assertFalse(self.receipts)
