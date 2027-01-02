"""Versioned AGF main executor. Install from a reviewed, root-owned release."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path, PurePosixPath

from agf.deployment.config import POSTGRES_FLAG
import agf.deployment.release_runtime as runtime


STATE = Path('/var/lib/agf-controller-executor')
HANDOVER = Path('/etc/agf-controller-executor-handover.json')
HISTORY = 'operator-retry-history'
MAX_ARCHIVE = 100 * 1024 * 1024
TIMEOUT = 740
RELOAD_TIMEOUT = 60
RESTART_TIMEOUT = 120
READINESS_TIMEOUT = 25
FAILURES = (OSError, RuntimeError, ValueError, subprocess.SubprocessError, tarfile.TarError)
PIN_SHA = re.compile(rb'(?m)^Environment=AGF_RELEASE_SHA=([a-f0-9]{40})$')


def current_pin():
    runtime._trusted_path(str(runtime.PIN))
    contents = runtime.PIN.read_bytes()
    match = PIN_SHA.search(contents)
    if match is None:
        raise ValueError('Missing managed release pin')
    sha = match[1].decode()
    if contents != runtime.pin_text(sha):
        raise ValueError('Unexpected managed release pin')
    return sha


def helper(name, data, *, timeout, output=None):
    # Resolve the helper in this installed executor release, never in a candidate.
    script = Path(__file__).resolve().parents[2] / name
    runtime._trusted_path(str(script))
    args = ('runuser', '-u', 'agent-flow', '--', '/usr/bin/python3', '-B',
            str(script), str(runtime.CONFIG))
    if runtime.postgres_selected():
        args += (POSTGRES_FLAG,)
    if output is None:
        return runtime.command(*args, input_data=data, timeout=timeout)
    subprocess.run(args, input=data, stdout=output, stderr=subprocess.DEVNULL,
                   check=True, timeout=timeout, env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'})


def unpack(stream, root):
    names = set()
    expanded = 0
    with tarfile.open(fileobj=stream, mode='r|') as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if (path.is_absolute() or not path.parts or '..' in path.parts
                    or '\\' in member.name or path in names or len(names) >= 10000):
                raise ValueError('Unsafe release path')
            names.add(path)
            destination = root.joinpath(*path.parts)
            if member.isdir():
                destination.mkdir(mode=0o755, parents=True, exist_ok=True)
                continue
            expanded += member.size
            if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or member.sparse is not None or member.size < 0 or expanded > MAX_ARCHIVE:
                raise ValueError('Unsafe release entry')
            destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            with archive.extractfile(member) as source, destination.open('xb') as target:
                shutil.copyfileobj(source, target)
                os.fchmod(target.fileno(), 0o755 if member.mode & 0o111 else 0o644)
                target.flush()
                os.fsync(target.fileno())


@contextmanager
def prepare(request):
    sha = request['commit']
    destination = runtime.release(sha)
    runtime._trusted_path(str(destination.parent), directory=True)
    if destination.exists() or destination.is_symlink():
        raise ValueError('An unreceipted release already exists')
    data = json.dumps({'request': request, 'ref': 'main'}).encode()
    with tempfile.TemporaryFile(dir=STATE) as archive:
        helper('deployment_archive.py', data, timeout=TIMEOUT, output=archive)
        if archive.tell() > MAX_ARCHIVE + 41:
            raise ValueError('Oversized archive')
        archive.seek(0)
        if archive.read(41) != (sha + '\n').encode():
            raise ValueError('Archive SHA mismatch')
        stage = Path(tempfile.mkdtemp(prefix='.agf-stage-', dir=destination.parent))
        try:
            unpack(archive, stage)
            if not (stage / 'src/mvp_service.py').is_file():
                raise ValueError('Missing release entry point')
            # The install and pin are separate. Journal intent before publishing
            # the release; an interruption after that point requires readback.
            stage.chmod(0o755)
            yield stage
        finally:
            if stage.exists():
                shutil.rmtree(stage)


def attest(request, *, proof=None):
    data = runtime._request(request)
    if proof is not None:
        data = json.dumps({'purpose': 'operator-retry', 'request': request, 'proof': proof})
    approved = helper('deployment_attestation.py', data.encode(), timeout=75)
    if json.loads(approved) != {'confirmed': True}:
        raise ValueError('Deployment authorization changed')


def retry_in_flight(request):
    """Ask the ledger (read-only) whether a used failed-route retry owns this request.

    Any helper failure or reply other than an exact boolean is treated as in
    flight, so the historical failed receipt is withheld (fail closed).
    """
    data = json.dumps({'purpose': 'retry-in-flight', 'request': request}).encode()
    try:
        reply = json.loads(helper('deployment_attestation.py', data, timeout=10))
    except FAILURES + (TypeError, KeyError):
        return True
    if not isinstance(reply, dict) or set(reply) != {'in_flight'} or type(reply['in_flight']) is not bool:
        return True
    return reply['in_flight']


def observe(sha, port):
    return current_pin() == sha and runtime.ready(sha, port, 2)


def run_stage(phase, name, limit, action):
    started = time.monotonic()
    outcome = 'failed'
    try:
        action()
    except subprocess.TimeoutExpired:
        outcome = 'timeout'
        raise
    else:
        outcome = 'ok'
    finally:
        elapsed = time.monotonic() - started
        print(f'AGF executor: phase={phase} stage={name} result={outcome} '
              f'seconds={elapsed:.2f} limit={limit}', file=sys.stderr, flush=True)


def activate(sha, port, phase):
    def confirm():
        if not runtime.ready(sha, port, READINESS_TIMEOUT):
            raise subprocess.TimeoutExpired('controller-readiness', READINESS_TIMEOUT)

    run_stage(phase, 'daemon-reload', RELOAD_TIMEOUT,
              lambda: runtime.command('systemctl', 'daemon-reload', timeout=RELOAD_TIMEOUT))
    run_stage(phase, 'restart', RESTART_TIMEOUT,
              lambda: runtime.command('systemctl', 'restart', runtime.UNIT, timeout=RESTART_TIMEOUT))
    run_stage(phase, 'readiness', READINESS_TIMEOUT, confirm)


def retry_proof(request, receipt, port):
    """Proof bound to the root-owned failed receipt and the observed pinned baseline."""
    if not receipt.exists():
        raise RuntimeError('No failed receipt for operator retry')
    saved = runtime.load_json(receipt)
    history = STATE / HISTORY / (request['commit'] + '.failed.json')
    if not isinstance(saved, dict) or history.exists() or history.is_symlink():
        raise RuntimeError('Attempt is not a confirmed rollback')
    baseline = saved.get('baseline')
    if (set(saved) != {'request', 'baseline', 'status'} or saved['request'] != request
            or saved['status'] != 'failed' or not isinstance(baseline, str) or baseline == request['commit']
            or current_pin() != baseline or not observe(baseline, port)):
        raise RuntimeError('Attempt is not a confirmed rollback')
    runtime.check_release(baseline)
    evidence = hashlib.sha256(json.dumps({'receipt': saved, 'pin': baseline}, sort_keys=True,
                                         separators=(',', ':')).encode()).hexdigest()
    return {'request': request, 'status': 'rolled-back-repeatable', 'baseline': baseline, 'evidence': evidence}


def preserve_failed(receipt, commit):
    """Durable separate copy of the original failed receipt; exists at most once per SHA."""
    history = STATE / HISTORY
    history.mkdir(mode=0o700, exist_ok=True)
    runtime._trusted_path(str(history), directory=True)
    data = receipt.read_bytes()
    fd = os.open(history / (commit + '.failed.json'), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    sync_directory(history)
    sync_directory(STATE)


def execute(action, request, *, port, proof=None):
    commit = request['commit']
    baseline = current_pin()
    if request['id'].startswith('bootstrap-'):
        if action == 'status' and request['changes'] == [] and commit == baseline and observe(baseline, port):
            return runtime.result(request, 'succeeded', baseline)
        raise ValueError('Invalid bootstrap query')

    receipt = STATE / (commit + '.json')

    def persist(status, previous, retry=None):
        saved = {'request': request, 'baseline': previous, 'status': status}
        runtime.atomic_write(receipt, json.dumps(saved | ({'retry': retry} if retry else {})).encode())

    if action == 'operator-retry-proof':
        return retry_proof(request, receipt, port)
    if action == 'operator-retry-deploy':
        # Recheck under the executor lock before any change. A repeated or
        # concurrent request finds the receipt already marked and cannot restart.
        if proof != retry_proof(request, receipt, port):
            raise ValueError('Operator retry proof changed')
        destination = runtime.release(commit)
        installed = destination.exists() or destination.is_symlink()
        if installed:
            runtime.check_release(commit)
        with (nullcontext(None) if installed else prepare(request)) as stage:
            attest(request, proof=proof)
            if current_pin() != baseline or not observe(baseline, port):
                raise RuntimeError('Baseline changed')
            preserve_failed(receipt, commit)
            retry = proof['evidence']
            persist('running', baseline, retry)
            if stage is not None:
                try:
                    install(stage, commit)
                except FAILURES:
                    if not observe(baseline, port):
                        raise
                    persist('failed', baseline, retry)
                    return runtime.result(request, 'failed', baseline)
        return switch(request, baseline, port, lambda status: persist(status, baseline, retry))

    if receipt.exists():
        saved = runtime.load_json(receipt)
        previous = saved['baseline']
        retry = saved.get('retry')
        runtime.release(previous)
        if saved['request'] != request:
            raise ValueError('Request differs from the receipt')
        status = saved['status']
        if status == 'running' and action == 'status' and observe(commit, port):
            status = 'succeeded'
            persist(status, previous, retry)
        if status == 'rollback' and action == 'status' and observe(previous, port):
            status = 'failed'
            persist(status, previous, retry)
        if status == 'failed' and retry is None and retry_in_flight(request):
            # The original unmarked failure was consumed by an operator retry
            # that has not yet taken this lock. Send no reply; a legacy
            # scheduler then leaves the attempt in progress.
            raise RuntimeError('Historical failure superseded by an operator retry')
        observed = {'succeeded': commit, 'failed': previous}.get(status)
        if observed and observe(observed, port):
            return runtime.result(request, status, observed)
        raise RuntimeError('Attempt requires reconciliation')
    if action == 'status' and baseline == commit and HANDOVER.exists():
        handover = runtime.target_request(runtime.load_json(HANDOVER))
        if handover == request and observe(commit, port):
            runtime.check_release(commit)
            persist('succeeded', commit)
            return runtime.result(request, 'succeeded', commit)
    if action != 'deploy' or baseline == commit or not observe(baseline, port):
        raise RuntimeError('No confirmed attempt or healthy baseline')
    runtime.check_release(baseline)

    try:
        with prepare(request) as stage:
            attest(request)
            if not observe(baseline, port):
                raise RuntimeError('Baseline changed')
            persist('running', baseline)
            install(stage, commit)
    except FAILURES:
        print('AGF executor: package or admission failed', file=sys.stderr, flush=True)
        if not observe(baseline, port):
            raise
        persist('failed', baseline)
        return runtime.result(request, 'failed', baseline)
    return switch(request, baseline, port, lambda status: persist(status, baseline))


def switch(request, baseline, port, persist):
    commit = request['commit']
    try:
        runtime.atomic_write(runtime.PIN, runtime.pin_text(commit))
        activate(commit, port, 'candidate')
    except FAILURES:
        print('AGF executor: candidate start failed, restoring baseline', file=sys.stderr, flush=True)
        persist('rollback')
        runtime.atomic_write(runtime.PIN, runtime.pin_text(baseline))
        activate(baseline, port, 'rollback')
        status, observed = 'failed', baseline
    else:
        status, observed = 'succeeded', commit
    persist(status)
    return runtime.result(request, status, observed)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def install(stage, commit):
    for directory, _, _ in os.walk(stage, topdown=False):
        # The service account needs to list and traverse the published code.
        # The verified root-owned release remains writable only by root.
        os.chmod(directory, 0o755)
        sync_directory(directory)
    os.rename(stage, runtime.release(commit))
    sync_directory(stage.parent)
    runtime.check_release(commit)


if __name__ == '__main__':
    try:
        runtime.serve_request(STATE, execute)
    except FAILURES + (TypeError, KeyError):
        # Keep payloads and credentials out of stdout and the journal.
        raise SystemExit(1)