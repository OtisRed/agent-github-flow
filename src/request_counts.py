"""Bounded aggregate diagnostics for the shared GitHub transport."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic_ns, thread_time_ns
import sys

from mvp_errors import GitHubRequestError
from mvp_rate_limits import Credential

_scope = ContextVar("github_work", default=("other", 0))
_lock = Lock()
_counts = Counter()
_step = ContextVar("worker_step", default=None)
_checkpoint_read = ContextVar("checkpoint_read", default=None)
_steps = {}
_background_steps = {}
_background_rereads = {}
_checkpoint_reads = {}
_project_card_reads = {}
_REREAD_REASONS = frozenset({
    "verify-checkpoint", "verify-status", "confirm-status",
    "verify-unarchive", "confirm-unarchive", "verify-handoff-issue", "verify-handoff-prs", "stale-scan-hint",
})
_OUTCOMES = frozenset({"completed", "rescan", "read-failed", "waiting", "blocked", "write-uncertain",
                       "awaiting-card", "idle"})


class _Step:
    __slots__ = ("scope", "attempts", "deferred", "outcome", "snapshots", "write_attempted", "rereads")

    def __init__(self, scope):
        self.scope = scope
        self.attempts = self.deferred = 0
        self.outcome = "other"
        self.snapshots = 0
        self.write_attempted = False
        self.rereads = []

    def finish(self, result):
        kind = result.get("kind") if isinstance(result, dict) else None
        self.outcome = kind if isinstance(kind, str) and kind in _OUTCOMES else "other"


@contextmanager
def worker_step(work, repo):
    """Record one finished worker step; exceptions are recorded as outcome=error and re-raised."""
    work = work if work in ("event", "background") else "other"
    repo = repo if type(repo) is int and repo > 0 else 0
    step = _Step((work, repo))
    saved = _step.set(step)
    try:
        with request_scope(work, repo):
            yield step
    except BaseException:
        step.outcome = "error"
        raise
    finally:
        _step.reset(saved)
        with _lock:
            key = (*step.scope, step.outcome)
            count, attempts, deferred = _steps.get(key, (0, 0, 0))
            _steps[key] = (count + 1, attempts + step.attempts, deferred + step.deferred)
            if work == "background":
                key = (repo, step.outcome, step.write_attempted)
                count, attempts, deferred, snapshots = _background_steps.get(key, (0, 0, 0, 0))
                _background_steps[key] = (
                    count + 1, attempts + step.attempts, deferred + step.deferred, snapshots + step.snapshots,
                )
                for reason, path, sent, postponed, elapsed in step.rereads:
                    key = (repo, reason, step.outcome)
                    count, attempts, deferred, elapsed_ns = _background_rereads.get(key, (0, 0, 0, 0))
                    _background_rereads[key] = (count + 1, attempts + sent, deferred + postponed, elapsed_ns + elapsed)
                    if path is not None:
                        key = (repo, path, step.outcome)
                        count, attempts, deferred, elapsed_ns = _checkpoint_reads.get(key, (0, 0, 0, 0))
                        _checkpoint_reads[key] = (count + 1, attempts + sent, deferred + postponed,
                                                  elapsed_ns + elapsed)


def _background_step():
    step = _step.get()
    if step is not None and step.scope[0] == "background" and step.scope == _scope.get():
        return step
    return None


@contextmanager
def background_reread(reason):
    """Measure a non-nested repeat read within the current background step."""
    step = _background_step()
    if step is None or reason not in _REREAD_REASONS:
        yield
        return
    attempts, deferred = step.attempts, step.deferred
    started = monotonic_ns()
    path = None
    saved = _checkpoint_read.set("unknown" if reason == "verify-checkpoint" else None)
    try:
        yield
        path = _checkpoint_read.get()
    except BaseException:
        if reason == "verify-checkpoint":
            path = "incomplete"
        raise
    finally:
        _checkpoint_read.reset(saved)
        step.rereads.append((reason, path, step.attempts - attempts, step.deferred - deferred,
                             monotonic_ns() - started))


def record_checkpoint_path(path):
    if _checkpoint_read.get() is not None and _background_step() is not None:
        _checkpoint_read.set(path)


def record_snapshot_read():
    """Count a logical attempt at a complete issue snapshot."""
    step = _background_step()
    if step is not None:
        step.snapshots += 1


def record_write_attempt():
    """Mark a step that requested a mutation, even when transport defers it."""
    step = _background_step()
    if step is not None:
        step.write_attempted = True


@contextmanager
def request_scope(work, repo):
    if work not in ("scan", "background", "event", "archive", "admission", "dependabot", "promotion", "deployment"):
        work = "other"
    saved = _scope.set((work, repo if type(repo) is int and repo > 0 else 0))
    try:
        yield
    finally:
        _scope.reset(saved)


@contextmanager
def measure(token, resource):
    kind = token.kind if isinstance(token, Credential) else "unclassified"
    result = "error"
    try:
        yield
        result = "ok"
    except GitHubRequestError as exc:
        result = exc.category
        raise
    finally:
        scope, step = _scope.get(), _step.get()
        with _lock:
            _counts[(*scope, kind, resource, result)] += 1
        if step is not None and step.scope == scope:
            if result == "rate-deferred":
                step.deferred += 1
            else:
                step.attempts += 1


@contextmanager
def project_card_read(repo):
    """Measure finished broker lookups by route, without retaining issue data."""
    route = "error"

    def record(path):
        nonlocal route
        route = path

    started = thread_time_ns()
    try:
        yield record
    finally:
        cpu_ns = thread_time_ns() - started
        with _lock:
            key = (repo, route)
            count, total = _project_card_reads.get(key, (0, 0))
            _project_card_reads[key] = (count + 1, total + cpu_ns)


def report():
    with _lock:
        rows = _counts.copy()
        _counts.clear()
        steps = dict(_steps)
        _steps.clear()
        background = _background_steps.copy()
        _background_steps.clear()
        rereads = _background_rereads.copy()
        _background_rereads.clear()
        checkpoint = _checkpoint_reads.copy()
        _checkpoint_reads.clear()
        project_reads = dict(_project_card_reads)
        _project_card_reads.clear()
    for (work, repo, kind, resource, result), count in sorted(rows.items()):
        deferred = result == "rate-deferred"
        print(f"FLOW requests: work={work} repo={repo} credential={kind} resource={resource} "
              f"result={result} attempts={0 if deferred else count} deferred={count if deferred else 0}",
              file=sys.stderr, flush=True)
    for (work, repo, outcome), (count, attempts, deferred) in sorted(steps.items()):
        print(f"FLOW worker-steps: work={work} repo={repo} outcome={outcome} "
              f"steps={count} attempts={attempts} deferred={deferred}", file=sys.stderr, flush=True)

    for (repo, outcome, write_attempted), (count, attempts, deferred, snapshots) in sorted(background.items()):
        write = "attempted" if write_attempted else "none"
        print(f"FLOW background-steps: repo={repo} outcome={outcome} write={write} "
              f"steps={count} attempts={attempts} deferred={deferred} snapshots={snapshots}",
              file=sys.stderr, flush=True)
    for (repo, reason, outcome), (count, attempts, deferred, elapsed_ns) in sorted(rereads.items()):
        print(f"FLOW background-rereads: repo={repo} reason={reason} outcome={outcome} "
              f"reads={count} attempts={attempts} deferred={deferred} elapsed_ms={elapsed_ns / 1_000_000:.3f}",
              file=sys.stderr, flush=True)
    for (repo, path, outcome), (count, attempts, deferred, elapsed_ns) in sorted(checkpoint.items()):
        print(f"FLOW checkpoint-reads: repo={repo} path={path} outcome={outcome} "
              f"reads={count} attempts={attempts} deferred={deferred} elapsed_ms={elapsed_ns / 1_000_000:.3f}",
              file=sys.stderr, flush=True)

    for (repo, route), (count, cpu_ns) in sorted(project_reads.items()):
        print(f"FLOW project-card-reads: repo={repo} route={route} reads={count} cpu_ns={cpu_ns}",
              file=sys.stderr, flush=True)
