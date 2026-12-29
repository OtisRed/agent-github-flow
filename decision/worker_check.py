"""Offline only. Run on disposable trees; never pass a database or a token."""
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
from contextlib import closing
from unittest.mock import patch

if not __debug__ or not os.geteuid():
    raise SystemExit("run unprivileged with assertions")
ROOT = Path(sys.argv[1]).resolve()
MODE = sys.argv[2]
EXE = Path(sys.argv[3]).resolve()
sys.path[:0] = [str(ROOT/"src"), str(ROOT/"tests")]
from agf.controller import service
from agf.controller.store import Store
from agf.controller.intake import receive
from agf.issues import worker, rust_decision
from mvp_errors import GitHubRequestError
from mvp_github import GitHub, STATUS_MUTATION, UNARCHIVE_MUTATION
from test_mvp_github import FakeTransport

if MODE == "native":
    from agf.issues import native
    native.BINARY = EXE
rust_decision.BINARY = EXE
DATE = "2026-11-02T00:01:00Z"
BOUND = "2026-11-01T00:00:00Z"
AUTH = frozenset({10, 99})
PR = dict(enrolled_at=BOUND, app_author_id=99)
KEY = b"synthetic fixture bytes only...."*2
POST = "/repos/Owner/Project/issues/7/comments"
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()

class Stub:
    def __init__(self, case):
        self.api = FakeTransport()
        self.trace = []
        self.count = self.writes = self.reads = 0
        self.case = case
        self.inject = lambda: None
        self.target = "agent-ready"
        self.api.status = "agent-ready" if case.startswith("pr") or case=="matched" else "needs-design"
        if case.startswith("archive"):
            self.api.items = []
            self.api.archived = [dict(self.api.item, archived_at=DATE)]
        if case == "missing":
            self.api.items = []

    def __call__(self, path, opaque, *, body=None):
        self.count += 1
        self.trace.append((path,copy.deepcopy(body)))
        query = (body or {}).get("query")
        if path == POST:
            self.writes += 1
            if self.case=="pr-lost":raise TimeoutError()
            return {"id":812},None
        if "/timeline?" in path:
            root="https://api.github.com/repos/Owner/Project"
            item=dict(number=14,repository_url=root,pull_request=dict(url=root+"/pulls/14"))
            return [dict(event="cross-referenced",source=dict(issue=item))],None
        if path.endswith("/pulls/14"):
            return dict(number=14,state="open",merged=False,created_at=DATE,updated_at=DATE,
                         head=dict(ref="branch",repo={"id":20}),base=dict(ref="smoke",repo={"id":20}),
                         body="Refs #7"),None
        if "/comments?" in path:
            if path.endswith("page=1"):
                self.reads+=1
                if self.case=="rate": raise GitHubRequestError("http-429",retry_seconds=91)
                if self.case=="race" and self.reads==2: self.inject()
                if self.case=="pagination":
                    return [],'<https://api.github.com/repos/Owner/Project/issues/7/comments?page=2>; rel="next"'
            if self.case=="empty":return [],None
            if self.case=="broken":return [],"malformed"
            target="audit" if self.case=="drift" and self.reads>1 else self.target
            text=f"[FLOW]\nRola: A\nStan docelowy: {target}\nWykonano: synthetic\nNastępny krok: test"
            if self.case=="bad-flow":text="[FLOW] bad"
            return [dict(id=71,user={"id":66 if self.case=="untrusted" else 10},
                         body=text,created_at=DATE,updated_at=DATE)],None
        if query in (STATUS_MUTATION,UNARCHIVE_MUTATION):
            self.writes+=1
            self.inject_write()
            if self.case=="not-applied":raise TimeoutError()
            if query==STATUS_MUTATION:
                self.api.status=body["variables"]["value"]["singleSelectOptionId"].removeprefix("option-")
        answer, link = self.api(path,opaque,body=body)
        self.api.calls.clear()
        if query in (STATUS_MUTATION,UNARCHIVE_MUTATION) and self.case in ("lost","archive-lost"):
            raise TimeoutError()
        if path.endswith("/issues/7"):
            if self.case in ("closed","archive-closed"):answer["state"]="closed"
            if self.case=="settled":answer.update(state="closed",comments=0,closed_at=DATE)
        if "/events?" in path and self.case=="reopen":
            return [dict(id=77,event="reopened",created_at="2026-11-03T00:00:00Z")],None
        if self.case=="foreign" and path=="/repos/Owner/Project":answer["id"]=21
        return answer,link

    def inject_write(self):
        pass

