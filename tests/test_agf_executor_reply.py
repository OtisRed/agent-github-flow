import json
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
import agf.deployment.release_runtime as pilot


class ExecutorReplyTests(unittest.TestCase):
    def test_interpreter_exit_after_peer_disconnect(self):
        # Exercise real CPython shutdown, including any pending stdout flush.
        program = """
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import agf.deployment.release_runtime as pilot

def handle(action, request, *, port):
    print('handling', file=sys.stderr)
    if sys.argv[1] == 'storage-error':
        raise BrokenPipeError('before reply')
    return pilot.result(request, sys.argv[1], request['commit'])

with tempfile.TemporaryDirectory() as tmp:
    # Only the ownership assertion needs a stand-in when CI runs unprivileged.
    root = Path(tmp).resolve()
    class State(type(root)):
        def stat(self, **kwargs):
            return SimpleNamespace(st_uid=0, st_mode=root.stat().st_mode)

    state = State(root)
    pilot.CONFIG = root / 'config.json'
    pilot.CONFIG.write_text('{"port":4300}')
    try:
        pilot.serve_request(state, handle)
    except OSError:
        sys.exit(1)
"""
        sha = 'a' * 40
        request = dict(id='main-' + sha, repository_id=pilot.REPOSITORY, target='main',
                       commit=sha, changes=['issue-619'])
        for action, status, expected in [('deploy', 'succeeded', 0), ('deploy', 'failed', 1),
                                         ('status', 'succeeded', 1), ('deploy', 'storage-error', 1)]:
            with self.subTest(action=action, status=status):
                sender, peer = socket.socketpair()
                peer.close()
                with sender:
                    result = subprocess.run([sys.executable, '-B', '-c', program, status],
                                            input=(json.dumps(dict(action=action, request=request)) + '\n').encode(),
                                            cwd=SRC, stdout=sender, stderr=subprocess.PIPE, timeout=10)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(result.stderr.count(b'handling'), 1)
                self.assertNotIn(b'Traceback', result.stderr)
                self.assertNotIn(sha.encode(), result.stderr)
                self.assertNotIn(b'BrokenPipeError', result.stderr)
                self.assertEqual(b'client disconnected' in result.stderr, expected == 0)

    def test_partial_writes_preserve_framing_and_failure(self):
        result = {'status': 'failed', 'id': 'test'}
        output = bytearray()

        def write(fd, data):
            output.extend(data[:3])
            return len(data[:3])

        with patch.object(pilot.os, 'write', side_effect=write):
            pilot.send_reply('deploy', result)
        self.assertEqual(output, (json.dumps(result) + '\n').encode())

    def test_unrelated_io_errors_still_fail(self):
        for error in (PermissionError(), OSError('write failed'), 0):
            with patch.object(pilot.os, 'write', side_effect=[error]), self.assertRaises(OSError):
                pilot.send_reply('deploy', {'status': 'succeeded'})
