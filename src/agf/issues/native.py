"""Private, synchronous v12 broker. One locked controller, one child, no child authority."""
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from agf.controller.store import checkpoint_status
from agf.issues import recovery
from agf.issues.pr_handoff import process_pr_handoff
from agf.issues.rust_decision import _id, _project, _unique, _validate, require
from agf.issues.worker import _defer_read, _intent_intact
from mvp_errors import read_failure
from request_counts import background_reread

KEY = "rust_worker_repository_id"
BINARY = Path("/opt/agent-github-flow-mvp/worker-v12/agf-decision-v1")
TIMEOUT = 0.5


def selection(config, v10):
    require(not any(k.startswith("rust_worker") for p in config["projects"] for k in p))
    require(not any(k.startswith("rust_worker") and k != KEY for k in config))
    if KEY not in config:
        return None
    repo = config[KEY]
    matches = [p for p in config["projects"] if p["repository_id"] == repo]
    require(sys.platform == "linux" and v10 is None and _id(repo) and len(matches) == 1
            and _id(matches[0]["repository_id"]) and matches[0].get("status_enabled", True) is True)
    return repo


class Worker:
    def __init__(self, repo):
        self.repo = repo
        self.child = self.pipe = None

    def close(self):
        if self.pipe is not None:
            self.pipe.close()
            self.pipe = None
        if self.child is not None:
            if self.child.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(self.child.pid, signal.SIGKILL)
            self.child.wait(timeout=2)
            self.child = None

    def start(self):
        if self.child is None or self.child.poll() is not None:
            self.close()
            with open(BINARY, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as image:
                fd = image.fileno()
                m = os.fstat(fd)
                require(stat.S_ISREG(m.st_mode) and m.st_uid in (0, os.geteuid())
                        and not m.st_mode & 0o6022 and m.st_mode & 0o100)
                self.pipe, peer = socket.socketpair()
                with peer:
                    self.child = subprocess.Popen([f"/proc/self/fd/{fd}", "issue-worker-v12"],
                        cwd="/", env={}, start_new_session=True, pass_fds=(fd,),
                        stdin=peer, stdout=peer, stderr=subprocess.DEVNULL)
        self.turn, self.seq = os.urandom(16).hex(), 0

    def _read(self, length, end):
        data = bytearray()
        while len(data) < length:
            self.pipe.settimeout(max(0, end - time.monotonic()))
            part = self.pipe.recv(length - len(data))
            require(part)
            data.extend(part)
        return data

    def ask(self, value, *allowed):
        end = time.monotonic() + TIMEOUT
        raw = json.dumps([self.turn, self.seq, value], separators=(",", ":")).encode("ascii")
        require(len(raw) <= 131072 and self.seq < 14)
        self.pipe.settimeout(TIMEOUT)
        self.pipe.sendall(len(raw).to_bytes(4, "big") + raw)
        n = int.from_bytes(self._read(4, end), "big")
        require(0 < n <= 1024)
        reply = json.loads(self._read(n, end).decode("ascii"), object_pairs_hook=_unique)
        require(time.monotonic() < end and type(reply) is list and len(reply) == 4
                and type(reply[1]) is int and reply[:2] == [self.turn, self.seq] and reply[2] in allowed)
        self.seq += 1
        if reply[2] in ("policy", "block"):
            require(type(reply[3]) is dict and (reply[2] == "block") == (reply[3].get("kind") == "blocked"))
            return reply[3]
        if reply[2].startswith("observe-"):
            require(reply[3] == self.operation)
        elif reply[2] == "backoff":
            require(type(reply[3]) is int and reply[3] in (120, 300))
            self.wait = reply[3]
        else:
            require(reply[3] is None)
        return reply[2]

    def process(self, store, github, row, enrolled, authors, pr_flow, manual=None):
        require(self.repo == store.native_repository == row["repository_id"] == github.repository_id)
        turn = Turn(self, store, github, row)
        with github.invocation_scope():
            if (row.get("error_code") or "").startswith("v12-"):
                try:
                    return recovery.reconcile(turn, authors, pr_flow, manual)
                except ValueError:
                    if manual:
                        raise
                    return {"kind": "rescan"}
            require(manual is None and row["uncertain_since"] is None)
            try:
                self.start()
                return turn.run(enrolled, authors, pr_flow)
            except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError,
                    subprocess.SubprocessError):
                self.close()
                if turn.reserved:
                    return {"kind": "write-uncertain"}
                store.defer(*turn.key, seconds=30)
                return {"kind": "waiting"}


