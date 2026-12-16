import importlib.util
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'rehearse-agf-deployment.py'
spec = importlib.util.spec_from_file_location('rehearsal', SCRIPT)
trial = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trial)


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.root = trial.PARENT / (trial.PREFIX + 'a1234567')
        self.enterContext(patch.object(trial, 'service_account', return_value=SimpleNamespace(pw_gid=86)))
        self.resolved = self.enterContext(patch.object(Path, 'resolve', return_value=self.root))

    def metadata(self, uid=0, gid=86, mode=0o710, parent_mode=0o755):
        def read(path):
            if path == self.root:
                return SimpleNamespace(st_uid=uid, st_gid=gid, st_mode=stat.S_IFDIR | mode)
            return SimpleNamespace(st_uid=0, st_gid=0, st_mode=stat.S_IFDIR | parent_mode)
        return patch.object(Path, 'lstat', read)

    def test_only_service_traversal_and_root_control(self):
        with self.metadata():
            trial.check_root(self.root)
        for settings in ({'uid': 42}, {'gid': 87}, {'mode': 0o730}, {'mode': 0o700},
                         {'mode': 0o711}, {'parent_mode': 0o777}):
            with self.subTest(settings=settings), self.metadata(**settings), self.assertRaises(ValueError):
                trial.check_root(self.root)

    def test_wrong_parent_name_and_alias_are_rejected(self):
        for path in (Path('/tmp') / self.root.name, trial.PARENT / 'foreign', self.root):
            self.resolved.return_value = path.parent / 'other'
            with self.subTest(path=path), self.metadata(), self.assertRaises(ValueError):
                trial.check_root(path)

    def test_client_cannot_supply_a_source_directory_or_another_revision(self):
        with self.metadata(), patch.object(trial, 'request_deployment') as submit:
            for args in ([trial.BASELINE], [trial.RELEASE, '/extra']):
                with self.assertRaises(ValueError):
                    trial.main(['request', str(self.root), *args])
            submit.assert_not_called()
            trial.main(['request', str(self.root), trial.RELEASE])
            submit.assert_called_once_with(self.root, trial.RELEASE)

    def test_running_revision_requires_service_uid_and_stable_invocation(self):
        state = 'MainPID=55\nInvocationID=one\nActiveState=active\n'
        argv = trial.os.fsencode(trial.runtime_file(self.root, trial.RELEASE)) + b'\0'
        for uid, second, expected in ((0, state, None), (42, state, trial.RELEASE),
                                      (42, state.replace('one', 'two'), None)):
            with (self.subTest(uid=uid, second=second),
                  patch.object(trial, 'service_account', return_value=SimpleNamespace(pw_uid=42)),
                  patch.object(trial, 'command', side_effect=[SimpleNamespace(stdout=state),
                                                              SimpleNamespace(stdout=second)]),
                  patch.object(Path, 'stat', return_value=SimpleNamespace(st_uid=uid)),
                  patch.object(Path, 'read_bytes', return_value=argv)):
                self.assertEqual(trial.running_sha(self.root), expected)
