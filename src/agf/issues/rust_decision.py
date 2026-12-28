"""Optional single-repository issue policy. No adapter, config or store enters IPC."""
import hashlib
import json
import os
import selectors
import signal
import stat
import subprocess
import sys
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path

from agf.controller.store import checkpoint_status, comment_digest
from agf.issues.decision import STATUSES, _date, _id, has_flow_marker, parse_flow

KEY = "rust_decision_repository_id"
BINARY = Path("/opt/agent-github-flow-mvp/decision-v10/agf-decision-v1")
COUNTS = Counter()
LIMIT = 131072
TIMEOUT = 0.25


def require(ok):
    if not ok:
        raise ValueError("invalid decision bridge")


def selection(config):
    projects = config["projects"]
    require(not any(k.startswith("rust_decision") for p in projects for k in p))
    require(not any(k.startswith("rust_decision") and k != KEY for k in config))
    if KEY not in config:
        return None
    require(hasattr(os, "pidfd_open"))
    chosen = config[KEY]
    matches = [p for p in projects if p.get("repository_id") == chosen]
    require(_id(chosen) and len(matches) == 1 and _id(matches[0]["repository_id"])
            and matches[0].get("status_enabled", True) is True)
    return chosen


def _exchange(proc, raw, end):
    data = bytearray()
    pending = memoryview(raw)
    with selectors.DefaultSelector() as poll:
        for stream, flag in ((proc.stdin, selectors.EVENT_WRITE), (proc.stdout, selectors.EVENT_READ)):
            os.set_blocking(stream.fileno(), False)
            poll.register(stream, flag)
        while poll.get_map():
            require(time.monotonic() < end)
            for key, _ in poll.select(max(0, end - time.monotonic())):
                if key.fileobj is proc.stdin:
                    pending = pending[os.write(key.fd, pending):]
                    if not pending:
                        poll.unregister(proc.stdin)
                        proc.stdin.close()
                else:
                    chunk = os.read(key.fd, 1025 - len(data))
                    if not chunk:
                        poll.unregister(proc.stdout)
                    data.extend(chunk)
                    require(len(data) <= 1024)
        # Observe exit before reaping so the process group ID cannot be reused.
        with os.fdopen(os.pidfd_open(proc.pid), "rb", buffering=0) as pid:
            poll.register(pid, selectors.EVENT_READ)
            require(poll.select(max(0, end - time.monotonic())) and time.monotonic() < end)
    return bytes(data)


def _call(raw):
    require(len(raw) <= LIMIT)
    end = time.monotonic() + TIMEOUT
    with open(BINARY, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as image:
        fd = image.fileno()
        m = os.fstat(fd)
        require(stat.S_ISREG(m.st_mode) and m.st_uid in (0, os.geteuid())
                and not m.st_mode & 0o6022 and m.st_mode & 0o100)
        with subprocess.Popen([f"/proc/self/fd/{fd}", "issue-decision-v1"], cwd="/", env={},
                              pass_fds=(fd,), start_new_session=True, stdin=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, stdout=subprocess.PIPE) as proc:
            try:
                out = _exchange(proc, raw, end)
            finally:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
        require(proc.returncode == 0 and time.monotonic() < end)
    return out


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def _project(x, row, enrolled, authors):
    require(x["complete"] is True and x["state"] in ("OPEN", "CLOSED")
            and (x["status"] is None or x["status"] in STATUSES)
            and type(authors) is frozenset and authors and all(map(_id, authors)))
    comments = x["comments"]
    require(type(comments) is list and len(comments) <= 1024)
    seen, rows = {}, []
    for c in comments:
        i, a, body = c["id"], c["author_id"], c["body"]
        require(_id(i) and i not in seen and _id(a) and type(body) is str)
        seen[i] = c
        # Existing grammar only: never send prose, raw timestamps or identities of authors.
        token = (parse_flow(body) or False) if a in authors and has_flow_marker(body) else None
        first, last = _date(c["created_at"]), _date(c["updated_at"])
        require(first <= last)
        rows.append([i, a in authors, first.isoformat(), last.isoformat(), token])
    r, old = x.get("latest_reopen"), row["reopen_id"]
    require(old is None or _id(old))
    if r is not None:
        require(_id(r["id"]))
        r = [r["id"], _date(r["created_at"]).isoformat()]
    frame = [1, os.urandom(16).hex(), x["state"], x.get("status"), _date(x["created_at"]).isoformat(),
             _date(enrolled).isoformat(), r, old, rows]
    return frame, seen


def _validate(d, frame, seen):
    _, _, state, status, created, boundary, reopen, old, rows = frame
    require(type(d) is dict)
    kind = d["kind"]
    def block(reason):
        require(d == {"kind": "blocked", "reason": reason})
        return d
    if old is not None and (not reopen or _date(reopen[1]) <= _date(boundary)):
        return block("reopen-history-missing")
    if state == "CLOSED":
        require(d == {"kind": "target", "status": "done"})
        return d
    if created == boundary:
        return block("ambiguous-issue-boundary")
    if reopen and _date(reopen[1]) > _date(boundary):
        if reopen[0] != old:
            require(_id(d.get("reopen_id")) and d.get("recheck") is True and
                    d == dict(kind="target", status="needs-design", reopen_id=reopen[0], recheck=True))
            return d
        boundary = reopen[1]
    if status == "done":
        require(d.get("recheck") is True and d == dict(kind="target", status="needs-design", recheck=True))
        return d
    signals = [(_date(t), i, token) for i, trusted, t, _, token in rows if trusted and token is not None]
    floor = _date(boundary)
    if any(t == floor for t, _, _ in signals):
        return block("ambiguous-comment-boundary")
    last = max((v for v in signals if v[0] > floor), default=None)
    if last:
        _, i, target = last
        if not target or target == "done":
            return block("open-issue-cannot-be-done" if target else "invalid-flow-comment")
        require(_id(d.get("comment_id"))
                and d == dict(kind="target", status=target, comment_id=i))
        d["comment_digest"] = comment_digest(seen[i]["body"], seen[i]["updated_at"])
    elif kind == "no-change":
        require(len(d) == 1 and _date(created) <= floor)
    else:
        require(d == dict(kind="target", status="needs-design") and _date(created) > floor)
    return d


def checked(x, row, enrolled, authors):
    try:
        frame, seen = _project(x, row, enrolled, authors)
        tracked = seen.get(row["comment_id"])
        continuity = checkpoint_status(row["comment_id"], row["comment_digest"], tracked)
        if continuity in ("missing", "changed"):
            return dict(kind="blocked", reason="checkpoint-" + continuity)
        require(continuity in ("unchanged", "not-initialized"))
        if tracked and tracked["author_id"] not in authors:
            return dict(kind="blocked", reason="checkpoint-untrusted")
        raw = json.dumps(frame, separators=(",", ":")).encode("ascii")
        reply = json.loads(_call(raw).decode("ascii"), object_pairs_hook=_unique)
        require(type(reply) is list and len(reply) == 3 and type(reply[0]) is int
                and reply[:2] == [1, hashlib.sha256(raw).hexdigest()])
        result = _validate(reply[2], frame, seen)
        COUNTS["accepted"] += 1
        print("FLOW issue-decision-v1 accepted", file=sys.stderr, flush=True)
        return result
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, subprocess.SubprocessError):
        COUNTS["deferred"] += 1
        print("FLOW issue-decision-v1 deferred", file=sys.stderr, flush=True)
        return None
