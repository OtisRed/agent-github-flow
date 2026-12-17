"""Bounded aggregate diagnostics for the shared GitHub transport."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
import sys

from mvp_errors import GitHubRequestError
from mvp_rate_limits import Credential

_scope = ContextVar("github_work", default=("other", 0))
_lock = Lock()
_counts = Counter()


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
        with _lock:
            _counts[(*_scope.get(), kind, resource, result)] += 1


def report():
    with _lock:
        rows = _counts.copy()
        _counts.clear()
    for (work, repo, kind, resource, result), count in sorted(rows.items()):
        deferred = result == "rate-deferred"
        print(f"FLOW requests: work={work} repo={repo} credential={kind} resource={resource} "
              f"result={result} attempts={0 if deferred else count} deferred={count if deferred else 0}",
              file=sys.stderr, flush=True)
