"""Run in an isolated interpreter against one explicit AGF source root. Synthetic only."""
import contextlib, copy, hashlib, hmac, json, os, sqlite3, sys, tempfile
from pathlib import Path
from unittest.mock import patch

if not __debug__:
    raise SystemExit("assertions required")
BASE, MODE = Path(sys.argv[1]).resolve(), sys.argv[2]
sys.path.insert(0,str(BASE/"src"))
hits=set()
def trace(f,event,arg):
    if f.f_code.co_filename.endswith("/agf/issues/rust_decision.py"):
        if event=="line": hits.add(f.f_lineno)
        return trace
if MODE=="faults": sys.settrace(trace)
from agf.controller import service
from agf.controller.intake import receive
from agf.controller.store import Store
from agf.issues import worker
from agf.issues.decision import decide
from agf.issues.pr_handoff_decision import draft_message,merged_message
if MODE!="base":
    from agf.issues import rust_decision as bridge
    bridge.BINARY = BASE / 'decision' / 'agf-decision-v1'
assert Path(worker.__file__).resolve()==BASE/"src/agf/issues/worker.py"
A,B,APP,USER,INSTALL=81001,81002,88,77,90001
START="2026-03-01T00:00:00Z"
OLD="2026-01-01T00:00:00Z"
NEW="2026-04-01T00:00:00Z"
LATER="2026-05-01T00:00:00Z"
END="2026-06-01T00:00:00Z"
AUTH=frozenset([USER,APP])
SECRET=b"synthetic-ingress-test-material-only"
REG=frozenset([(INSTALL,A),(INSTALL,B)])
MARK="private-prose-sentinel"
def settings():
    c=dict(app_id=90002,installation_id=INSTALL,port=19462,
        projects=[dict(repository_id=r,owner="fixture",repository="case"+str(r),
          project_owner="fixture",project_number=1,enrolled_at=START,trusted_author_ids=sorted(AUTH),
          pr_flow_enabled=True,pr_flow_app_author_id=APP,pr_flow_enrolled_at=START) for r in (A,B)])
    for k in ("state_path","webhook_secret_path","project_token_path","app_key_path"):
        c[k]=str(BASE/"unused"/k)
    if MODE not in ("base","disabled"): c[bridge.KEY]=A
    return service.validate_config(c)
def flow(target):
    return "[FLOW]\nRola: "+MARK+"\nStan docelowy: "+target+"\nWykonano: demo\nNastępny krok: test"
def comment(target="agent-ready",n=41,author=USER,stamp=NEW):
    return dict(id=n,author_id=author,body=flow(target),created_at=stamp,updated_at=stamp,ignored=MARK)
def snap(status="needs-design",cs=None,**extra):
    return dict(complete=True,state="OPEN",created_at=OLD,status=status,comments=cs or [],latest_reopen=None,unused=MARK,**extra)
class Gateway:
    def __init__(self,case):
        self.case=case
        self.x=snap(cs=[comment(),comment("smoke",45,66,LATER)])
        self.y=snap("audit",[comment("spike",n=811)])
        self.calls=[]
        self.reads=self.prs=0
        self.write_count=0
    def read(self,r,n):
        self.reads+=1
        if self.reads==2:
            if self.case=="generation": self.store.enqueue(r,n)
            if self.case=="drift": self.x["comments"][0]["body"]=flow("audit")
            if self.case=="readfailure":
                self.calls.append(["read-error",r,n])
                raise ValueError("fixture")
        if self.case=="confirm-drift" and self.reads==3:
            self.x["comments"][0]["body"]=flow("audit")
        v=copy.deepcopy(self.x if r==A else self.y)
        self.calls.append(["read",r,n,copy.deepcopy(v)])
        return v
    def set_status(self,r,n,target):
        pending=self.store.get(r,n)
        assert pending["uncertain_target"]==target
        self.write_count+=1
        self.calls.append(["set_status",r,n,target,pending])
        if self.case!="not-applied" or self.write_count>1:
            (self.x if r==A else self.y)["status"]=target
        if self.case in ("lost","not-applied") and self.write_count==1: raise TimeoutError()
    def read_pr_candidates(self,n):
        self.prs+=1
        merged=self.case in ("merged","review-merged")
        p=dict(number=54,same_repository=True,base_ref="smoke",head_ref="work",body="Refs #"+str(n),
               state="closed" if merged else "open",merged=merged,merged_at=END,created_at=LATER,updated_at=END)
        if self.case=="pr-drift" and self.prs==2: p["base_ref"]="other"
        if self.case=="fork": p["same_repository"]=False
        self.calls.append(["read_pr_candidates",n,copy.deepcopy(p)])
        return [p]
    def post_flow(self,n,text):
        assert self.store.get(A,n)["retry_after"]==self.store.clock()+120
        assert text==(merged_message(54) if self.case in ("merged","review-merged") else draft_message(54))
        self.calls.append(["post_flow",n,text])
        if self.case=="pr-lost": raise TimeoutError()