class Fixture:
    def __init__(self,path,case):
        self.path=path
        self.now=2000000000
        self.api=Stub(case)
        self.api.inject=lambda:self.event()
        self.api.inject_write=self.intent
        self.pr=PR if case.startswith("pr") else None
        self.engine=None
        self.frames=[]
        self.open(True)

    def open(self,initial=False):
        self.close()
        self.store=Store(self.path,clock=lambda:self.now)
        if initial:self.store.initialize()
        self.store.enable_scheduling()
        self.store.register_boundary(20,BOUND)
        if MODE=="native":
            self.store.bind_native(20)
            self.engine=native.Worker(20)
        self.github=GitHub(repository_id=20,owner="Owner",repository="Project",project_owner="Owner",
            project_number=3,app_token=lambda:"",project_token="",transport=self.api,pr_flow_token=lambda:"")

    def close(self):
        if self.engine:self.engine.close()

    def intent(self):
        row=self.store.get(20,7)
        if self.api.case.startswith("archive"):
            if MODE=="native":assert row["error_code"]=="v12-archive"
        else:assert row["uncertain_since"]==self.now

    def event(self,number=7,repo=20):
        data=json.dumps(dict(action="opened",installation=dict(id=11),repository=dict(id=repo),
                             issue=dict(number=number))).encode()
        sig="sha256="+hmac.new(KEY,data,"sha256").hexdigest()
        assert receive(self.store,KEY,frozenset({(11,20),(11,21)}),"issues",sig,data)=="accepted"

    def state(self):
        with closing(sqlite3.connect(self.path)) as db:
            names=[r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]
            return {k:list(db.execute('SELECT * FROM "'+k+'" ORDER BY rowid')) for k in names if not k.startswith("native_")}

    def step(self,background=False,record=True):
        row=self.store.next_pending((0 if background else 1,0,0))
        assert row and row["repository_id"]==20 and row["issue_number"]==7
        if self.engine:
            result=self.engine.process(self.store,self.github,row,BOUND,AUTH,self.pr)
        else:
            result=worker.process_one(self.store,self.github,row=row,enrolled_at=BOUND,
                 trusted_authors=AUTH,pr_flow=self.pr,rust_repository_id=20 if MODE=="v10" else None)
        if record:self.frames.append([result,self.state()])
        return result["kind"]

def run_case(f,case):
    f.event()
    if case=="duplicate":
        f.event()
        f.open()
        assert f.store.get(20,7)["generation"]==2
    first=f.step()
    if case=="race":
        assert first=="rescan" and f.api.writes==0 and f.store.get(20,7)["generation"]==2
        assert f.step()=="completed"
    elif case=="rate":
        assert first=="read-failed" and f.store.get(20,7)["retry_after"]==f.now+91
        f.api.case="retry";f.now+=91
        assert f.step()=="completed"
    elif case in ("lost","not-applied","archive-lost","pr-lost"):
        assert first in ("write-uncertain","read-failed"),first
        if MODE=="native" or case in ("lost","not-applied"):
            f.open()
            assert not f.store.next_pending()
            f.now+=121
            if MODE=="native":
                assert f.step()==("rescan" if case in ("lost","archive-lost") else "write-uncertain")
                assert bool(f.store.inspect_native()) == (case in ("not-applied","pr-lost"))
                if case=="lost":assert f.step()=="completed"
            elif case in ("lost","not-applied"):
                assert f.step()==("completed" if case=="lost" else "write-uncertain")
            else:assert not f.store.next_pending()
            assert f.api.writes==(2 if MODE!="native" and case=="not-applied" else 1)
        return
    elif case in ("drift","archive","pr"):
        assert first=="rescan",first
    elif case=="missing":assert first=="awaiting-card",first
    elif case in ("broken","foreign"):assert first=="read-failed",first
    elif case=="bad-flow":assert first=="blocked",first
    else:assert first=="completed",(case,first)
    if case in ("checkpoint","settled","edit","reopen"):
        if case=="edit":f.api.target="audit"
        if case!="reopen":f.store.enqueue(20,7,scan=True)
        assert f.step(True)==("blocked" if case=="edit" else "completed")
    if case in ("foreign","broken","bad-flow","drift","missing","matched","untrusted","empty","archive-closed"):
        assert f.api.writes==0
    elif case!="reopen":assert f.api.writes==1,(case,f.api.writes)

