"""Shared release runtime helpers for the AGF controller deployment executor."""
import fcntl
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agf.deployment.state import SHA, _request
from agf.deployment.project_executor import _trusted_path


UNIT = 'agent-github-flow-mvp.service'
REPOSITORY = 1441717950
RELEASES = Path('/opt/agent-github-flow-mvp/releases')
PIN = Path('/etc/systemd/system/agent-github-flow-mvp.service.d/60-release.conf')
CONFIG = Path('/etc/agent-github-flow-mvp/config.json')
POSTGRES_PROFILE = CONFIG.with_name('postgres-release.json')
POSTGRES_MODE = Path('/etc/agf-controller-executor-postgres.json')
MAX_INPUT = 8192


def load_json(path):
    _trusted_path(str(path))
    with path.open('rb') as stream:
        return json.loads(stream.read(MAX_INPUT + 1))


def command(*args, input_data=None, timeout=20):
    return subprocess.check_output(args, input=input_data, stderr=subprocess.DEVNULL,
                                   timeout=timeout, env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'})


def release(sha):
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError('Invalid release SHA')
    return RELEASES / f'main-{sha}'


def entry(sha):
    return release(sha) / 'src/mvp_service.py'


def postgres_selected():
    """Use only the canonical profile explicitly selected by the operator."""
    try:
        mode = load_json(POSTGRES_MODE)
    except FileNotFoundError:
        if os.path.lexists(POSTGRES_MODE):
            raise ValueError('Invalid PostgreSQL release selector') from None
        return False
    if mode != {'profile': str(POSTGRES_PROFILE)}:
        raise ValueError('Invalid PostgreSQL release selector')
    return True


def controller_arguments(sha):
    base = [str(entry(sha)), 'run', str(CONFIG)]
    if postgres_selected():
        return [*base, '--postgres-release-profile', str(POSTGRES_PROFILE)]
    return base


def running_identity(sha, *, deadline):
    def service():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired('systemctl show', 0)
        return command('systemctl', 'show', UNIT, '-p', 'MainPID',
                       '-p', 'ActiveState', '-p', 'InvocationID', timeout=min(20, remaining))
    before = service()
    fields = dict(line.split('=', 1) for line in before.decode().splitlines())
    pid = int(fields['MainPID'])
    invocation = fields['InvocationID']
    if pid <= 0 or fields['ActiveState'] != 'active' or not invocation:
        return None
    argv = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
    expected = [*map(os.fsencode, controller_arguments(sha)), b'']
    if argv[1:] != expected or service() != before:
        return None
    return pid, invocation



def ready(sha, port, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            instance = running_identity(sha, deadline=deadline)
            if instance is not None:
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    with socket.create_connection(('127.0.0.1', port), timeout=min(1, remaining)):
                        if running_identity(sha, deadline=deadline) == instance and time.monotonic() < deadline:
                            return True
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(max(0, min(0.25, deadline - time.monotonic())))
    return False


def atomic_write(path, contents):
    fd, part = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(part, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(part).unlink(missing_ok=True)


def pin_text(sha):
    arguments = controller_arguments(sha)
    protect_home = 'ProtectHome=tmpfs\n' if '--postgres-release-profile' in arguments else ''
    return (f'[Service]\nExecStart=\nExecStart=/usr/bin/python3 {" ".join(arguments)}\n'
            f'Environment=AGF_RELEASE_SHA={sha}\n{protect_home}').encode()


def check_release(sha):
    _trusted_path(str(entry(sha)))
    for directory, dirs, files in os.walk(release(sha), followlinks=False):
        for name in dirs + files:
            info = (Path(directory) / name).lstat()
            if (info.st_uid != 0 or info.st_mode & 0o022
                    or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
                raise ValueError('Release contains untrusted paths')


def target_request(raw):
    request = json.loads(_request(raw))
    commit = request['commit']
    if (request['repository_id'] != REPOSITORY or request['target'] != 'main'
            or request['id'] not in ('main-' + commit, 'bootstrap-main-' + commit)):
        raise ValueError('Out of pilot scope')
    return request


def result(request, status, observed):
    return {key: request[key] for key in ('id', 'target', 'commit')} | {
        'status': status, 'observed_commit': observed,
    }


def send_reply(action, result):
    # stdout is the activation socket. Buffered print can flush a second time
    # at interpreter shutdown, turning a handled EPIPE into exit status 120.
    remaining = memoryview((json.dumps(result) + '\n').encode('utf-8'))
    fd = sys.stdout.fileno()
    while remaining:
        try:
            count = os.write(fd, remaining)
        except (BrokenPipeError, ConnectionResetError):
            if action not in ('deploy', 'operator-retry-deploy') or result.get('status') != 'succeeded':
                raise
            print('AGF executor: deployment succeeded, client disconnected', file=sys.stderr, flush=True)
            return
        if not count:
            raise OSError('Incomplete executor response')
        remaining = remaining[count:]


def serve_request(state, handle):
    os.umask(0o077)
    raw = sys.stdin.buffer.readline(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT or not raw.endswith(b'\n'):
        raise ValueError('Invalid request framing')
    envelope = json.loads(raw)
    if not isinstance(envelope, dict):
        raise ValueError('Invalid action')
    extra = {'proof'} if envelope.get('action') == 'operator-retry-deploy' else set()
    if (set(envelope) != {'action', 'request'} | extra
            or envelope['action'] not in ('deploy', 'status', 'operator-retry-proof', 'operator-retry-deploy')):
        raise ValueError('Invalid action')
    request = target_request(envelope['request'])
    # The operator owns this directory. The service account has no write access.
    st = state.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077 or state.resolve() != state:
        raise ValueError('Invalid executor state directory')
    fd = os.open(state / 'deploy.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with CONFIG.open(encoding='utf-8') as stream:
            port = json.load(stream)['port']
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid controller port')
        options = {'proof': envelope['proof']} if extra else {}
        result_data = handle(envelope['action'], request, port=port, **options)
        send_reply(envelope['action'], result_data)
    finally:
        os.close(fd)