class Run:
    def __init__(self,path,case):
        self.cfg=settings()
        self.path=path
        self.case=case
        self.now=2000000000
        self.g=Gateway(case)
        self.log=[]
        self.restart(True)
    def restart(self,init=False):
        self.store=Store(self.path,clock=lambda:self.now)
        if init: self.store.initialize()
        self.store.enable_scheduling()
        for r in (A,B): self.store.register_boundary(r,START)
        self.g.store=self.store
    def intake(self,r=A,kind="issues",valid=True,inst=INSTALL):
        p=dict(installation={"id":inst},repository={"id":r},action="opened",issue={"number":7})
        if kind=="pull_request":p.update(number=54,pull_request={"body":"Refs #7"})
        body=json.dumps(p).encode()
        sig="sha256="+hmac.new(SECRET,body,"sha256").hexdigest()
        class Wake:
            def __call__(self): raise AssertionError("untargeted wake")
            def notify_pr(_,repo,pr): self.g.calls.append(["notify_pr",repo,pr])
        ret=receive(self.store,SECRET,REG,kind,sig if valid else "sha256="+"0"*64,body,
                    wake_admission=Wake() if kind=="pull_request" else None,status_repositories=frozenset([A,B]))
        self.record(ret)
        return ret
    def record(self,result):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            tables=[t[0] for t in db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]
            state={t:list(db.execute('SELECT * FROM "' + t + '" ORDER BY rowid')) for t in tables}
        self.log.append([result,copy.deepcopy(self.g.calls),state])
    def step(self,pr=False):
        row=self.store.next_pending((1,0,0))
        assert row is not None
        args=dict(row=row,enrolled_at=START,trusted_authors=AUTH,
            pr_flow=dict(enrolled_at=START,app_author_id=APP) if pr else None)
        if MODE!="base":args["rust_repository_id"]=service.selection(self.cfg)
        result=worker.process_one(self.store,self.g,**args)
        self.record(result)
        return result["kind"]

PR=("draft","merged","review-merged","pr-drift","fork","pr-lost")
CASES=("routing","drift","generation","readfailure","lost","not-applied","confirm-drift",
       "checkpoint","missing","untrusted","reopen","nochange","closed","malformed","open-done",
       "ambiguous","legacy","absent","reopen-missing","checkpoint-edited","legacy-open-done",*PR,
       *("status-"+x for x in ("decision-gate","needs-design","audit","spike","agent-ready","review","smoke","done")))