CASES="status duplicate race drift matched rate pagination broken foreign bad-flow empty untrusted closed checkpoint edit reopen settled missing archive archive-closed pr lost not-applied archive-lost pr-lost".split()

def differential(tmp):
    result={}
    for case in CASES:
        f=Fixture(tmp/case,case)
        try:
            run_case(f,case)
            result[case]=dict(http=digest(f.api.trace),calls=f.api.count,writes=f.api.writes,
                              state=digest(f.frames),first=digest(f.frames[0]),last=digest(f.frames[-1]))
        finally:f.close()
    return result

def fenced(f):
    # Rollback, duplicate and an explicit local wake cannot authorize a replay.
    f.now+=121
    off=Store(f.path,clock=lambda:f.now)
    off.enable_scheduling()
    off.enqueue(20,7)
    off.enqueue_now(20,7)
    assert off.next_pending() is None
    f.open()
    assert f.step()=="rescan"
    assert f.store.get(20,7)["uncertain_since"] is None
    assert f.store.next_pending()["generation"]>=3

def interrupts(tmp):
    result={}
    for when in ("before","after","confirm","concurrent","stalled"):
        f=Fixture(tmp/when,"status")
        try:
            f.event()
            call=f.engine.ask
            killed=[]
            def hook(payload,*allowed):
                if ((when in ("before","concurrent") and "write" in allowed)
                        or (when=="after" and "confirm" in allowed)
                        or (when=="confirm" and "commit" in allowed)
                        or (when=="stalled" and "policy" in allowed)):
                    if when=="concurrent":
                        f.event()
                    else:
                        child=f.engine.child
                        killed.append(child)
                        child.send_signal(signal.SIGSTOP if when=="stalled" else signal.SIGKILL)
                        if when!="stalled": child.wait(timeout=2)
                return call(payload,*allowed)
            f.engine.ask=hook
            outcome=f.step()
            assert all(c.poll() is not None for c in killed)
            if when=="stalled":
                assert outcome=="waiting" and f.api.writes==0
                f.now+=31
                f.open()
                assert f.step()=="completed" and f.api.writes==1
            elif when in ("before","concurrent"):
                assert outcome=="write-uncertain" and f.api.writes==0
                fenced(f)
                assert f.api.writes==0
            else:
                assert outcome=="write-uncertain" and f.api.writes==1
                f.now+=121
                f.open()
                assert f.step()=="rescan" and not f.store.inspect_native()
                assert f.step()=="completed" and f.api.writes==1
            result[when]=[outcome,f.api.writes]
        finally:f.close()
    return result

