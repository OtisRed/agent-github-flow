"""Process-local GitHub cooldowns and allowlisted HTTP diagnostics."""
import math
import re
import sys
import threading
import time
from contextlib import contextmanager

from mvp_errors import GitHubRequestError


class Credential(str):
    def __new__(cls, value, kind):
        if kind not in ('app-auth', 'app-installation', 'project-pat'):
            raise ValueError('Unknown GitHub credential kind')
        result = super().__new__(cls, value)
        result.kind = kind
        return result


def is_confirmed_rate_limit(error):
    """Distinguish a known limit from a permission error or server delay."""
    return isinstance(error, GitHubRequestError) and (
        error.category in ("http-429", "rate-deferred", "graphql-rate-limit")
        or (error.category == "http-403" and error.retry_seconds is not None)
    )


def header_integer(headers, name):
    value = headers.get(name, '')
    return int(value) if isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value) else None


class RateLimits:
    def __init__(self, *, clock=time.time, monotonic=time.monotonic):
        self.clock, self.monotonic = clock, monotonic
        self.lock = threading.Lock()
        self.cooldowns = {}
        self.probes = set()
        self.last_log = {}

    def _keys(self, token, resource):
        kind = token.kind if isinstance(token, Credential) else None
        return ((kind, 'all'), (kind, resource)) if kind else ()

    def _check(self, keys, now):
        wait = max((self.cooldowns.get(key, (0, 0))[0] - now for key in keys), default=0)
        if wait > 0 or any(key in self.probes for key in keys):
            raise GitHubRequestError('rate-deferred', retry_seconds=max(5, math.ceil(wait)))

    def app_delay(self):
        """Time before App REST work can start, independent of Project PAT."""
        with self.lock:
            now = self.monotonic()
            keys = (("app-installation", "core"), ("app-installation", "all"),
                    ("app-auth", "core"), ("app-auth", "all"))
            return max(max(0, self.cooldowns.get(k, (0, 0))[0] - now,
                           1 if k in self.probes else 0) for k in keys)

    def issue_reads_paused(self):
        """All status clients share the installation and Project budgets."""
        with self.lock:
            now = self.monotonic()
            return any(self.cooldowns.get(key, (0, 0))[0] > now or key in self.probes
                       for key in (('app-installation', 'core'), ('app-installation', 'all'),
                                   ('project-pat', 'core'), ('project-pat', 'graphql'),
                                   ('project-pat', 'all'), ('app-auth', 'core'), ('app-auth', 'all')))

    def check(self, token, resource):
        with self.lock:
            self._check(self._keys(token, resource), self.monotonic())

    @contextmanager
    def attempt(self, token, resource):
        keys = self._keys(token, resource)
        with self.lock:
            self._check(keys, self.monotonic())
            previous = {key: self.cooldowns[key] for key in keys if key in self.cooldowns}
            self.probes.update(previous)
        try:
            yield
        finally:
            with self.lock:
                for key, cooldown in previous.items():
                    self.probes.remove(key)
                    if self.cooldowns.get(key) == cooldown:
                        del self.cooldowns[key]

    def response(self, token, resource, status, headers, *, rate_error=False):
        kind = token.kind if isinstance(token, Credential) else 'unclassified'
        remaining = header_integer(headers, 'X-RateLimit-Remaining')
        limit = header_integer(headers, 'X-RateLimit-Limit')
        used = header_integer(headers, 'X-RateLimit-Used')
        reset = header_integer(headers, 'X-RateLimit-Reset')
        retry = header_integer(headers, 'Retry-After')
        reported = headers.get('X-RateLimit-Resource')
        if reported not in ('core', 'graphql', 'search', 'code_search'):
            reported = resource
        primary = remaining == 0
        limited = primary or status == 429 or retry is not None or rate_error
        classification = 'primary' if primary else 'secondary' if limited else 'unclassified'
        with self.lock:
            now = self.monotonic()
            wait = None
            if limited:
                key = (kind, resource if primary else 'all')
                deadline, streak = self.cooldowns.get(key, (0, 0))
                fallback = min(900, 60 * 2 ** min(streak, 4))
                reset_delay = math.ceil(reset - self.clock()) if primary and reset is not None else 0
                explicit = max(retry or 0, reset_delay)
                delay = explicit + 1 if explicit > 0 else fallback
                wait = max(delay, math.ceil(deadline - now))
                if kind != 'unclassified':
                    self.cooldowns[key] = (now + wait, streak + 1)
            log_key = (kind, reported, status, classification)
            if limited or now - self.last_log.get(log_key, -60) >= 60:
                self.last_log[log_key] = now
                fields = {'status': status, 'credential': kind, 'resource': reported,
                          'classification': classification, 'limit': limit, 'remaining': remaining,
                          'used': used, 'reset': reset, 'retry_after': retry, 'defer_seconds': wait}
                print('FLOW GitHub API: ' + ' '.join(f'{name}={value}' for name, value in fields.items()
                                                     if value is not None), file=sys.stderr, flush=True)
        return wait


rate_limits = RateLimits()


def explicit_limit_message(raw):
    return b'exceeded a secondary rate limit' in raw.lower() or b'api rate limit exceeded' in raw.lower()