def exercise(w):
    case,g=w.case,w.g
    if case=="routing":
        assert w.intake(valid=False)=="bad_signature"
        assert w.intake(inst=INSTALL+1)=="unknown_project"
        assert w.intake(999999)=="ignored" and w.store.next_pending() is None
        for r in (A,A,B): assert w.intake(r)=="accepted"
        w.restart()
        assert w.store.get(A,7)["generation"]==2
        assert w.step()=="completed" and w.step()=="completed"
        assert w.store.next_pending() is None
        assert [c[1] for c in g.calls if c[0]=="read"]==[A,A,A,B,B,B]
        assert [(x[1],x[3]) for x in g.calls if x[0]=="set_status"]==[(A,"agent-ready"),(B,"spike")]
        assert g.write_count==2 and g.x["status"]=="agent-ready" and g.y["status"]=="spike"
        return
    assert w.intake(kind="pull_request" if case in PR else "issues")=="accepted"
    if case=="legacy-open-done":
        g.x=snap("done")
        try:
            w.step()
        except ValueError as e:
            assert e.args==("Invalid reopen recheck",)
        else:
            raise AssertionError("expected pinned recheck refusal")
        assert g.x["status"]=="needs-design" and g.write_count==1
        assert w.store.next_pending()["completed_generation"]==0
        w.record("inherited-recheck-refusal")
        w.restart()
        assert w.step()=="completed" and g.write_count==1 and w.store.next_pending() is None
        return
    if case.startswith("status-"):
        target=case[7:]
        g.x=snap("review" if target!="review" else "audit",[comment(target)])
        if target=="done":g.x["state"]="CLOSED"
        assert w.step()=="completed" and g.write_count==1 and g.x["status"]==target
        return
    if case in PR:
        assert g.calls==[["notify_pr",A,54]]
        g.x["status"]="agent-ready"
        if case=="review-merged":
            last=comment("review",51,APP,LATER)
            last["body"]=draft_message(54)
            g.x=snap("review",[last])
        out=w.step(True)
        assert out=={"pr-drift":"rescan","fork":"completed","pr-lost":"write-uncertain"}.get(case,"rescan")
        assert sum(v[0]=="post_flow" for v in g.calls)==int(case not in ("pr-drift","fork"))
        assert g.write_count==0
        return
    if case in ("checkpoint","missing","untrusted","checkpoint-edited"):
        assert w.step()=="completed"
        w.restart()
        w.intake()
        if case=="missing":g.x["comments"]=[]
        if case=="untrusted":g.x["comments"][0]["author_id"]=66
        if case=="checkpoint-edited":g.x["comments"][0]["body"]+=" "
        assert w.step()==("completed" if case=="checkpoint" else "blocked")
        assert g.write_count==1
        return
    if case in ("reopen","reopen-missing"):
        g.x["latest_reopen"]=dict(id=12,created_at=LATER)
        assert w.step()=="completed"
        assert w.store.get(A,7)["reopen_id"]==12
        if case=="reopen-missing":g.x["latest_reopen"]=None
        assert w.step()==("blocked" if case=="reopen-missing" else "completed")
        return
    if case=="absent":g.x["missing_card"]=True
    if case=="closed":g.x["state"]="CLOSED"
    if case=="nochange":g.x["comments"]=[]
    if case=="legacy":g.x["created_at"]=START
    if case=="malformed":g.x["comments"][0]["body"]="[FLOW] bad"
    if case=="ambiguous":g.x["comments"]=[comment(stamp=START)]
    if case=="open-done":g.x["comments"]=[comment("done")]
    ret=w.step()
    if case in ("generation","drift","readfailure"):
        assert ret==("read-failed" if case=="readfailure" else "rescan")
        assert g.write_count==0 and w.store.get(A,7)["completed_generation"]==0
    elif case in ("lost","not-applied","confirm-drift"):
        assert ret=="write-uncertain" and w.store.get(A,7)["uncertain_since"]==w.now
        w.restart()
        assert w.store.next_pending() is None
        w.now+=121
        assert w.step()==("blocked" if case=="confirm-drift" else "completed")
        assert g.write_count==(2 if case=="not-applied" else 1)
    elif case=="absent":assert ret=="awaiting-card"
    elif case in ("malformed","ambiguous","legacy","open-done"):assert ret=="blocked" and not g.write_count
    else:assert ret=="completed" and g.write_count==int(case=="closed")

