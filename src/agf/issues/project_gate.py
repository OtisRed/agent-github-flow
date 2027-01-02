"""In-controller capability for a personal board. Never forwards a credential."""
from contextlib import closing
from hashlib import sha256
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
from agf.github.transport import _tls_context
import time

from agf.archive.policy import ARCHIVE_MUTATION
from agf.issues.decision import STATUSES, _date
from agf.issues.rust_decision import require, _id, _unique
from agf.issues.project_reader import ProjectReader
from mvp_errors import GitHubRequestError
from mvp_github import GitHub, PROJECT_ID_QUERY, STATUS_MUTATION, UNARCHIVE_MUTATION
from mvp_rate_limits import rate_limits
from request_counts import project_card_read
from agf.issues.protected import memory_token


class _Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(),default)

    def get_all(self, key, default):
        return self.links if key.lower()=="link" else default


_NAME = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_CONTROL = re.compile(rb"[\x00-\x08\x0a-\x1f\x7f]")
_DECODER = json.JSONDecoder(object_pairs_hook=_unique)


class _Response(http.client.HTTPResponse):
    """Strict HTTP/1.x subset for this fixed origin. Keep stdlib body/TLS handling."""
    def begin(self):
        if self.headers is not None:
            return
        version, status, reason = self._read_status()
        require(version in ("HTTP/1.0","HTTP/1.1") and 200<=status<=599)
        self.version = 11 if version=="HTTP/1.1" else 10
        self.status = self.code = status
        self.reason = reason.strip()
        headers = _Headers()
        headers.links = []
        budget = 131072
        for _ in range(101):
            line = self.fp.readline(65537)
            budget -= len(line)
            require(budget>=0 and len(line)<=65536 and line.endswith(b"\r\n"))
            if line==b"\r\n":
                break
            key,sep,value = line[:-2].partition(b":")
            require(sep and _NAME.fullmatch(key) and not _CONTROL.search(value))
            key = key.decode("ascii").lower()
            value = value.strip(b" \t").decode("latin1")
            if key=="link":
                headers.links.append(value)
            if key in headers and (key.startswith("x-ratelimit-") or key in
                    ("content-length","transfer-encoding","retry-after","connection","content-encoding")):
                raise ValueError("Ambiguous HTTP header")
            headers[key] = value
        else:
            raise ValueError("Header count")
        self.headers = self.msg = headers
        length = headers.get("content-length")
        transfer = headers.get("transfer-encoding")
        require(headers.get("content-encoding","identity").lower()=="identity")
        self.chunked = transfer is not None
        self.chunk_left = None
        if self.chunked:
            require(self.version==11 and transfer.lower()=="chunked" and length is None)
            self.length = None
        else:
            require(length and length.isascii() and length.isdigit() and len(length)<=10)
            self.length = int(length)
        self.will_close = self.version!=11 or "close" in headers.get("connection","").lower()


