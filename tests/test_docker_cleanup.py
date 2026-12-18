import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

spec = importlib.util.spec_from_file_location("docker_cleanup", Path(__file__).resolve().parents[1]
                                              / "skills/github-flow/scripts/docker_cleanup.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


class Retention(unittest.TestCase):
    def setUp(self):
        data = dict(state="active", issue=42, key="42-demo")
        self.overlay = d.override(data, "OtisRed/SEcosystem")
        self.reg = data["docker"]
        self.labels = {**self.reg["labels"], d.PROJECT: self.reg["project"]}
        self.row = dict(Id="id", Config=dict(Labels=self.labels.copy()),
                        State=dict(Status="exited"), Mounts=[], NetworkSettings=dict(Networks={}))
        self.rows = [self.row]

    def plan(self):
        def fake(*args):
            if args[0] == "ps":
                return "id"
            if args[:2] == ("container", "inspect"):
                return "\n".join(" ".join(d.json.dumps(x) for x in
                    (row["Id"], "name", "image", row["Mounts"], row["State"],
                     row["Config"]["Labels"], {})) for row in self.rows)
            if args[:2] == ("volume", "ls") and self.row["Mounts"]:
                return self.reg["project"] + "_database"
            if args[:2] == ("volume", "inspect"):
                return d.json.dumps([dict(Name=args[2], Driver="local", Labels=self.labels)])
            if args[1] == "ls":
                return ""
            self.fail(args)
        with patch.object(d, "cli", side_effect=fake), patch.object(d, "online", return_value=True):
            return d.teardown(self.reg, False)

    def test_inactive(self):
        self.assertEqual(self.plan()["container"], ["id"])

    def test_offline(self):
        with patch.object(d, "online", return_value=False), patch.object(d, "cli", side_effect=AssertionError):
            self.assertEqual(d.maintain({}, True)["status"], "offline")

    def test_active(self):
        self.row["State"]["Status"] = "running"
        with self.assertRaises(ValueError):
            self.plan()

    def test_label_mismatch(self):
        self.row["Config"]["Labels"]["agf.task"] = "other"
        with self.assertRaises(ValueError):
            self.plan()

    def test_shared_even_with_stopped(self):
        self.row["Mounts"] = [dict(Type="volume", Name=self.reg["project"] + "_database")]
        self.assertEqual(len(self.plan()["volume"]), 1)
        self.rows.append({**self.row, "Id": "foreign", "Config": {"Labels": {}}})
        with self.assertRaises(ValueError):
            self.plan()

    def test_bound_host_directory(self):
        self.row["Mounts"] = [dict(Type="bind")]
        with self.assertRaises(ValueError):
            self.plan()

    def test_images(self):
        img = dict(Id="id", Created="2025-01-01T00:00:00Z", RepoTags=["repo:" + "a"*40])
        now = datetime(2025, 1, 9, tzinfo=timezone.utc)
        roots = {"repo": ("path", "Dockerfile")}
        with patch.object(d.subprocess, "run") as git:
            git.return_value.returncode = 0
            self.assertTrue(d.disposable(img, set(), roots, now))
            self.assertFalse(d.disposable(img, {"id"}, roots, now))
            self.assertFalse(d.disposable(img, set(), {}, now))
            self.assertFalse(d.disposable(img, set(), roots, now.replace(day=8)))
            git.return_value.returncode = 1
            self.assertFalse(d.disposable(img, set(), roots, now))

    def test_registration_changes_release_identity(self):
        path = Path(d.__file__).with_name("task.py")
        spec = importlib.util.spec_from_file_location("task", path)
        task = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(task)
        data = dict.fromkeys("key origin base branch path managed files issue pr".split())
        self.assertNotEqual(task.identity(data), task.identity(dict(data, docker=self.reg)))

    def test_repeat_after_teardown(self):
        empty = dict(container=[], network=[], volume=[])
        with patch.object(d, "online", return_value=True), patch.object(d, "resources", return_value=empty), \
                patch.object(d, "cli", side_effect=AssertionError):
            self.assertEqual(d.teardown(self.reg, True), empty)

    def test_changed_before_remove(self):
        with patch.object(d, "online", return_value=True), patch.object(d, "resources",
                side_effect=[{"container": ["old"]}, {"container": ["new"]}]), \
                patch.object(d, "cli", side_effect=AssertionError), self.assertRaises(ValueError):
            d.teardown(self.reg, True)