def controller(w):
    """Real controller loop, two ticks; no actual server/thread/signal/credential."""
    from types import SimpleNamespace
    from unittest.mock import Mock
    import io
    w.cfg["state_path"]=str(w.path)
    for p in w.cfg["projects"]:p["pr_flow_enabled"]=False
    service.validate_config(w.cfg)
    assert w.intake(A)=="accepted" and w.intake(B)=="accepted"
    stop,listener,thread=Mock(),Mock(),Mock()
    thread.is_alive.return_value=True
    stop.is_set.side_effect=[False,False,True]
    maintenance=SimpleNamespace(nightly=False,backup=False,collect=False,advance_deadline=False)
    threads=SimpleNamespace(Event=lambda:stop,Thread=Mock(return_value=thread))
    with contextlib.ExitStack() as stack:
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.multiple(service,threading=threads,signal=Mock(),Store=lambda path:w.store,
            GitHub=lambda **kw:w.g,AppToken=Mock(),Credential=Mock(),read_private_file=Mock(return_value=SECRET),
            load_app_private_key=Mock(),build_readers=Mock(return_value=[]),make_server=Mock(return_value=listener),
            plan_maintenance=Mock(return_value=maintenance),rate_limits=SimpleNamespace(issue_reads_paused=lambda:False)))
        original=stack.enter_context(patch.object(worker,"decide",wraps=decide))
        if MODE!="base":ipc=stack.enter_context(patch.object(bridge,"_call",wraps=bridge._call))
        service.run(w.cfg)
        assert [c.args[1]["repository_id"] for c in original.call_args_list]==([A,B] if MODE in ("base","disabled") else [B])
        if MODE!="base":assert ipc.call_count==int(MODE!="disabled")
    assert threads.Thread.call_count==1 and w.g.write_count==2
    listener.shutdown.assert_called_once()
    assert w.store.next_pending() is None
    w.record("controller-finished")

def compare():
    logs={}
    with tempfile.TemporaryDirectory() as tmp:
        w=Run(Path(tmp)/"controller","controller")
        controller(w)
        logs["controller"]=w.log
        for case in CASES:
            w=Run(Path(tmp)/case,case)
            if MODE=="on":
                actual=worker.decide
                def original(*args,**kwargs):
                    assert args[1]["repository_id"]==B
                    return actual(*args,**kwargs)
                with patch.object(worker,"decide",original):exercise(w)
            else:exercise(w)
            logs[case]=w.log
    if MODE=="on":assert bridge.COUNTS["accepted"]>0 and not bridge.COUNTS["deferred"]
    if MODE=="disabled":assert not bridge.COUNTS
    return logs

if __name__=="__main__" and MODE in ("base","on","disabled"):
    print(json.dumps(compare(),sort_keys=True,separators=(",",":")))
def refuse(fn):
    try:fn()
    except (ValueError,OSError,TypeError):return
    raise AssertionError("expected refusal")