def refusal(tmp):
    from agf.issues.native import selection,KEY
    def must_fail(action):
        try:action()
        except (ValueError,OSError):return
        raise AssertionError("expected refusal")
    cfg={"projects":[{"repository_id":20},{"repository_id":21}]}
    assert selection(cfg,None) is None
    for v in (True,None,-1,0,2**63,22,"20",[20,21]):
        must_fail(lambda:selection({**cfg,KEY:v},None))
    cfg[KEY]=20
    must_fail(lambda:selection(cfg,21))
    assert selection(cfg,None)==20
    cfg["projects"][0]["status_enabled"]=False
    must_fail(lambda:selection(cfg,None))
    with patch.object(service,"read_private_file",return_value=b'{"rust_worker_repository_id":20,"rust_worker_repository_id":21}'):
        must_fail(lambda:service._load("fixture"))
    old=Store(tmp/"old")
    old.initialize()
    old.enqueue(20,7)
    old.begin_status_write(20,7,1,"review")
    must_fail(lambda:old.bind_native(20))
    assert old.native_repository is None
    old.bind_native(21)
    assert old.native_repository==21
    f=Fixture(tmp/"invalid","status")
    try:
        f.event()
        f.event(8)
        f.event(9,21)
        assert f.store.next_pending()["issue_number"]==7
        must_fail(lambda:f.engine.process(f.store,f.github,f.store.get(21,9),BOUND,AUTH,None))
        with patch.object(native,"BINARY",tmp/"missing-image"):
            assert f.step()=="waiting"
        assert not f.api.trace and f.store.next_pending()["issue_number"]==8
        f.store.complete(20,8,1)
        assert f.store.next_pending()["repository_id"]==21
        f.store.complete(21,9,1)
        f.now+=31
        assert f.step()=="completed"
        pid=f.engine.child.pid
        f.event()
        assert f.step()=="completed" and pid==f.engine.child.pid
        assert f.api.writes==1
        lock=service._lock(str(f.path)+".lock")
        try:must_fail(lambda:service._lock(str(f.path)+".lock"))
        finally:os.close(lock)
    finally:f.close()

def check_controller(tmp):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from contextlib import redirect_stdout, redirect_stderr
    import io
    f=Fixture(tmp/"controller","status")
    f.event()
    f.event(7,21)
    projects=[dict(repository_id=i,owner="Owner",repository="Project",project_owner="Owner",
              project_number=3,enrolled_at=BOUND,trusted_author_ids=[10]) for i in (20,21)]
    cfg=dict(projects=projects,app_id=55,installation_id=11,port=12345,state_path=str(f.path),
             project_token_path="/unused",webhook_secret_path="/unused",app_key_path="/unused")
    if MODE=="native":cfg[native.KEY]=20
    if MODE=="v10":cfg[rust_decision.KEY]=20
    service.validate_config(cfg)
    other=Stub("status")
    def adapter(path,opaque,*,body=None):
        data,link=other(path,opaque,body=body)
        if path=="/repos/Owner/Project":data["id"]=21
        return data,link
    def client(**kw):
        kw.update(transport=f.api if kw["repository_id"]==20 else adapter,app_token=lambda:"",project_token="")
        return GitHub(**kw)
    stop,thread=Mock(),Mock()
    stop.is_set.side_effect=[False,False,True]
    thread.is_alive.return_value=True
    maintenance=SimpleNamespace(nightly=False,backup=False,collect=False,advance_deadline=False)
    with (redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()),
          patch.multiple(service,threading=SimpleNamespace(Event=lambda:stop,Thread=lambda **kw:thread),
            signal=Mock(),Store=lambda path:f.store,GitHub=client,AppToken=Mock(),Credential=Mock(),load_app_private_key=Mock(),
            read_private_file=Mock(return_value=KEY),build_readers=Mock(return_value=[]),
            make_server=Mock(),plan_maintenance=Mock(return_value=maintenance),
            rate_limits=SimpleNamespace(issue_reads_paused=lambda:False)),
          patch.object(service,"process_one",wraps=service.process_one) as py):
        service.run(cfg)
        assert [c.kwargs["row"]["repository_id"] for c in py.call_args_list]==([21] if MODE=="native" else [20,21])
    assert f.api.writes==other.writes==1
    assert f.store.next_pending() is None
    return dict(calls=other.count,other=digest(other.trace),selected=digest(f.api.trace),db=digest(f.state()))

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as td:
        cases=differential(Path(td))
        report={"cases":cases,"controller":check_controller(Path(td))}
        if MODE=="native":
            report["interrupts"]=interrupts(Path(td))
            refusal(Path(td))
        print(json.dumps(report,sort_keys=True))
