import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import agf.deployment.controller_executor as executor
import agf.deployment.release_runtime as pilot

original_ready = pilot.ready


def request(sha, issue=328):
    return {'id': 'main-' + sha, 'repository_id': pilot.REPOSITORY, 'target': 'main',
            'commit': sha, 'changes': [f'issue-{issue}']}


def archive(name='src/mvp_service.py', kind=tarfile.REGTYPE):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w') as tar:
        entry = tarfile.TarInfo(name)
        entry.type = kind
        payload = b'print("ready")\n' if kind == tarfile.REGTYPE else b''
        entry.size = len(payload)
        entry.linkname = '/etc/passwd' if kind == tarfile.SYMTYPE else ''
        tar.addfile(entry, io.BytesIO(payload))
    return out.getvalue()


class ExecutorLayoutTests(unittest.TestCase):
    def test_helpers_resolve_to_the_installed_release_entry_points(self):
        src = Path(__file__).resolve().parents[1] / 'src'
        with patch.object(pilot, 'postgres_selected', return_value=False), \
                patch.object(pilot, '_trusted_path') as trusted, patch.object(pilot, 'command') as command:
            for name in ('deployment_archive.py', 'deployment_attestation.py'):
                with self.subTest(helper=name):
                    script = src / name
                    self.assertTrue(script.is_file())
                    executor.helper(name, b'fixture', timeout=1)
                    trusted.assert_called_with(str(script))
                    command.assert_called_with('runuser', '-u', 'agent-flow', '--', '/usr/bin/python3',
                                               '-B', str(script), str(pilot.CONFIG),
                                               input_data=b'fixture', timeout=1)


class RuntimeReadinessTests(unittest.TestCase):
    def setUp(self):
        self.sha = 'b' * 40
        self.process_sha = self.sha
        self.pid = 52
        self.invocation = 'a' * 32
        self.clock = 0.0
        self.enterContext(patch.object(pilot, 'postgres_selected', return_value=False))
        self.enterContext(patch.object(pilot, 'command', side_effect=self.service))
        self.enterContext(patch.object(Path, 'read_bytes', autospec=True, side_effect=self.cmdline))
        self.enterContext(patch.object(pilot.time, 'monotonic', side_effect=lambda: self.clock))
        self.enterContext(patch.object(pilot.time, 'sleep', side_effect=self.advance_clock))
        self.connect = self.enterContext(
            patch.object(pilot.socket, 'create_connection', return_value=nullcontext())
        )

    def service(self, *args, timeout):
        self.assertEqual(args[:3], ('systemctl', 'show', pilot.UNIT))
        self.assertGreater(timeout, 0)
        return f'MainPID={self.pid}\nActiveState=active\nInvocationID={self.invocation}\n'.encode()

    def cmdline(self, path):
        self.assertEqual(path, Path('/proc') / str(self.pid) / 'cmdline')
        return b'\0'.join((b'/usr/bin/python3', os.fsencode(pilot.entry(self.process_sha)),
                           b'run', os.fsencode(pilot.CONFIG), b''))

    def advance_clock(self, seconds):
        self.clock += seconds

    def test_confirms_one_successful_probe_for_a_stable_matching_instance(self):
        self.assertTrue(pilot.ready(self.sha, 4300, 1))
        self.connect.assert_called_once_with(('127.0.0.1', 4300), timeout=1)

    def test_retries_after_pid_or_invocation_changes_during_a_successful_probe(self):
        for attribute, changed in (('pid', 53), ('invocation', 'c' * 32)):
            with self.subTest(attribute=attribute):
                original = getattr(self, attribute)
                self.connect.reset_mock()
                self.clock = 0.0

                def connect(*_args, **_kwargs):
                    setattr(self, attribute, changed)
                    return nullcontext()

                self.connect.side_effect = connect
                try:
                    self.assertTrue(pilot.ready(self.sha, 4300, 1))
                    self.assertEqual(self.connect.call_count, 2)
                finally:
                    setattr(self, attribute, original)

    def test_successful_port_probe_cannot_confirm_a_process_with_the_wrong_sha(self):
        def connect(*_args, **_kwargs):
            self.process_sha = 'c' * 40
            return nullcontext()

        self.connect.side_effect = connect
        self.assertFalse(pilot.ready(self.sha, 4300, 1))
        self.connect.assert_called_once_with(('127.0.0.1', 4300), timeout=1)


class ControllerExecutorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pin = self.root / 'pin'
        self.baseline = 'a' * 40
        handover = self.root / 'handover.json'
        self.enterContext(patch.multiple(executor, STATE=self.root, HANDOVER=handover))
        self.enterContext(patch.multiple(pilot, PIN=self.pin, RELEASES=self.root,
                                         POSTGRES_MODE=self.root / 'postgres-selector.json'))
        self.pin.write_bytes(pilot.pin_text(self.baseline))
        self.enterContext(patch.object(pilot, '_trusted_path'))
        self.enterContext(patch.object(pilot, 'check_release'))
        self.command = self.enterContext(patch.object(pilot, 'command'))
        self.ready = self.enterContext(patch.object(pilot, 'ready', return_value=True))
        self.authorization = b'{"confirmed":true}'
        self.package = archive()
        self.archive_sha = None
        self.helper = self.enterContext(patch.object(executor, 'helper', side_effect=self.fetch))

    def fetch(self, name, data, *, timeout, output=None):
        if name == 'deployment_attestation.py':
            if json.loads(data).get('purpose') == 'retry-in-flight':
                return b'{"in_flight":false}'  # synthetic ledger without an operator retry
            return self.authorization
        message = json.loads(data)
        self.assertEqual(message['ref'], 'main')
        sha = self.archive_sha or message['request']['commit']
        output.write((sha + '\n').encode() + self.package)

    def execute(self, sha, action='deploy', *, issue=328):
        return executor.execute(action, request(sha, issue), port=4300)

    def test_adopts_exact_existing_deployment_without_starting_or_fetching(self):
        sha = self.baseline
        with self.assertRaises(RuntimeError):
            self.execute(sha, 'status')
        executor.HANDOVER.write_text(json.dumps(request(sha)))
        with self.assertRaises(RuntimeError):
            self.execute(sha, 'status', issue=99)
        adopted = self.execute(sha, 'status')
        executor.HANDOVER.unlink()
        self.assertEqual(self.execute(sha, 'status'), adopted)
        self.assertEqual(adopted['observed_commit'], sha)
        self.command.assert_not_called()
        self.helper.assert_not_called()

    def test_two_releases_and_readback_without_restarting_or_fetching_again(self):
        first, second = 'b' * 40, 'c' * 40
        for sha in first, second:
            with self.subTest(sha=sha):
                result = self.execute(sha)
                self.assertEqual(result['observed_commit'], sha)
                self.assertEqual(self.execute(sha, 'status'), result)
                self.assertEqual(self.execute(sha), result)
                self.assertTrue(pilot.entry(sha).is_file())
                self.assertEqual(stat.S_IMODE(pilot.entry(sha).parent.stat().st_mode), 0o755)
        self.assertEqual(self.command.call_count, 4)
        self.assertEqual(self.helper.call_count, 4)
        self.assertEqual(json.loads((self.root / (second + '.json')).read_bytes())['baseline'], first)
        self.assertTrue((self.root / (first + '.json')).is_file())
        with self.assertRaises(ValueError):
            self.execute(second, 'status', issue=99)
        with self.assertRaises(RuntimeError):
            self.execute(first, 'status')

    def test_install_grants_read_and_traverse_only_inside_the_release(self):
        stage = self.root / 'stage'
        nested = stage / 'src' / 'package'
        nested.mkdir(parents=True)
        for directory in (stage, nested.parent, nested):
            directory.chmod(0o700)
        entry = nested / '__init__.py'
        entry.write_bytes(b'')
        entry.chmod(0o644)
        private = self.root / 'private'
        private.mkdir(mode=0o700)
        private.chmod(0o700)
        sha = 'b' * 40

        executor.install(stage, sha)

        release = pilot.release(sha)
        self.assertFalse(stage.exists())
        for directory in (release, release / 'src', release / 'src' / 'package'):
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((release / entry.relative_to(stage)).stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)

    def test_rollback_restores_the_most_recent_release(self):
        first, second = 'b' * 40, 'c' * 40
        self.execute(first)
        self.ready.side_effect = lambda sha, *_: sha != second
        result = self.execute(second)
        self.assertEqual((result['status'], result['observed_commit']), ('failed', first))
        self.assertEqual(executor.current_pin(), first)
        self.assertEqual(self.execute(second, 'status'), result)
        self.assertEqual(self.command.call_count, 6)

    def test_distinct_stage_limits_and_timeout_restore_baseline(self):
        for stage, limit in [('daemon-reload', 60), ('restart', 120)]:
            with self.subTest(stage=stage):
                self.command.reset_mock()
                output = io.StringIO()

                def timeout_on_first_stage(*args, timeout):
                    if args[1] == stage and not getattr(output, 'timed_out', False):
                        self.assertEqual(timeout, limit)
                        output.timed_out = True
                        raise subprocess.TimeoutExpired(args, timeout)

                self.command.side_effect = timeout_on_first_stage
                sha = ('b' if stage == 'daemon-reload' else 'c') * 40
                with patch.object(executor.sys, 'stderr', output):
                    result = self.execute(sha)
                self.assertEqual((result['status'], result['observed_commit']), ('failed', self.baseline))
                self.assertEqual(executor.current_pin(), self.baseline)
                self.assertIn(f'phase=candidate stage={stage} result=timeout', output.getvalue())
                self.assertIn('phase=rollback stage=readiness result=ok', output.getvalue())
                self.ready.assert_any_call(self.baseline, 4300, 25)

    def test_readiness_does_not_confirm_a_probe_completed_after_its_deadline(self):
        clock = [0]

        def running_identity(sha, *, deadline):
            self.assertEqual(deadline, 25)
            clock[0] += 15
            return 52, 'a' * 32

        ready = self.ready
        with patch.object(pilot, 'ready', wraps=original_ready), patch.object(pilot, 'running_identity', side_effect=running_identity), \
                patch.object(pilot.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(pilot.socket, 'create_connection') as connect, patch.object(pilot.time, 'sleep'):
            self.assertFalse(pilot.ready(self.baseline, 4300, 25))
            connect.assert_called_once_with(('127.0.0.1', 4300), timeout=1)
        ready.assert_not_called()

    def test_status_recovers_success_if_interrupted_before_final_receipt(self):
        sha = 'b' * 40
        self.command.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.execute(sha)
        with self.assertRaises(RuntimeError):
            self.execute(sha)
        result = self.execute(sha, 'status')
        self.assertEqual((result['status'], result['observed_commit']), ('succeeded', sha))
        self.assertEqual(self.command.call_count, 1)

    def test_rollback_intent_keeps_candidate_from_being_reported_as_success(self):
        sha = 'b' * 40
        self.ready.side_effect = lambda commit, *_: commit == self.baseline
        real_write = pilot.atomic_write

        def interrupt_before_restoring_pin(path, contents):
            if path == self.pin and contents == pilot.pin_text(self.baseline):
                raise KeyboardInterrupt
            real_write(path, contents)

        with patch.object(pilot, 'atomic_write', side_effect=interrupt_before_restoring_pin):
            with self.assertRaises(KeyboardInterrupt):
                self.execute(sha)
        self.ready.side_effect = None
        with self.assertRaises(RuntimeError):
            self.execute(sha, 'status')
        self.assertEqual(executor.current_pin(), sha)
        self.assertEqual(self.command.call_count, 2)

    def test_failed_rollback_activation_stays_rollback_until_baseline_is_observed(self):
        sha = 'b' * 40
        baseline_down = False

        def ready(commit, *_):
            nonlocal baseline_down
            if commit == sha:
                baseline_down = True
                return False
            return commit == self.baseline and not baseline_down

        self.ready.side_effect = ready
        output = io.StringIO()
        with patch.object(executor.sys, 'stderr', output):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.execute(sha)
        self.assertIn('phase=candidate stage=readiness result=timeout', output.getvalue())
        self.assertIn('phase=rollback stage=restart result=ok', output.getvalue())
        self.assertIn('phase=rollback stage=readiness result=timeout', output.getvalue())
        self.assertEqual(executor.current_pin(), self.baseline)
        receipt = self.root / (sha + '.json')
        self.assertEqual(json.loads(receipt.read_bytes())['status'], 'rollback')
        self.assertEqual(self.command.call_count, 4)
        self.assertEqual(self.helper.call_count, 2)

        with self.assertRaisesRegex(RuntimeError, '^Attempt requires reconciliation$'):
            self.execute(sha, 'status')
        self.assertEqual(json.loads(receipt.read_bytes())['status'], 'rollback')

        baseline_down = False
        result = self.execute(sha, 'status')
        self.assertEqual((result['status'], result['observed_commit']), ('failed', self.baseline))
        self.assertEqual(json.loads(receipt.read_bytes())['status'], 'failed')
        self.assertEqual(self.execute(sha, 'status'), result)
        self.assertEqual(self.command.call_count, 4)
        # Each historical failed reply adds one read-only in-flight ledger check.
        self.assertEqual(self.helper.call_count, 4)

    def test_mismatched_archive_and_stale_attestation_do_not_publish_or_restart(self):
        self.archive_sha = '0' * 40
        first, second = 'b' * 40, 'c' * 40
        self.assertEqual(self.execute(first)['status'], 'failed')
        self.archive_sha = None
        self.authorization = b'{"confirmed":false}'
        self.assertEqual(self.execute(second)['status'], 'failed')
        self.assertEqual(executor.current_pin(), self.baseline)
        self.assertFalse(pilot.release(first).exists())
        self.assertFalse(pilot.release(second).exists())
        self.command.assert_not_called()

    def test_link_and_traversal_are_rejected(self):
        for sha, payload in [('b' * 40, archive(kind=tarfile.SYMTYPE)),
                             ('c' * 40, archive('../outside'))]:
            self.package = payload
            self.assertEqual(self.execute(sha)['status'], 'failed')
            self.assertFalse(pilot.release(sha).exists())
        self.command.assert_not_called()


class ReleaseMetadataTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX file modes required")
    def test_check_release_rejects_group_writable_file_in_tree(self):
        from types import SimpleNamespace

        sha = "a" * 40
        with tempfile.TemporaryDirectory() as directory:
            releases = Path(directory)
            tree = releases / ("main-" + sha)
            source = tree / "src"
            source.mkdir(parents=True)
            tree.chmod(0o755)
            source.chmod(0o755)
            entry = source / "mvp_service.py"
            nested = source / "fixture.py"
            for file in (entry, nested):
                file.write_bytes(b"# synthetic\n")
                file.chmod(0o644)

            lstat = Path.lstat

            def root_owned(path):
                info = lstat(path)
                if not path.is_relative_to(tree):
                    return info
                return SimpleNamespace(st_uid=0, st_mode=info.st_mode)

            with patch.object(pilot, "RELEASES", releases), \
                    patch.object(pilot, "_trusted_path") as trusted_entry, \
                    patch.object(Path, "lstat", root_owned):
                pilot.check_release(sha)
                trusted_entry.assert_called_once_with(str(entry))
                nested.chmod(0o664)
                with self.assertRaisesRegex(ValueError, "^Release contains untrusted paths$"):
                    pilot.check_release(sha)


class TargetRequestTests(unittest.TestCase):
    def test_only_agf_main_is_in_scope(self):
        good = request('b' * 40)
        for bad in ({**good, 'repository_id': 5}, {**good, 'target': 'smoke'}):
            with self.assertRaises(ValueError):
                pilot.target_request(bad)