def faults(tmp):
    import time, subprocess
    c=settings()
    for bad in (True,False,0,-1,2**63,"81001",[],[A,B],{},None,1234,1.0):
        refuse(lambda:service.validate_config(dict(c,**{bridge.KEY:bad})))
    for bad in ("nested","duplicate","off","command"):
        v=copy.deepcopy(c)
        if bad=="nested": v["projects"][0][bridge.KEY]=A
        if bad=="duplicate":v["projects"].append(v["projects"][0])
        if bad=="off":v["projects"][0]["status_enabled"]=False
        if bad=="command":v["rust_decision_command"]="/invalid"
        refuse(lambda:service.validate_config(v))
    with patch.object(service,"read_private_file",return_value=b'{"rust_decision_repository_id":1,"rust_decision_repository_id":2}'):
        refuse(lambda:service._load("fixture"))
    assert service.selection(c)==A
    counts={}
    real_call=bridge._call
    real_popen=subprocess.Popen
    children=[]
    def spawn(*a,**kw):
        assert kw["env"]=={} and kw["start_new_session"] and len(kw["pass_fds"])==1
        p=real_popen(*a,**kw);children.append(p);return p
    for mode in ["timeout","hang_after_eof","large","garbage","fail","forge","duplicate","absent","symlink","writable","environment"]:
        exe=tmp/mode
        if mode=="symlink":exe.symlink_to(bridge.BINARY)
        elif mode!="absent":
            import shutil
            shutil.copyfile(Path(__file__).with_name("fault_child.py"),exe)
            exe.chmod(0o722 if mode=="writable" else 0o700)
        w=Run(tmp/(mode+".db"),mode)
        assert w.intake()=="accepted"
        before=len(children)
        with patch.object(bridge,"BINARY",exe),patch.object(bridge.subprocess,"Popen",spawn),patch.object(worker,"decide",side_effect=AssertionError):
            if mode=="environment":
                with open(os.devnull) as f:
                    os.dup2(f.fileno(),200,inheritable=True)
                    try:assert real_call(b"[]")==b"EMPTY\n"
                    finally:os.close(200)
                counts[mode]="empty; unrelated inheritable descriptor closed"
                continue
            start=time.monotonic()
            assert w.step()=="waiting"
            elapsed=time.monotonic()-start
            assert elapsed<2,mode
            if mode in ("timeout","hang_after_eof"):assert elapsed>=0.20
            assert len(children)-before==int(mode not in ("absent","symlink","writable"))
            assert all(p.returncode is not None for p in children)
            row=w.store.get(A,7)
            assert row["retry_after"]==w.now+30 and not row["completed_generation"] and not row["blocked_generation"]
            assert not w.g.write_count and len(w.g.calls)==1
        w.cfg.pop(bridge.KEY)
        w.now+=31
        w.restart()
        with patch.object(bridge,"_call",side_effect=AssertionError):
            assert w.step()=="completed" and w.g.write_count==1
        counts[mode]="deferred, no write; disabled restart completed once"
    w=Run(tmp/"stale.db","normal");w.intake()
    def concurrent(raw):
        reply=real_call(raw);w.store.enqueue(A,7);return reply
    with patch.object(bridge,"_call",concurrent):
        assert w.step()=="rescan"
    assert not w.g.write_count and w.store.get(A,7)["generation"]==2
    assert w.step()=="completed" and w.g.write_count==1
    counts["stale_during_ipc"]="discarded; newest generation completed once"
    w=Run(tmp/"effect.db","lost");w.intake()
    assert w.step()=="write-uncertain"
    w.now+=121;w.restart()
    with patch.object(bridge,"_call",side_effect=OSError),patch.object(worker,"decide",side_effect=AssertionError):
        assert w.step()=="waiting"
    assert w.g.write_count==1 and w.store.get(A,7)["completed_generation"]==0
    w.now+=31
    assert w.step()=="completed" and w.g.write_count==1
    counts["after_effect"]="no fallback, no repeated effect"
    w=Run(tmp/"scope.db","normal");w.cfg[bridge.KEY]=B
    w.intake(A);w.intake(B)
    with patch.object(bridge,"_call",side_effect=AssertionError):assert w.step()=="completed"
    with patch.object(worker,"decide",side_effect=AssertionError):assert w.step()=="completed"
    counts["switched_selection"]="only B selected"
    row=w.store.get(A,7)
    x=snap(cs=[comment()]);row["comment_id"]=row["comment_digest"]=None
    def check(x):return bridge.checked(x,row,START,AUTH)
    request=[]
    def capture(raw):
        request.append(raw)
        assert MARK.encode() not in raw and b"unused" not in raw and b"author_id" not in raw
        return real_call(raw)
    with patch.object(bridge,"_call",capture):
        assert check(x)["comment_id"]==41
    frozen=real_call(request[0])
    with patch.object(bridge,"_call",return_value=frozen):
        assert check(x) is None
    for d in [dict(kind="target",status="agent-ready",comment_id=True),dict(kind="target",status="audit",comment_id=41),
              dict(kind="no-change"),dict(kind="blocked",reason="foreign"),dict(kind="target",status="agent-ready",comment_id=41,recheck=True)]:
        with patch.object(bridge,"_call",side_effect=lambda raw:json.dumps([1,hashlib.sha256(raw).hexdigest(),d]).encode()):
            assert check(x) is None
    assert check(snap(cs=[comment(),comment()])) is None
    assert check(snap(cs=[comment(n=i+1) for i in range(1025)])) is None
    assert check(snap(cs=[comment(stamp=OLD)]))=={"kind":"no-change"}
    assert check(snap("done"))=={"kind":"target","status":"needs-design","recheck":True}
    invalid=snap();invalid["complete"]=False
    assert check(invalid) is None
    refuse(lambda:real_call(b"0"*(bridge.LIMIT+1)))
    assert check(dict(snap(),created_at=NEW))=={"kind":"target","status":"needs-design"}
    counts["semantic"]="nonce, forged targets, unknown shape, extra flags, incomplete, size refused"
    return counts

