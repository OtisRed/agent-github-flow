"""Single lease supervisor and fixed personal-Project capability channel."""
import json
import os
import socket
import threading
import stat
from agf.issues.project_gate import Gate
from agf.issues import protected
import subprocess
import sys
import time
from pathlib import Path

from agf.issues.rust_decision import require, _id, _unique

KEY = "rust_direct_repository_id"
EXTRA = "rust_direct_additional_repository_ids"
MULTI_BINARY = Path("/opt/agent-github-flow-mvp/worker-v18/agf-decision-v1")
FLEET_BINARY = Path("/opt/agent-github-flow-mvp/worker-v19/agf-decision-v1")
BINARY = Path("/opt/agent-github-flow-mvp/worker-v16/agf-decision-v1")
FIELDS = ("owner", "repository", "repository_id", "trusted_author_ids", "enrolled_at",
          "project_owner", "project_number", "pr_flow_enabled", "pr_flow_enrolled_at", "pr_flow_app_author_id")


class QueueBusy(Exception):
    """The native worker reported SQLite contention for this turn."""


def selection(config, old, *, postgres_test=False):
    protected.profile(config)
    require(not any(k.startswith("rust_direct") and k not in (KEY, EXTRA, protected.PROFILE) for k in config))
    require(not any(k.startswith(("project_token_", "project_credential_", "credential_profile")) and k != "project_token_path"
                    for k in config))
    require(not any(k.startswith(("project_token_", "project_credential_"))
                    for p in config["projects"] for k in p))
    require(not any(k.startswith("rust_direct") for p in config["projects"] for k in p))
    if EXTRA in config:
        extra = config[EXTRA]
        max_additional = 6 if postgres_test else 5
        require(KEY in config and type(extra) is list and 1 <= len(extra) <= max_additional)
        require(all(_id(repo) for repo in extra))
        require(len(set(extra)) == len(extra) and config[KEY] not in extra)
        for repo in extra:
            matches = [p for p in config["projects"] if p["repository_id"] == repo]
            require(len(matches) == 1 and matches[0].get("status_enabled", True) is True)
    if KEY not in config:
        return None
    repo = config[KEY]
    matches = [p for p in config["projects"] if p["repository_id"] == repo]
    require(sys.platform == "linux" and _id(repo) and old is None and len(matches) == 1
            and matches[0].get("status_enabled", True) is True)
    return repo


def owners(config):
    """Read the selected IDs after validation by selection()."""
    if KEY not in config:
        return ()
    return (config[KEY], *config.get(EXTRA, []))


class Fleet(dict):
    """One scheduling lane. Each child has its own broker and app grants."""

    def wake(self, repo, number):
        return repo in self and self[repo].wake(repo, number)

    def pick(self, rotation, store):
        # Only the process that picked a row can run it. A concurrent wake
        # can change the head between picks. Leave it queued for a fresh turn.
        first = next(iter(self.values()))
        row = first.pick(rotation, store)
        if not row:
            return None
        owner = self.get(row["repository_id"])
        if owner is None or owner is first:
            return row
        current = owner.pick(rotation, store)
        if current and current["repository_id"] == owner.repo:
            return current
        return None

    def close(self):
        from contextlib import ExitStack
        with ExitStack() as stack:
            for worker in self.values():
                stack.callback(worker.close)


def _release_startup_pages():
    # Return unused allocator pages after importing the controller. Never run
    # this in the per-event loop or depend on allocator support for correctness.
    try:
        import ctypes
        trim = ctypes.CDLL(None).malloc_trim
        trim.argtypes = (ctypes.c_size_t,)
        trim.restype = ctypes.c_int
        trim(0)
    except (ImportError, AttributeError, OSError):
        pass