class Pool:
    """One origin, no proxy/redirect, no automatic retry, bounded response."""
    # GitHub closed idle connections after 30 s on the pilot host.
    # Retire the socket before sending anything, including a mutation.
    MAX_IDLE_SECONDS = 20

    def __init__(self):
        self.conn = http.client.HTTPSConnection("api.github.com", timeout=10, context=_tls_context())
        self.conn.set_debuglevel(0)
        self.last_read = None
        self.begin()

    def begin(self, limit=128):
        self.conn.response_class = _Response
        self.limit = limit
        self.calls = self.writes = self.bytes = self.retry = 0
        self.deadline = time.monotonic() + (45 if limit == 128 else 300)

    def __call__(self, path, token, *, body=None, raw_page=False):
        require(path.startswith(("/users/", "/repos/", "/graphql")) and token
                and self.calls < self.limit and time.monotonic() < self.deadline and not self.retry)
        resource_name = "graphql" if path == "/graphql" else "core"
        if raw_page:
            require(resource_name == "core" and body is None and path.startswith("/users/") and "/items?" in path)
        with rate_limits.attempt(token, resource_name):
            self.calls += 1
            if body and body.get("query") in (STATUS_MUTATION, ARCHIVE_MUTATION, UNARCHIVE_MUTATION):
                self.writes += 1
            try:
                if self.last_read is not None and time.monotonic() - self.last_read >= self.MAX_IDLE_SECONDS:
                    self.conn.close()
                self.conn.request("POST" if body is not None else "GET", path,
                                  None if body is None else json.dumps(body).encode(),
                                  {"Authorization": "Bearer "+token, "X-GitHub-Api-Version": "2026-03-10",
                                   "User-Agent": "agent-github-flow",
                                   "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
                r = self.conn.getresponse()
                length = r.length
                require((length is not None and 0 <= length <= 8000000) or r.chunked)
                raw = r.read(8000001)
                self.last_read = time.monotonic()
                self.bytes += len(raw)
                require((length is None or len(raw) == length) and len(raw) <= 8000000
                        and self.bytes <= (16000000 if self.limit == 128 else 64000000))
                if r.status != 200:
                    delay = rate_limits.response(token, resource_name, r.status, r.headers,
                                                 rate_error=r.status in (403,429))
                    self.retry = delay or 0
                    raise GitHubRequestError("http-"+str(r.status),retry_seconds=delay)
                link = ",".join(r.headers.get_all("Link",[])) or None
                if raw_page:
                    self.retry = rate_limits.response(token, resource_name, r.status, r.headers, rate_error=False) or 0
                    return raw, link
                result = _DECODER.decode(raw.decode("utf-8"))
                if path.startswith("/users/") and isinstance(result,list) and len(result)==100:
                    require(r.headers.get("Link"))
                errors = result.get("errors") if isinstance(result,dict) else None
                limited = any(e.get("type") == "RATE_LIMITED" for e in errors or [])
                self.retry = rate_limits.response(token,resource_name,r.status,r.headers,rate_error=limited) or 0
                if limited:
                    raise GitHubRequestError("graphql-rate-limit",retry_seconds=self.retry)
                return result, link
            except Exception:
                self.last_read = None
                self.conn.close()
                raise


def make_client(project, token, app, pool):
    return GitHub(**{k:project[k] for k in ("repository_id","owner","repository","project_owner","project_number")},
                  project_token=token, app_token=app, transport=pool)


def digest(value):
    return sha256(json.dumps(value,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


class Gate:
    def __init__(self, state, lock, project, token, *, postgres=None, test_transport=None,
                 project_reader=None, project_reader_persistent=False):
        isolated = postgres is not None and not postgres.release
        if isolated != callable(test_transport) or (not isolated and test_transport is not None):
            raise ValueError("Projects transport does not match the PostgreSQL profile")
        self.state, self.lock = Path(state), lock
        self.postgres = postgres
        self.repo = project["repository_id"]
        self.pool = Pool()
        self.client = make_client(project, token, lambda: None, test_transport if isolated else self.pool)
        self.identity = os.stat(self.state,follow_symlinks=False)
        self.project_reader = (ProjectReader(project_reader, persistent=project_reader_persistent)
                               if project_reader is not None else None)
        self.fixture_transport = test_transport

    def close(self):
        try:
            if self.project_reader is not None:
                self.project_reader.close()
        finally:
            self.pool.conn.close()

    def begin(self, action, number, proof=None):
        self.pool.begin()
        self.number, self.action, self.proof = number, action, proof
        self.matched = False
        self.latest = None
        self.used = self.failed = False

    def _active_card_in_rust(self, number, issue):
        def fetch(path, token):
            if self.fixture_transport is not None:
                rows, link = self.fixture_transport(path, token)
                return json.dumps(rows).encode(), link
            return self.pool(path, token, raw_page=True)

        return self.project_reader.read(self.client, number, issue, fetch, self.pool.deadline)

    def read(self, issue, created):
        client, n = self.client, self.number
        require(isinstance(issue,str) and 0<len(issue)<=256)
        _date(created)
        with project_card_read(self.repo) as record_path:
            card = client._find_card(n, issue, verify_hint=True, record_path=record_path,
                                     full_read=self._active_card_in_rust if self.project_reader else None)
        if card is None:
            project = client._graphql(PROJECT_ID_QUERY,dict(owner=client.project_owner,number=client.project_number))
            require(project["user"]["projectV2"]["id"])
            self.latest = None
            return {"missing_card":True}
        c = card["content"]
        require(c["number"]==n and c["node_id"]==issue and card["content_type"]=="Issue"
                and c["repository_url"].casefold()==f"https://api.github.com/repos/{client.owner}/{client.repository}".casefold())
        pid,field,options,status = client._read_project_card(card,issue)
        archived = card["archived_at"] is not None
        if archived:
            _date(card["archived_at"])
        else:
            require(_id(card["id"]) and isinstance(card["project_url"],str))
            client._card_locator = (issue,card["id"],card["node_id"],card["project_url"])
        latest = (issue,pid,card["node_id"],created,field,options,status,card["archived_at"])
        self.matched = latest == self.latest
        if self.matched and list(options)==list(self.latest[5]):
            # Only compress the result of a NEW complete observation in this turn.
            return True
        self.latest = latest
        # Rust gets opaque identities and state, not field values, paths or option IDs.
        return dict(project_id=pid,item_id=card["node_id"],archived_card=archived,archived_at=card["archived_at"],
                    status=status,field_digest=digest([field,options]))

    def check_owner(self):
        require(os.path.samestat(os.fstat(self.lock),os.stat(str(self.state)+".lock",follow_symlinks=False))
                and os.path.samestat(self.identity,os.stat(self.state,follow_symlinks=False)))
        # Refuse a dropped lock even if its inode has not changed.
        with open(str(self.state)+".lock","rb") as probe:
            try:
                fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            else:
                raise ValueError("Lost controller lease")

    def read_operation(self, identity, rev):
        if self.postgres is not None:
            return self.postgres.operation(self.repo, self.number, identity, rev)
        # Independent, read-only authorization check. Rust owns every journal update.
        with closing(sqlite3.connect(self.state.absolute().as_uri()+"?mode=ro",uri=True,timeout=0.35)) as db:
            return db.execute("""SELECT payload,generation,error_code FROM native_ops JOIN issues
                ON repo=repository_id AND num=issue_number WHERE repo=? AND num=? AND id=? AND revision=?""",
                (self.repo,self.number,identity,rev)).fetchone()

    def commit(self, identity, rev):
        require(self.action in ("run","park") and not self.used and self.latest and self.matched)
        self.used = True
        self.check_owner()
        row = self.read_operation(identity, rev)
        require(row)
        op=json.loads(row[0])
        issue,pid,item,created,field,options,status,archived = self.latest
        kind=op["kind"]
        require(op["version"]==14 and op["phase"]=="sent" and op["attempt"]==0 and op["id"]==identity
                and rev==op["revision"]==2 and row[2]=="v14-"+kind
                and op["card"]==digest([issue,pid,item,created]) and (kind=="park")== (self.action=="park"))
        params=dict(project=pid,item=item)
        if kind=="status":
            target=op["target"]
            require(target in STATUSES and target!=status and archived is None)
            params.update(field=field,value=dict(singleSelectOptionId=options[target]))
            query,key,slot=STATUS_MUTATION,"updateProjectV2ItemFieldValue","projectV2Item"
        elif kind=="archive":
            require(archived is not None)
            query,key,slot=UNARCHIVE_MUTATION,"unarchiveProjectV2Item","item"
        else:
            require(kind=="park" and status=="done" and archived is None and self.proof["item"]==item
                    and self.proof["issue"]==issue and self.proof["project"]==pid)
            query,key,slot=ARCHIVE_MUTATION,"archiveProjectV2Item","item"
        if row[1] > op["generation"]:
            # This exact armed operation was refused before any mutation call.
            return dict(refused="stale-generation", id=identity, revision=rev, generation=row[1])
        require(op["generation"] == row[1])
        result=self.client._graphql(query,params)
        require(result[key][slot]["id"]==item)
        return True

    def handle(self, request):
        try:
            verb,number,a,b=request
            require(not self.failed and _id(number) and number==self.number and verb in ("read","commit"))
            value=self.read(a,b) if verb=="read" else self.commit(a,b)
            require(str(self.client.project_token) not in json.dumps(value,ensure_ascii=False))
            reply=dict(ok=True,value=value)
        except Exception as exc:
            self.failed=True
            reply=dict(ok=False)
            if isinstance(exc,GitHubRequestError) and exc.retry_seconds:
                self.pool.retry=max(self.pool.retry,exc.retry_seconds)
        if self.pool.retry:
            reply["retry"]=self.pool.retry
        return reply