def coverage_report():
    import dis,types
    path=Path(bridge.__file__)
    def lines(code):
        result={i for _,i in dis.findlinestarts(code) if i and i>0}
        for v in code.co_consts:
            if isinstance(v,types.CodeType): result.update(lines(v))
        return result
    live=lines(compile(path.read_bytes(),str(path),"exec"))
    return {"executable":sorted(live),"hit":sorted(live&hits),"missing":sorted(live-hits),
            "percent":round(100*len(live&hits)/len(live),2)}

if __name__=="__main__" and MODE=="faults":
    with tempfile.TemporaryDirectory() as tmp:
        compare()
        evidence=faults(Path(tmp))
    sys.settrace(None)
    report=coverage_report()
    print(json.dumps(dict(cases=evidence,coverage=report,counts=dict(bridge.COUNTS)),indent=2))
    assert report["percent"]>=90
if __name__=="__main__" and MODE=="bench":
    import time,statistics
    def report(values):
        return {"p50_us":round(statistics.median(values)/1000,2),
                "p95_us":round(sorted(values)[(len(values)*95-1)//100]/1000,2)}
    def measure(f):
        t=time.perf_counter_ns()
        value=f()
        return time.perf_counter_ns()-t,value
    results=[]
    for size in (0,5,100):
        x=snap(cs=[comment(n=i+1,author=USER if i%5==0 else 90) for i in range(size)])
        row=dict(comment_id=None,comment_digest=None,reopen_id=None)
        funcs=[lambda:decide(x,row,enrolled_at=START,trusted_authors=AUTH),lambda:bridge.checked(x,row,START,AUTH)]
        times=[[],[]]
        for i in range(210):
            observed={}
            for j in (i%2,1-i%2):
                elapsed,observed[j]=measure(funcs[j])
                if i>=10:times[j].append(elapsed)
            assert observed[0]==observed[1] and observed[1] is not None
        results.append(dict(comments=size,repetitions=200,python=report(times[0]),bridge=report(times[1]),
            added_median_us=round((statistics.median(times[1])-statistics.median(times[0]))/1000,2)))
    with tempfile.TemporaryDirectory() as tmp:
        times=[[],[]]
        for i in range(55):
            for j in (i%2,1-i%2):
                w=Run(Path(tmp)/f"bench{i}-{j}","normal")
                if not j:w.cfg.pop(bridge.KEY)
                w.intake()
                elapsed,outcome=measure(w.step)
                assert outcome=="completed" and w.g.write_count==1
                if i>=5:times[j].append(elapsed)
        results.append(dict(worker="SQLite + simulated authenticated gateway",repetitions=50,python=report(times[0]),bridge=report(times[1]),
            added_median_us=round((statistics.median(times[1])-statistics.median(times[0]))/1000,2)))
    print(json.dumps(results,indent=2))