class Direct:
    def __init__(self, state, lock, project, app, pr=None, *, project_token, repositories=(), postgres=None, test_transport=None, test_api_port=None, test_binary=None,
                 project_reader=None, project_reader_persistent=False):
        if postgres is None and (test_api_port is not None or test_binary is not None):
            raise ValueError("Only PostgreSQL can select another worker entry point")
        if postgres is not None and postgres.release and test_api_port is not None:
            raise ValueError("The release worker cannot use a fixture endpoint")
        if test_api_port is not None and (type(test_api_port) is not int or not 1 <= test_api_port <= 65535):
            raise ValueError("Expected a loopback fixture port")
        self.test_binary = test_binary
        self.repo = project["repository_id"]
        self.app, self.pr = app, pr
        self.offset = 0
        self.gate = Gate(state, lock, project, project_token, postgres=postgres,
                         test_transport=test_transport, project_reader=project_reader,
                         project_reader_persistent=project_reader_persistent)
        self.number = None
        setup = {k:project[k] for k in FIELDS if k in project}
        self.channel = threading.Lock()
        self.closed = False
        self.poisoned = False
        identity = self.gate.identity
        setup.update(state_path=str(state), lock_fd=lock,state_dev=identity.st_dev,state_ino=identity.st_ino)
        if len(repositories) > 1:
            require(self.repo in repositories)
            setup["direct_owners"] = list(repositories)
        if postgres is not None:
            setup['state_backend'] = 'postgres-release' if postgres.release else 'postgres'
            if test_api_port is not None:
                setup['lab_port'] = test_api_port
        self.start(setup, lock)
        _release_startup_pages()

    def start(self, setup, lock):
        multi = "direct_owners" in setup
        large = len(setup.get("direct_owners", ())) > 3
        binary = self.test_binary if getattr(self, "test_binary", None) is not None else (
            FLEET_BINARY if large else MULTI_BINARY if multi else BINARY)
        with open(binary, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as image:
            fd = image.fileno()
            m = os.fstat(fd)
            require(stat.S_ISREG(m.st_mode) and m.st_uid in (0, os.geteuid())
                    and not m.st_mode & 0o6022 and m.st_mode & 0o100)
            self.pipe, peer = socket.socketpair()
            with peer:
                postgres = getattr(self.gate, 'postgres', None)
                self.child = subprocess.Popen([f"/proc/self/fd/{fd}", "issue-direct-v16"],
                    cwd="/", env=postgres.environment if postgres is not None else {},
                    start_new_session=True, pass_fds=(fd,lock),
                    stdin=peer, stdout=peer, stderr=subprocess.DEVNULL)
        try:
            require(self.exchange(setup) == {"kind":"ready","repo":self.repo,"version":19 if large else 18 if multi else 16})
        except BaseException:
            self.close()
            raise

    def close(self):
        with self.channel:
            self.closed = True
            self.pipe.close()
        try:
            self.gate.close()
        finally:
            try:
                self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=3)

    def read(self, n):
        data = bytearray()
        while len(data) < n:
            chunk = self.pipe.recv(n-len(data))
            require(chunk)
            data.extend(chunk)
        return data

    def wake(self, repo, number):
        # Only take the fast path if the command lane is idle. During HTTP the
        # existing signed intake must still commit a newer generation immediately.
        if repo != self.repo:
            return False
        require(not self.closed and not self.poisoned)
        if not self.channel.acquire(False):
            self.gate.check_owner()
            return False
        try:
            result = self._exchange(dict(action="wake", repo=repo, number=number,
                                           offset=self.offset, sqlite_busy_v1=True))
            if result == {"kind": "wake-not-started"}:
                self.gate.check_owner()
                return False
            require(result == {"kind": "queued"})
            return True
        finally:
            self.channel.release()

    def exchange(self, cmd):
        with self.channel:
            return self._exchange(cmd)

    def _exchange(self, cmd):
        require(not self.closed and not self.poisoned)
        try:
            return self._roundtrip(cmd)
        except BaseException:
            # No retry or fallback after even a partial send.
            self.poisoned = True
            self.pipe.close()
            raise

    def _roundtrip(self, cmd):
        deadline=time.monotonic()+65
        message=cmd
        for _ in range(10):
            raw=json.dumps(message,separators=(",",":")).encode()
            require(len(raw)<65536 and self.gate.client.project_token.encode() not in raw)
            self.pipe.settimeout(max(0.001,deadline-time.monotonic()))
            self.pipe.sendall(len(raw).to_bytes(4,"big")+raw)
            packet = self.pipe.recv(4096)
            require(packet)
            if len(packet)<4:
                packet += self.read(4-len(packet))
            n=int.from_bytes(packet[:4],"big")
            require(0<n<65536 and time.monotonic()<deadline)
            require(len(packet)<=4+n)
            body = packet[4:]
            if len(body)<n:
                body += self.read(n-len(body))
            result=json.loads(body,object_pairs_hook=_unique)
            require(type(result) is dict)
            if "project" not in result:
                return result
            require(cmd.get("action") in ("run","confirm","park"))
            message=self.gate.handle(result["project"])
        raise ValueError("Frame budget")

    def pick(self, rotation, store):
        result = self.exchange(dict(action="pick", rotation=rotation, offset=self.offset, sqlite_busy_v1=True))
        if result == {"kind": "queue-busy"}:
            self.number = None
            raise QueueBusy()
        if result["kind"] != "picked":
            print("FLOW attention: direct queue unavailable",file=sys.stderr,flush=True)
            return None
        self.pick_metrics = result["rust"]
        row = result["row"]
        self.number=row["issue_number"] if row and row["repository_id"]==self.repo else None
        if row and row["repository_id"] != self.repo:
            return dict(store.get(row["repository_id"],row["issue_number"]),foreground=row["foreground"])
        return row

    def perform(self, action="run", **extra):
        try:
            auth = {"app":[self.app(),int(self.app._expires)]}
            if self.pr:
                auth["pr"] = [self.pr(),int(self.pr._expires)]
        except Exception:
            auth = {}
            print("FLOW attention: direct grant unavailable",file=sys.stderr,flush=True)
        n = extra.get("number",extra.get("key",{}).get("issue_number",self.number))
        self.gate.begin(action,n,extra.get("proof"))
        self.number=None
        command = dict(action=action, auth=auth, offset=self.offset, **extra)
        if action == "run":
            command["sqlite_busy_v1"] = True
        result = self.exchange(command)
        if action == "run" and result == {"kind": "queue-busy"}:
            raise QueueBusy()
        result["broker"]=dict(http=self.gate.pool.calls,mutations=self.gate.pool.writes)
        require(result["kind"] in ("completed","rescan","blocked","waiting","read-failed","write-uncertain",
                                   "awaiting-card","archived","refused"))
        metrics = result.get("rust")
        if metrics and self.gate.postgres is not None:
            keys = ("http", "mutations", "pid")
            require(set(metrics) == {*keys, "postgres"} and metrics["postgres"] is True
                    and all(type(metrics[key]) is int for key in keys))
        elif metrics:
            if action=="run":
                metrics["sql_selects"] += self.pick_metrics["sql_selects"]
            keys = ("http","mutations","sqlite_changes","sql_selects","pid")
            require(set(metrics)==set(keys) and all(type(metrics[k]) is int for k in keys))
        return result

    def stage(self,number):
        require(self.exchange(dict(action="stage",number=number))["kind"]=="staged")

    def park(self,number,proof):
        result=self.perform("park",number=number,proof=proof)
        if result["kind"] == "waiting":
            from agf.archive.policy import ArchivePending
            raise ArchivePending()
        require(result["kind"]=="archived")
        return "archived"