class Turn:
    """No URL, SQL, issue number, credential, post body or file path is chosen by Rust."""
    def __init__(self, worker, store, github, row):
        self.worker, self.ask = worker, worker.ask
        self.store, self.github, self.row = store, github, row
        self.key = row["repository_id"], row["issue_number"]
        self.gen = row["generation"]
        self.reserved = False

    def fresh(self):
        latest = self.store.get(*self.key)
        return (latest and self.gen == latest["generation"]
                and self.gen > max(latest["completed_generation"], latest["blocked_generation"])
                and all(self.row.get(k) == v for k, v in latest.items()))

    def rescan(self):
        self.store.yield_turn(*self.key)
        return {"kind": "rescan"}

    def authorized(self, effect):
        require(self.op["kind"] == effect)
        self.store.arm(self.op)

    def block(self, reason):
        self.store.block(*self.key, self.gen, reason)
        return {"kind": "blocked", "reason": reason}

    def failed(self, stage, exc):
        self.worker.close()
        _defer_read(self.store, *self.key, exc)
        return read_failure(stage, exc)

    def run(self, enrolled, authors, pr):
        if not self.fresh():
            return self.rescan()
        self.pr = pr
        bg = self.row.get("foreground") == 0
        prior = self.row["completed_generation"]
        fast = bg and prior > 0 and self.gen == prior + 1
        self.ask([bg, fast, False, pr is not None, prior > 0], "background" if fast else "read")
        reader = self.github.read_background if fast else self.github.read
        try:
            x = reader(*self.key)
            require(type(x) is dict)
        except Exception as exc:
            return self.failed("snapshot", exc)
        if not self.fresh():
            self.worker.close()
            return self.rescan()
        if x.get("missing_card") is True:
            if prior:
                self.ask("missing", "missing-existing")
                return self.block("existing-card-missing")
            self.ask("missing", "await-card")
            self.store.defer(*self.key)
            return {"kind": "awaiting-card"}
        if x.get("archived_card") is True:
            return self.archive(x)
        frame, seen = _project(x, self.row, enrolled, authors)
        tracked = seen.get(self.row["comment_id"])
        check = checkpoint_status(self.row["comment_id"], self.row["comment_digest"], tracked)
        if check not in ("unchanged", "not-initialized") or tracked and tracked["author_id"] not in authors:
            self.worker.close()
            return self.block("checkpoint-" + ("untrusted" if check == "unchanged" else check))
        d = _validate(self.ask(frame, "policy", "block"), frame, seen)
        if not self.fresh():
            self.worker.close()
            return self.rescan()
        if d["kind"] == "blocked":
            return self.block(d["reason"])
        actions = ("handoff",) if pr is not None else ("settled", "verify", "checkpoint")
        action = self.ask(True, *actions)
        if action == "handoff":
            try:
                result = process_pr_handoff(self.store, self, self.row, x, d, trusted_authors=authors, **pr)
            except Exception as exc:
                return self.failed("pr-handoff", exc)
            if result != "no-change":
                self.ask(False, "handoff-end")
                if result == "legacy-comment-edited":
                    return {"kind": "blocked", "reason": result}
                return {"kind": "write-uncertain" if result == "write-uncertain" else "rescan"}
            action = self.ask(True, "settled", "verify", "checkpoint")
        if action == "settled":
            settled = fast and x["state"] == "CLOSED" and x["status"] == "done"
            require(settled or d["kind"] == "no-change")
            proof = x.get("scan_version") if settled and not x.get("latest_reopen") and not self.row["comment_id"] else None
            self.store.complete(*self.key, self.gen, scan_version=proof)
            return {"kind": "completed"}
        return self.project(x, d, authors, action, bg, pr is not None)

    # Narrow gateway used only by the original Python PR handoff implementation.
    def read(self, repo, number):
        require((repo, number) == self.key)
        self.snapshot = self.github.read(*self.key)
        return self.snapshot

    def read_pr_candidates(self, number):
        require(number == self.key[1])
        self.candidates = self.github.read_pr_candidates(number)
        return self.candidates

    def post_flow(self, number, text):
        require(number == self.key[1])
        proof = recovery.binding(self.snapshot, "handoff", text, self.pr["app_author_id"], self.candidates)
        self.op = self.store.reserve_native(self.row, "handoff", binding=proof)
        require(self.op)
        self.reserved = True
        self.authorized("handoff")
        try:
            self.github.post_flow(number, text)
        except Exception as exc:
            self.store.record(self.op, "uncertain", delay=recovery.delay(exc))
            raise
        self.store.record(self.op, "receipt")
        self.reserved = False

    def project(self, x, d, authors, action, background, pr):
        target = d["status"]
        matched = x["status"] == target
        require(action == ("checkpoint" if matched and background else "verify"))
        try:
            with background_reread("verify-checkpoint" if matched else "verify-status"):
                fresh = (self.github.read_checkpoint(*self.key, x) if action == "checkpoint"
                         else self.github.read(*self.key))
        except Exception as exc:
            return self.failed("verify-snapshot", exc)
        if fresh != x or not self.fresh():
            self.ask(False, "rescan")
            return self.rescan()
        if not matched:
            self.ask(True, "reserve")
            self.op = self.store.reserve_native(self.row, "status", d, binding=recovery.binding(x, "status", target))
            if not self.op:
                self.ask(False, "rescan")
                return self.rescan()
            self.reserved = True
            self.ask(True, "write")
            self.authorized("status")
            try:
                self.github.set_status(*self.key, target)
                self.ask(True, "confirm")
                with background_reread("confirm-status"):
                    seen = self.github.read(*self.key)
            except Exception as exc:
                self.store.record(self.op, "uncertain", delay=recovery.delay(exc))
                self.worker.close()
                return {"kind": "write-uncertain"}
            pending = self.store.get(*self.key)
            if (not _intent_intact(pending, seen, authors) or seen.get("status") != target
                    or seen.get("archived_card") is not False or recovery.card(seen) != self.op["card"]):
                self.ask(False, "uncertain")
                return {"kind": "write-uncertain"}
            self.ask(True, "commit")
            self.store.record(self.op, "receipt")
            if pr and target in ("agent-ready", "review"):
                self.store.enqueue_now(*self.key)
        self.ask(True, "complete")
        # The legacy OPEN/done case asks for recheck without an event ID.
        # Yield for a fresh read instead of losing work to an invalid completion.
        if d.get("recheck") and not d.get("reopen_id"):
            return self.rescan()
        self.store.complete(*self.key, self.gen, comment_id=d.get("comment_id"),
                            comment_digest=d.get("comment_digest"), reopen_id=d.get("reopen_id"),
                            recheck=d.get("recheck", False),
                            workspace_ready=target == "agent-ready" and x["state"] == "OPEN")
        return {"kind": "completed"}

    def archive(self, x):
        if x.get("state") == "CLOSED":
            self.ask("archived-closed", "close-archive")
            self.store.complete(*self.key, self.gen)
            return {"kind": "completed"}
        if x.get("state") != "OPEN":
            self.ask("archive-conflict", "hold")
            return self.block("archived-card-uncertain")
        self.ask("archived-open", "verify-archive")
        try:
            with background_reread("verify-unarchive"):
                fresh = self.github.read(*self.key)
        except Exception as exc:
            return self.failed("unarchive", exc)
        if fresh != x or not self.fresh():
            self.ask(False, "rescan")
            return self.rescan()
        self.ask(True, "reserve-archive")
        self.op = self.store.reserve_native(self.row, "archive", binding=recovery.binding(x, "archive", False))
        if not self.op:
            self.ask(False, "rescan")
            return self.rescan()
        self.reserved = True
        self.ask(True, "unarchive")
        self.authorized("archive")
        try:
            self.github.unarchive(*self.key)
            self.ask(True, "confirm-archive")
            with background_reread("confirm-unarchive"):
                seen = self.github.read(*self.key)
        except Exception as exc:
            self.store.record(self.op, "uncertain", delay=recovery.delay(exc))
            self.worker.close()
            return {"kind": "write-uncertain"}
        if (seen.get("archived_card") is not False or seen.get("item_id") != x.get("item_id")
                or seen.get("project_id") != x.get("project_id")):
            self.ask(False, "uncertain")
            return {"kind": "write-uncertain"}
        self.ask(True, "archive-complete")
        self.store.record(self.op, "receipt")
        return self.rescan()
