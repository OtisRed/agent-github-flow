import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agf.deployment import config, controller_executor, release_runtime
from agf.issues import direct
from test_controller_startup_wiring import _config, _project


class DeploymentPostgresConfigTests(unittest.TestCase):
    def test_explicit_mode_validates_seven_workers_and_legacy_six(self):
        with tempfile.TemporaryDirectory() as directory:
            repositories = list(range(20, 27))
            path = Path(directory) / "config.json"
            settings = _config(directory, [_project(repo, 101, promotion=False) for repo in repositories])
            settings[direct.KEY] = repositories[0]
            settings[direct.EXTRA] = repositories[1:]
            path.write_text(json.dumps(settings), encoding="utf-8")
            self.assertEqual(direct.owners(config.read_helper_config([str(path), config.POSTGRES_FLAG])),
                             tuple(repositories))
            with self.assertRaises(ValueError):
                config.read_helper_config([str(path)])
            with self.assertRaises(ValueError):
                config.read_helper_config([str(path), "--unknown"])

            settings[direct.EXTRA].pop()
            path.write_text(json.dumps(settings), encoding="utf-8")
            self.assertEqual(direct.owners(config.read_helper_config([str(path)])),
                             tuple(repositories[:-1]))

    def test_executor_sends_the_mode_from_the_root_selector(self):
        for selected in (False, True):
            with self.subTest(selected=selected), \
                    patch.object(release_runtime, "postgres_selected", return_value=selected), \
                    patch.object(release_runtime, "_trusted_path"), \
                    patch.object(release_runtime, "command", return_value=b"{}") as run:
                controller_executor.helper("deployment_attestation.py", b"{}", timeout=4)
                self.assertEqual(config.POSTGRES_FLAG in run.call_args.args, selected)


if __name__ == "__main__":
    unittest.main()
