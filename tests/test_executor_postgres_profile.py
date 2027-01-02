from pathlib import Path
import time
import unittest
from unittest.mock import patch

from agf.deployment import release_runtime as runtime


class ExecutorPostgresProfileTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.profile = str(runtime.POSTGRES_PROFILE)
        self.service = b"MainPID=123\nActiveState=active\nInvocationID=invocation\n"

    def test_sqlite_pin_and_identity_remain_valid(self):
        with patch.object(runtime, "load_json", side_effect=FileNotFoundError), \
                patch.object(runtime.os.path, "lexists", return_value=False):
            arguments = [str(runtime.entry(self.sha)), "run", str(runtime.CONFIG)]
            self.assertNotIn(b"postgres-release", runtime.pin_text(self.sha))
            self.assertEqual(self.identity(arguments), (123, "invocation"))

    def test_postgres_pin_is_preserved_for_candidate_and_rollback(self):
        with patch.object(runtime, "load_json", return_value={"profile": self.profile}):
            for sha in (self.sha, "b" * 40):
                pin = runtime.pin_text(sha).decode()
                self.assertIn(f"{runtime.entry(sha)} run {runtime.CONFIG} --postgres-release-profile {self.profile}", pin)
                self.assertIn("ProtectHome=tmpfs\n", pin)
            arguments = runtime.controller_arguments(self.sha)
            self.assertEqual(self.identity(arguments), (123, "invocation"))
            self.assertIsNone(self.identity(arguments[:-2]))
            self.assertIsNone(self.identity([*arguments[:-1], "/tmp/other.json"]))

    def test_unexpected_selector_fails_closed(self):
        with patch.object(runtime, "load_json", return_value={"profile": "/tmp/other.json"}):
            with self.assertRaises(ValueError):
                runtime.pin_text(self.sha)

    def identity(self, arguments):
        cmdline = "\0".join(["/usr/bin/python3", *arguments, ""]).encode()
        with patch.object(runtime, "command", return_value=self.service), \
                patch.object(Path, "read_bytes", return_value=cmdline):
            return runtime.running_identity(self.sha, deadline=time.monotonic() + 2)


if __name__ == "__main__":
    unittest.main()
