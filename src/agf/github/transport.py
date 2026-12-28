"""Bounded GitHub requests with shared per-credential rate limits."""

import json
import re
import ssl
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from mvp_errors import GitHubRequestError
from mvp_rate_limits import explicit_limit_message, header_integer, rate_limits
from request_counts import measure


API = "https://api.github.com"
MAX_RESPONSE = 8_000_000
_context_lock = Lock()
_context = None


def _tls_context():
    """Share only TLS settings. Restart the controller after changing trusted CAs."""
    global _context
    with _context_lock:
        if _context is None:
            context = ssl.create_default_context()
            # Match HTTPSConnection's default protocol when supplying our own context.
            if ssl.HAS_ALPN:
                context.set_alpn_protocols(["http/1.1"])
            _context = context
        return _context


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def request(path, token, *, body=None):
    """Perform one bounded request without retries or exposing failures."""
    if (not isinstance(path, str) or not path.startswith("/") or path.startswith("//")
            or not isinstance(token, str) or not token or re.search(r"[\s\x00-\x1f\x7f]", token)):
        raise ValueError("Invalid GitHub request")
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(API + path, data=data, headers={"Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2026-03-10"}, method="GET" if data is None else "POST")
    resource = 'graphql' if path == '/graphql' else 'search' if path.startswith('/search/') else 'core'
    with measure(token, resource), rate_limits.attempt(token, resource):
        return _send(req, token, resource)


def _send(req, token, resource):
    try:
        opener = build_opener(_NoRedirect(), HTTPSHandler(context=_tls_context()))
        with opener.open(req, timeout=10) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError("GitHub response too large")
            if not raw and response.status in (201, 202, 204):
                return None, response.headers.get("Link")
            result = json.loads(raw)
            if resource == 'graphql' and isinstance(result, dict) and isinstance(result.get('errors'), list):
                if any(isinstance(item, dict) and item.get('type') == 'RATE_LIMITED' for item in result['errors']):
                    delay = rate_limits.response(token, resource, response.status, response.headers, rate_error=True)
                    raise GitHubRequestError('graphql-rate-limit', retry_seconds=delay)
            return result, response.headers.get("Link")
    except HTTPError as exc:
        code = exc.code
        delay = None
        if code in (403, 429):
            explicit = False
            if code == 403 and exc.fp is not None:
                try:
                    explicit = explicit_limit_message(exc.read(4096))
                except OSError:
                    pass
            delay = rate_limits.response(token, resource, code, exc.headers or {}, rate_error=explicit)
        if code in (401, 403, 404, 429):
            category = 'http-' + str(code)
        elif type(code) is int and 400 <= code < 500:
            category = 'http-4xx'
        elif type(code) is int and 500 <= code < 600:
            category = 'http-5xx'
            delay = header_integer(exc.headers or {}, 'Retry-After')
        else:
            category = 'http-other'
        raise GitHubRequestError(category, retry_seconds=delay) from None
    except URLError as exc:
        raise GitHubRequestError('timeout' if isinstance(exc.reason, TimeoutError) else 'network') from None
    except TimeoutError:
        raise GitHubRequestError('timeout') from None
    except OSError:
        raise GitHubRequestError('network') from None
    except (ValueError, UnicodeError):
        raise GitHubRequestError('invalid-data') from None
