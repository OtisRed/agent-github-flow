"""Shared GitHub Flow task workspace CLI. Use from any checkout of the repo."""
import argparse
import errno
import stat
import time
import runpy
import contextlib
from datetime import datetime
import tempfile
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, encoding="utf-8").rstrip("\n")


def git(*args, cwd=None):
    return run("git", *args, cwd=cwd)


def ref(name):
    return git("rev-parse", "--verify", "refs/" + name)


def trees():
    records = git("worktree", "list", "--porcelain", "-z").strip("\0")
    for record in records.split("\0\0"):
        yield dict(line.partition(" ")[::2] for line in record.split("\0"))


def sync(*, protect_occupied=False):
    git("fetch", "origin", "main", "smoke")
    targets = {b: ref("remotes/origin/" + b) for b in ("main", "smoke")}
    for b, sha in targets.items():
        name = "refs/heads/" + b
        old = git("for-each-ref", "--format=%(objectname)", name)
        if old == sha:
            continue
        if not old:
            git("branch", "--track", b, "origin/" + b)
            continue
        require(git("merge-base", old, sha) == old, b + " diverged or ahead")
        occupied = [t["worktree"] for t in trees() if t.get("branch") == name]
        if occupied:
            require(not protect_occupied, "update occupied ref separately")
            path, = occupied
            require(not git("status", "--porcelain", cwd=path)
                    and git("symbolic-ref", "HEAD", cwd=path) == name
                    and git("rev-parse", "HEAD", cwd=path) == old, b + " busy")
            git("merge", "--ff-only", sha, cwd=path)
        else:
            git("update-ref", name, sha, old)
    for b, sha in targets.items():
        require(ref("heads/" + b) == ref("remotes/origin/" + b) == sha, b + " changed")
    return targets["smoke"]


def plain(path):
    require(not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()
            and path.resolve() == path, "redirected path: " + str(path))
    return path


def project_plan(expected, apply=False, *, prepare_agf=False):
    """Prepare local paths only. Never infer ownership from existing worktrees."""
    entries = list(trees())
    root = Path(entries[0]["worktree"]).resolve()
    require(Path.cwd().resolve() == root, "run from primary checkout")
    require(repository() == expected, "different origin")
    for branch in ("main", "smoke"):
        ref("remotes/origin/" + branch)
    vsone = expected.lower() == PROJECTS[VSONE_ID].lower()
    require(not prepare_agf or vsone, "--prepare-agf is only for VSone registration")
    adapter = not prepare_agf and (vsone or (root / "scripts/agent-worktree.mjs").is_file())
    result = dict(repository=expected, worktrees=len(entries),
                  route="agent:worktree" if adapter else "task", pending=[])
    if adapter:
        require(not apply, "use project adapter")
        return result
    for name in (".tmp", ".worktrees"):
        folder = plain(root / name)
        require(not git("ls-files", "--", name), "tracked " + name)
        require(not folder.exists() or folder.is_dir(), "expected directory " + name)
        check = subprocess.run(["git", "check-ignore", "-q", name + "/agf-probe"])
        require(check.returncode in (0, 1), "ignore check failed")
        if check.returncode:
            require(not folder.exists() or not any(folder.iterdir()), "inspect existing " + name)
        if check.returncode or not folder.exists():
            result["pending"].append(name)
    if apply and result["pending"]:
        ensure_ignored(root)
        return project_plan(expected, prepare_agf=prepare_agf)
    return result


def ensure_ignored(root):
    for name in (".tmp", ".worktrees"):
        plain(root / name)
        require(not git("ls-files", "--", name, cwd=root), "tracked " + name)
        probe = name + "/agf-probe"
        if subprocess.run(["git", "check-ignore", "-q", probe], cwd=root).returncode:
            exclude = Path(git("rev-parse", "--path-format=absolute",
                               "--git-common-dir", cwd=root)) / "info" / "exclude"
            exclude.parent.mkdir(exist_ok=True)
            with plain(exclude).open("a", encoding="utf8") as file:
                file.write("\n/" + name + "/\n")
        git("check-ignore", probe, cwd=root)
        (root / name).mkdir(exist_ok=True)


def inventory(folder):
    plain(folder)
    result = {}
    if folder.exists():
        for path in folder.iterdir():
            require(plain(path).is_file() and path.stat().st_nlink == 1,
                    "only single-link scratch files supported")
            with path.open("rb") as file:
                result[path.name] = hashlib.file_digest(file, "sha256").hexdigest()
    return result


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf8",
                                     delete=False) as f:
        tmp = Path(f.name)
        json.dump(data, f, indent=2)
    tmp.replace(path)


class Task:
    def __init__(self, key):
        require(re.fullmatch(r"[1-9][0-9]*(?:-[a-z0-9]+)*|quickfix-[a-z0-9]+(?:-[a-z0-9]+)*", key),
                "use issue[-slug] or quickfix-slug")
        self.root = Path(next(trees())["worktree"]).resolve()
        self.key = key
        self.record = plain(self.root / ".worktrees" / (key + ".json"))
        self.temp = plain(self.root / ".tmp" / key)
        self.branch = "codex/" + key

    def start(self, managed, owner=None, *, grant=None):
        require(owner or not self.record.with_suffix(".request").exists(), "pending request")
        require(not self.record.exists() and not self.temp.exists(), "task exists")
        sha = sync(protect_occupied=grant is not None and current_project() != AGF_ID)
        path = (Path.home() / ".codex" / "worktrees" / self.key / self.root.name
                if managed else self.root / ".worktrees" / self.key)
        require(not plain(path).exists(), "destination exists")
        data = dict(key=self.key, branch=self.branch, path=str(path), base=sha,
                    origin=origin_id(), managed=managed, files={}, state="creating",
                    created_by="git", attachment="unknown" if managed else "not-applicable",
                    issue=int(self.key.split("-")[0]) if self.key[0].isdigit() else None)
        if grant is not None:
            data.update(grant=grant, reservation=dict(state="ready"), prepared_at=datetime.now().timestamp())
        if owner:
            data["reservation"] = dict(owner=owner, state="held")
        write(self.record, data)
        self.temp.mkdir()
        git("worktree", "add", "-b", self.branch, str(path), sha, cwd=self.root)
        require(git("rev-parse", "HEAD", cwd=path) == sha, "unexpected HEAD")
        data["state"] = "active"
        write(self.record, data)
        print(path, self.temp, sha, sep="\n")

    def read(self):
        data = json.loads(self.record.read_text(encoding="utf8"))
        require(data["key"] == self.key and data["branch"] == self.branch
                and data["origin"] == origin_id() and data["state"] != "creating",
                "incomplete task or origin mismatch")
        return data


AGF_ID = 1441717950
DYDAKTYKA_ID = 1445437304
CHEF_ID = 1450293166
UEP_ID = 1465201818
SECOSYSTEM_ID = 1389497586
SECOSYSTEM_NEXT_ID = 1519280514
AUTOMATYZACJE_ID = 1462623765
VSONE_ID = 1177770130
CHECK_OPEN_PRS = frozenset((DYDAKTYKA_ID, CHEF_ID, UEP_ID, SECOSYSTEM_ID, SECOSYSTEM_NEXT_ID, AUTOMATYZACJE_ID, VSONE_ID))
PROJECTS = {
    AGF_ID: "OtisRed/agent-github-flow",
    1444254170: "OtisRed/autotranskrypcja",
    DYDAKTYKA_ID: "OtisRed/dydaktyka",
    CHEF_ID: "OtisRed/Jedzenie",
    UEP_ID: "OtisRed/przewodnik-uep",
    SECOSYSTEM_ID: "OtisRed/SEcosystem",
    SECOSYSTEM_NEXT_ID: "OtisRed/SEcosystem-Next",
    AUTOMATYZACJE_ID: "OtisRed/automatyzacje",
    VSONE_ID: "OtisRed/VSonenote-plugin",
}


def extra_roots():
    config = plain(Path.home() / ".agf-workspaces.json")
    if not config.exists():
        return {}
    raw = json.loads(config.read_text(encoding="utf-8-sig"))
    require(isinstance(raw, dict) and set(raw) <= {str(k) for k in PROJECTS if k != AGF_ID},
            "unknown workspace project")
    require(all(isinstance(v, str) and Path(v).is_absolute() for v in raw.values()),
            "expected absolute workspace paths")
    return {int(k): Path(v) for k, v in raw.items()}


def pilot_root(project=AGF_ID):
    root = Path(next(trees())["worktree"]).resolve()
    require(Path.cwd().resolve() == root, "run from primary checkout")
    require(repository().lower() == PROJECTS[project].lower(), "unexpected workspace origin")
    if project != AGF_ID:
        require(extra_roots().get(project) == root, "unregistered primary")
    for folder in (".worktrees", ".tmp"):
        require(plain(root / folder).is_dir() and not git("ls-files", "--", folder),
                "prepare ignored project directories first")
        git("check-ignore", folder + "/agf-probe")
    return root


def request(task, owner):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", owner), "invalid owner")
    return dict(key=task.key, owner=owner, root=str(task.root), origin=origin_id())


def reserve(task, owner):
    ticket = plain(task.record.with_suffix(".request"))
    expected = request(task, owner)
    if task.record.exists():
        data = task.read()
        require(data["state"] == "active" and
                data.get("reservation") == dict(owner=owner, state="held"), "task unavailable")
        print(data["path"])
    elif ticket.exists():
        require(json.loads(ticket.read_text(encoding="utf8")) == expected, "already reserved")
    else:
        write(ticket, expected)


def prepare():
    root = pilot_root()
    failures = []
    for ticket in sorted((root / ".worktrees").glob("*.request")):
        try:
            task = Task(ticket.stem)
            with exclusive(task):
                payload = json.loads(plain(ticket).read_text(encoding="utf8"))
                owner = payload["owner"]
                require(payload == request(task, owner), "request mismatch")
                if task.record.exists():
                    reserve(task, owner)  # interrupted after activation
                else:
                    task.start(False, owner)
                ticket.unlink()
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            failures.append(ticket.name)
            print("pending", ticket.name, error)
    require(not failures, f"{len(failures)} preparation(s) pending")


LABEL = "workspace-requested"
PILOT = "OtisRed/agent-github-flow"
OWNER_ID = 28675024


def eligible(row):
    number = row["number"]
    return (type(number) is int and number > 0 and "pull_request" not in row
            and row["state"] == "open" and row["url"] == f"https://api.github.com/repos/{PILOT}/issues/{number}"
            and any(label["name"] == LABEL for label in row["labels"]))


def label_event(number):
    events = api(PILOT, f"issues/{number}/events?per_page=100", True)
    relevant = [e for e in events if e["event"] in ("closed", "reopened", "transferred")
                or (e["event"] in ("labeled", "unlabeled") and e["label"]["name"] == LABEL)]
    latest = max(relevant, key=lambda e: (e["created_at"], e["id"]), default=None)
    require(latest and latest["event"] == "labeled" and type(latest["id"]) is int
            and latest["id"] > 0 and (latest["actor"] or {}).get("id") == OWNER_ID,
            "missing or untrusted label grant")
    return latest["id"]


def verify_request(number, event):
    row = api(PILOT, f"issues/{number}")
    require(eligible(row) and row["number"] == number and label_event(number) == event,
            "workspace request changed")


READY_SQL = f"""SELECT w.repository_id, w.issue_number, w.comment_id
    FROM workspace_ready w JOIN issues i USING(repository_id, issue_number)
    WHERE w.repository_id IN ({','.join(map(str, PROJECTS))}) AND i.generation=w.generation
      AND i.completed_generation=w.generation AND i.comment_id=w.comment_id
      AND i.blocked_generation<w.generation AND i.uncertain_since IS NULL
      AND i.error_code IS NULL ORDER BY w.comment_id"""


def ready_snapshot():
    # Fixed read-only query under the service account. No remote input is code.
    program = (
        "import json, os, re, sqlite3, subprocess, sys\n"
        "db=sqlite3.connect('file:/var/lib/agent-github-flow-mvp/state.sqlite?mode=ro', uri=True)\n"
        "marker=db.execute(\"SELECT 1 FROM sqlite_schema WHERE name='agf_postgres_release_binding'\").fetchone()\n"
        "if not marker:\n"
        f"    print(json.dumps(db.execute({READY_SQL!r}).fetchall()))\n"
        "else:\n"
        "    db.close()\n"
        "    unit='/usr/bin/systemctl'\n"
        "    pid=int(subprocess.check_output([unit,'show','agent-github-flow-mvp.service','-p','MainPID','--value'],timeout=5))\n"
        "    if pid<=1: raise RuntimeError('No active PostgreSQL release')\n"
        "    with open(f'/proc/{pid}/cmdline','rb') as f: argv=f.read().decode().rstrip('\\0').split('\\0')\n"
        "    entry,=[a for a in argv if re.fullmatch(r'/opt/agent-github-flow-mvp/releases/main-[0-9a-f]{40}/src/mvp_service\\.py',a)]\n"
        "    stat=os.stat(entry)\n"
        "    if os.path.realpath(entry)!=entry or stat.st_uid!=0 or stat.st_mode&0o022: raise RuntimeError('Untrusted entrypoint')\n"
        "    profile='/etc/agent-github-flow-mvp/postgres-release.json'\n"
        "    config='/etc/agent-github-flow-mvp/config.json'\n"
        "    if argv[argv.index('--postgres-release-profile')+1]!=profile or config not in argv: raise RuntimeError('Different active profile')\n"
        f"    wanted={list(PROJECTS)!r}\n"
        "    flags=[item for repo in wanted for item in ('--workspace-repository',str(repo))]\n"
        "    output=subprocess.check_output([sys.executable,'-E','-s','-B',entry,'workspace-ready-postgres-release',config,'--postgres-release-profile',profile,*flags],timeout=18)\n"
        "    print(output.decode(),end='')\n"
    )
    raw = subprocess.check_output(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
         "-o", "ConnectTimeout=10", "mikrus", "runuser -u agent-flow -- python3 -I -B -"],
        input=program, encoding="utf8", timeout=30)
    return split_snapshot(json.loads(raw))


def split_snapshot(rows):
    require(isinstance(rows, list), "invalid ready snapshot")
    groups = {}
    for row in rows:
        require(isinstance(row, list) and len(row) == 3
                and all(type(n) is int and 0 < n < 2**63 for n in row)
                and row[0] in PROJECTS, "invalid ready row")
        project, number, event = row
        group = groups.setdefault(project, {})
        require(number not in group, "duplicate ready handoff")
        group[number] = event
    return groups


def current_project():
    name = repository().lower()
    matches = [pid for pid, slug in PROJECTS.items() if slug.lower() == name]
    require(len(matches) == 1, "unknown workspace origin")
    return matches[0]


def check_start_route(task, codex, host_required):
    """A missing Windows reservation is not a request for a host checkout."""
    require(not host_required or codex, "--host-required requires --codex")
    if not codex:
        return
    slug = github_slug(git("remote", "get-url", "origin"))
    enrolled = slug.lower() == PROJECTS[AGF_ID].lower() or task.root in extra_roots().values()
    require(not enrolled or host_required,
            "AGF prepares worktrees here. Check agent-ready, wait for .worktrees/<issue>-ready-<commentID> "
            "and claim it. If missing, inspect AGF workspace requests and the AGF .ready-status report. "
            "Use --host-required only for a mandatory host checkout.")


def check_host_duplicate(task):
    """Under the primary's mutex, protect both prepared and legacy work."""
    prefix = task.key.split("-")[0]
    if prefix.isdigit():
        number = int(prefix)
        require(not any(row.get("issue") == number and row["state"] != "complete"
                        for row in records(task.root)) and not legacy_checkout(number),
                "existing issue workspace: inspect it before requesting a host checkout")


def legacy_checkout(number):
    pattern = re.compile(rf"(?<![0-9]){number}(?![0-9])")
    for tree in list(trees())[1:]:
        path = Path(tree["worktree"])
        label = path.parent.name if path.parent.parent.name == "worktrees" else path.name
        if pattern.search(tree.get("branch", "")) or pattern.search(label):
            return True
    return False


def records(root):
    for path in (root / ".worktrees").glob("*.json"):
        yield json.loads(plain(path).read_text(encoding="utf8"))


def waiting(data):
    return data.get("reservation", {}).get("state") == "ready" and data["state"] != "complete"


def vacant(root, number):
    rows = list(records(root))
    return (sum(map(waiting, rows)) < 3 and not legacy_checkout(number)
            and not any(d.get("issue") == number and d["state"] != "complete" for d in rows)
            and not any((root / ".worktrees").glob(f"{number}-*.request"))
            and not (root / ".worktrees" / f"{number}.request").exists())


def expire_ready(task, now):
    data = task.read()
    if not waiting(data) or now - data.get("prepared_at", now) < 86400:
        return
    require(data["state"] == "active" and not data["managed"] and not data.get("pr")
            and not data["files"] and not task.record.with_suffix(".request").exists(),
            "reserved resources")
    require(data.get("grant") and data.get("created_by") == "git"
            and task.key == f"{data['issue']}-ready-{data['grant']}", "not automatic")
    sha = data["base"]
    path = checkout(task, data, sha)
    require(path and plain(task.temp).is_dir() and not any(task.temp.iterdir()), "inspect scratch")
    require(not git("ls-remote", "--heads", "origin", "refs/heads/" + task.branch),
            "published workspace")
    require(checkout(task, data, sha) == path, "checkout changed")
    git("worktree", "remove", str(path))
    git("update-ref", "-d", "refs/heads/" + task.branch, sha)
    task.temp.rmdir()
    data.update(state="complete", reservation=dict(state="expired"))
    write(task.record, data)


def issues_with_open_pr(project):
    # Older branches may have no issue number. Use the same Refs line as admission.
    pulls = api(PROJECTS[project], "pulls?state=open&per_page=100", pages=True)
    pattern = re.compile(r"^\s*Refs\s+#([0-9]+)\s*$", re.IGNORECASE | re.MULTILINE)
    return {int(n) for pull in pulls for n in pattern.findall(pull["body"] or "")}


def reconcile_ready(root, snapshot, now, project=AGF_ID, capacity=3):
    blocked = []
    for data in list(records(root)):
        if (waiting(data) and "-ready-" in data["key"]
                and now - data.get("prepared_at", now) >= 86400):
            task = Task(data["key"])
            try:
                with exclusive(task):
                    expire_ready(task, now)
            except (ValueError, OSError, subprocess.SubprocessError):
                blocked.append(task.key)
    linked = None
    for number, event in snapshot.items():
        if capacity <= 0:
            break
        key = f"{number}-ready-{event}"
        task = Task(key)
        with exclusive(task):
            if task.record.exists() or not vacant(root, number):
                continue
            if project in CHECK_OPEN_PRS:
                if linked is None:
                    linked = issues_with_open_pr(project)
                if number in linked:
                    blocked.append(key)
                    continue
            require(ready_snapshot().get(project, {}).get(number) == event, "changed handoff")
            task.start(False, grant=event)
            capacity -= 1
    return blocked


def reconcile_projects(primary, snapshot, now):
    blocked = []
    roots = {AGF_ID: primary}
    remaining = 8
    try:
        roots.update(extra_roots())
    except (ValueError, OSError) as error:
        blocked.append(f"config/{type(error).__name__}")
        remaining -= 3 * (len(PROJECTS) - 1)
    validated = {}
    for project, root in roots.items():
        try:
            with contextlib.chdir(plain(root)):
                pilot_root(project)
                remaining -= sum(map(waiting, records(root)))
                validated[project] = root
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            blocked.append(f"{project}/{type(error).__name__}")
            remaining -= 3
    for project, root in validated.items():
        try:
            with contextlib.chdir(plain(root)):
                pilot_root(project)
                existing = sum(map(waiting, records(root)))
                failures = reconcile_ready(root, snapshot.get(project, {}), now,
                                           project, max(0, remaining))
                blocked.extend(f"{project}/{key}" for key in failures)
                remaining += existing - sum(map(waiting, records(root)))
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            blocked.append(f"{project}/{type(error).__name__}")
            remaining -= 3
    return blocked


def poll_ready():
    root = pilot_root()
    report = plain(root / ".worktrees" / ".ready-status")
    result = dict(at=datetime.now().astimezone().isoformat(), stage="snapshot")
    try:
        snapshot = ready_snapshot()
        result.update(stage="reconcile", count=sum(map(len, snapshot.values())))
        result["blocked"] = reconcile_projects(root, snapshot, datetime.now().timestamp())
        require(not result["blocked"], "inspect blocked workspace projects")
        result["stage"] = "ok"
    except Exception as error:
        result["error"] = type(error).__name__
        if isinstance(error, subprocess.CalledProcessError):
            result["exit"] = error.returncode
        raise
    finally:
        write(report, result)
        if "error" in result:
            write(plain(report.with_name(".ready-last-error")), result)


def prepare_label(number):
    task = Task(f"{number}-workspace")
    event = label_event(number)
    with exclusive(task):
        verify_request(number, event)
        if not task.record.exists():
            require(vacant(task.root, number), "capacity or existing workspace")
            task.start(False, grant=event)
        data = task.read()
        require(data.get("grant") == event and data["state"] == "active"
                and data["issue"] == number and data["managed"] is False,
                "different or completed workspace")
        require(data["reservation"]["state"] in ("ready", "held"), "already released")
        verify_request(number, event)
        run("gh", "api", "--hostname", "github.com", "--method", "DELETE",
            f"repos/{PILOT}/issues/{number}/labels/{LABEL}", "--silent")


def watch_once():
    pilot_root()
    rows = api(PILOT, f"issues?state=open&labels={LABEL}&per_page=100", True)
    failures = []
    for row in rows:
        if eligible(row):
            try:
                prepare_label(row["number"])
            except ValueError as error:
                failures.append(row["number"])
                print("blocked", row["number"], error)
    require(not failures, "inspect blocked workspace requests")


def claim(task, owner):
    request(task, owner)  # same owner syntax as local reservations
    data = task.read()
    require(data.get("grant") and data["state"] == "active" and not data["managed"]
            and data["reservation"] in (dict(state="ready"), dict(state="held", owner=owner)),
            "workspace unavailable")
    path = checkout(task, data, data["base"])
    require(path is not None, "missing workspace")
    if task.key == f"{data['issue']}-ready-{data['grant']}":
        project = current_project()
        require(ready_snapshot().get(project, {}).get(data["issue"]) == data["grant"], "changed handoff")
        if project in CHECK_OPEN_PRS and data["reservation"]["state"] == "ready":
            require(data["issue"] not in issues_with_open_pr(project), "issue has an open PR")
    sha = sync(protect_occupied=current_project() != AGF_ID)
    if sha != data["base"]:
        require(waiting(data) and git("merge-base", data["base"], sha) == data["base"],
                "inspect stale workspace")
        git("merge", "--ff-only", sha, cwd=path)
        require(checkout(task, data, sha) == path, "checkout changed")
        data["base"] = sha
    data["reservation"] = dict(owner=owner, state="held")
    write(task.record, data)
    print(path, data["base"], sep="\n")


def release(task, owner):
    data = task.read()
    require(data["state"] == "active" and data.get("reservation") ==
            dict(owner=owner, state="held"), "reservation mismatch")
    require(not task.record.with_suffix(".request").exists(), "pending request")
    data["reservation"]["state"] = "released"
    write(task.record, data)


def check_release(data):
    if "reservation" in data:
        require(data["reservation"].get("state") == "released", "worktree reserved")


def origin_id():
    return hashlib.sha256(git("remote", "get-url", "origin").encode()).hexdigest()


def register(task, data, args):
    if "grant" in data:
        require(data["reservation"]["state"] == "held", "claim workspace first")
    require(data["state"] == "active", "task no longer active")
    for field in ("issue", "pr"):
        value = getattr(args, field)
        if value is not None:
            require(value > 0 and data.get(field) in (None, value), "invalid or conflicting " + field)
            data[field] = value
    if args.attachment:
        require(data["managed"] is True, "attachment requires a Codex location")
        data["attachment"] = args.attachment
    if args.disposable:
        files = inventory(task.temp)
        for name in args.disposable:
            require(name in files and name not in data["files"], "unknown or already registered file")
            data["files"][name] = files[name]
    write(task.record, data)



def repository():
    url = git("remote", "get-url", "origin")
    require(url == git("remote", "get-url", "--push", "--all", "origin"), "different push target")
    slug = github_slug(url)
    require(slug, "expected GitHub origin")
    return slug


def github_slug(url):
    match = re.fullmatch(r"(?:https://github.com/|git@github.com:)([\w.-]+/[\w.-]+?)(?:\.git)?", url)
    return match[1] if match else ""


def api(repo, endpoint, pages=False):
    args = ["gh", "api", "--hostname", "github.com", "repos/" + repo + "/" + endpoint]
    if pages:
        return [row for page in json.loads(run(*args, "--paginate", "--slurp")) for row in page]
    return json.loads(run(*args))


def cycle(repo, issue):
    path = f"issues/{issue}"
    events = api(repo, path + "/events?per_page=100", True)
    def timestamp(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    history = sorted((e for e in events if e["event"] in ("closed", "reopened")),
                     key=lambda e: (timestamp(e["created_at"]), e["id"]))
    info = api(repo, path)
    require(history and history[-1]["event"] == "closed" and info["state"] == "closed"
            and info["number"] == issue and "pull_request" not in info
            and len({e["id"] for e in history}) == len(history), "no verified closure")
    reopened = next((e for e in reversed(history) if e["event"] == "reopened"), None)
    start = timestamp(reopened["created_at"] if reopened else info["created_at"])
    last = history[-1]
    require(last["id"] > 0 and start <= min(timestamp(info["closed_at"]),
                                          timestamp(last["created_at"])), "inconsistent cycle")
    return last["id"]


def source(repo, data):
    pr = api(repo, f"pulls/{data['pr']}")
    head = pr["head"]
    require(pr["merged"] and pr["base"]["ref"] == "smoke"
            and head["repo"]["full_name"].lower() == repo.lower()
            and head["ref"] == data["branch"]
            and re.findall(r"(?im)^Refs[ \t]+#(\d+)[ \t]*\r?$", pr["body"] or "")
            == [str(data["issue"])], "PR mismatch")
    for sha in (pr["merge_commit_sha"], head["sha"]):
        require(git("merge-base", sha, "refs/remotes/origin/smoke") == sha,
                "integration unverified, fetch smoke or inspect squash")
    return head["sha"]


def branches(task, sha):
    name = "refs/heads/" + task.branch
    local = git("for-each-ref", "--format=%(objectname)", name)
    remote = git("ls-remote", "--refs", "origin", name)
    require(local in ("", sha) and remote in ("", sha + "\t" + name), "branch moved")
    return name, local, remote


def binding(data, path):
    # Observations never grant permission to remove a checkout.
    if not data["managed"]:
        return dict(created_by=data.get("created_by", "unknown"), attachment="not-applicable",
                    host_release="not-applicable")
    return dict(created_by=data.get("created_by", "unknown"),
                attachment=data.get("attachment", "unknown"),
                host_release="waiting" if path else "absent")


def checkout(task, data, sha):
    require(type(data["managed"]) is bool, "invalid ownership")
    path = plain(Path(data["path"]))
    expected = (Path.home() / ".codex" / "worktrees" / task.key / task.root.name
                if data["managed"] else task.root / ".worktrees" / task.key)
    require(path == expected, "path mismatch")
    matches = [t for t in trees() if Path(t["worktree"]) == path
               or t.get("branch") == "refs/heads/" + task.branch]
    if not matches and not path.exists():
        return None
    require(matches or not path.exists(), "unregistered directory")
    require(len(matches) == 1 and Path(matches[0]["worktree"]) == path,
            "ambiguous worktree or occupied branch")
    require("locked" not in matches[0], "git lock")
    require(path.is_dir(), "stale git registration")
    require("detached" not in matches[0], "detached checkout")
    require(not Path.cwd().resolve().is_relative_to(path), "current working directory")
    require(matches[0]["HEAD"] == sha
            and matches[0].get("branch") == "refs/heads/" + task.branch,
            "worktree branch or SHA changed")
    require(not git("--no-optional-locks", "status", "--porcelain", "--ignored",
                    "--untracked-files=all", cwd=path), "dirty or ignored files")
    return path


def remove_scratch(path, digest):
    plain(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe scratch file")
    if os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
        delete_readonly(path, digest, info)
    else:
        path.unlink()


def delete_readonly(path, digest, expected):
    # Work on one exclusive handle. Never chmod a path or change an ACL.
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    dispose = kernel.SetFileInformationByHandle
    dispose.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    dispose.restype = wintypes.BOOL
    # GENERIC_READ | DELETE, no sharing, OPEN_EXISTING, OPEN_REPARSE_POINT
    handle = create(str(path), 0x80010000, 0, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(os.path.samestat(expected, info) and info.st_nlink == 1
                and stat.S_ISREG(info.st_mode), "unsafe scratch file")
        require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                "unknown or changed scratch files")
        # FileDispositionInfoEx: DELETE | IGNORE_READONLY_ATTRIBUTE
        flags = wintypes.DWORD(0x11)
        if not dispose(handle, 21, ctypes.byref(flags), ctypes.sizeof(flags)):
            raise ctypes.WinError(ctypes.get_last_error())


def clear_files(task, data):
    files = inventory(task.temp)
    require(files.items() <= data["files"].items(), "unknown or changed scratch files")
    return files


def publish(repo, data, event, environment):
    if environment == "docker":
        environment = "removed"
    issue = data["issue"]
    temp = "removed" if data["files"] else "not-created"
    marker = f"[ARCHIVE-CLEANUP]\nCycle: {event}\n"
    body = (marker + f"Scope: code\nWorktrees: removed\nBranches: removed\n"
            f"Temporary: {temp}\nEnvironment: {environment}")
    path = f"issues/{issue}/comments"
    me = int(run("gh", "api", "--hostname", "github.com", "user", "--jq", ".id"))

    def latest():
        rows = api(repo, path + "?per_page=100", True)
        return next((r for r in reversed(rows) if r["user"]["id"] == me
                     and r["body"].replace("\r\n", "\n").startswith(marker)), None)

    row = latest()
    require(cycle(repo, issue) == event, "closure changed")
    if row and row["body"].replace("\r\n", "\n") == body:
        require(row["created_at"] == row["updated_at"], "edited receipt")
        return
    require(not row or ": blocked" in row["body"], "inspect different receipt")
    run("gh", "api", "--hostname", "github.com", f"repos/{repo}/{path}", "-f", "body=" + body)
    row = latest()
    require(row and row["body"].replace("\r\n", "\n") == body, "receipt unverified")


def cleanup(task, data, args, *, approval=None, details=None):
    details = {} if details is None else details
    details['stage'] = 'verify'
    check_release(data)
    require(data.get("pr") and data.get("issue"), "register PR and issue first")
    if args.environment:
        require(bool(data.get("docker")) == (args.environment == "docker"), "environment changed")
    repo = repository()
    event = cycle(repo, data["issue"])
    require(data.get("cycle", event) == event, "different closure, inspect manually")
    if args.apply:
        require(Path.cwd().resolve() == task.root, "apply only from primary checkout")
        require(args.released and args.environment, "confirm release and environment")
    if approval:
        require(event == approval["cycle"], "new cycle requires fresh release")
        require(data.get("environment", args.environment) == args.environment, "environment changed")
    if args.apply:
        details["stage"] = "sync-branches"
        sync()
    details["stage"] = "verify"
    sha = source(repo, data)
    if approval:
        require(sha == approval["sha"], "PR head changed")
    name, local, remote = branches(task, sha)
    if approval and remote:
        branch = api(repo, "branches/" + task.branch)
        require(branch["protected"] is False and branch["commit"]["sha"] == sha,
                "protected or changed branch")
    path = checkout(task, data, sha)
    files = clear_files(task, data)
    require(not api(repo, f"pulls?state=open&head={repo.split('/')[0]}:{task.branch}")
            and not api(repo, f"pulls?state=open&base={task.branch}"), "open PR")
    print(json.dumps(dict(cycle=event, sha=sha, worktree=bool(path), managed=data["managed"],
                          local=bool(local), remote=bool(remote), files=list(files),
                          **binding(data, path))))
    if not args.apply:
        if data.get("docker"):
            print(json.dumps(docker_call("teardown", data["docker"], False)))
        if path and data["managed"]:
            print("blocked: release in host, then retry")
        return
    require(not path or not data["managed"], "release in host, then retry")
    require(cycle(repo, data["issue"]) == event, "closure changed")
    if data["state"] == "complete":
        require(not (local or remote or path or files or task.temp.exists()), "resources reused")
        require(data.get("environment") == args.environment, "environment changed")
        details["stage"] = "publish-receipt"
        publish(repo, data, event, args.environment)
        return
    if data.get("docker"):
        require(args.environment == "docker", "environment changed")
        details["stage"] = "teardown-environment"
        docker_call("teardown", data["docker"], True)
    details["stage"] = "persist-progress"
    data.update(state="cleaning", cycle=event, environment=args.environment,
                host_release=binding(data, path)["host_release"])
    write(task.record, data)
    details["stage"] = "remove-worktree"
    if path:
        require(checkout(task, data, sha) == path, "checkout changed")
        git("worktree", "remove", str(path), cwd=task.root)
    require(checkout(task, data, sha) is None, "worktree remains")
    details["stage"] = "remove-branches"
    if remote:
        git("push", "--no-follow-tags", "--force-with-lease=" + name + ":" + sha, "origin", ":" + name)
    if local:
        require(checkout(task, data, sha) is None, "branch occupied")
        git("update-ref", "-d", name, sha)
    require(not any(branches(task, sha)[1:]), "branch remains")
    details["stage"] = "remove-temporary-files"
    for filename, digest in clear_files(task, data).items():
        remove_scratch(task.temp / filename, digest)
    if task.temp.exists():
        task.temp.rmdir()
    details["stage"] = "publish-receipt"
    publish(repo, data, event, args.environment)
    details["stage"] = "persist-completion"
    data.update(state="complete")
    write(task.record, data)
    print("verified")


def inbox():
    return plain(Path(os.environ["LOCALAPPDATA"]) / "AGF" / "cleanup")


def identity(data):
    fields = ("key", "origin", "base", "branch", "path", "managed", "files", "issue", "pr")
    if "docker" in data:
        fields += ("docker",)
    return {k: data[k] for k in fields}


def enqueue(task, data, args):
    check_release(data)
    require(data.get("pr") and data.get("issue"), "register PR and issue first")
    require(args.released and args.environment and data["state"] == "active",
            "confirm done, release and environment for an active task")
    require(Path.cwd().resolve() == task.root, "queue only from primary checkout")
    if args.environment:
        require(bool(data.get("docker")) == (args.environment == "docker"), "environment changed")
    repo = repository()
    event = cycle(repo, data["issue"])
    sha = source(repo, data)
    branches(task, sha)
    clear_files(task, data)
    owner = int(run("gh", "api", "--hostname", "github.com", "user", "--jq", ".id"))
    ticket = dict(root=str(task.root), record=identity(data), cycle=event, sha=sha,
                  owner=owner, environment=args.environment)
    folder = inbox()
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(str(task.record).encode()).hexdigest()
    dest = plain(folder / (name + ".json"))
    if dest.exists():
        require(json.loads(dest.read_text(encoding="utf8")) == ticket, "different pending release")
    else:
        write(dest, ticket)
    print("queued", dest)


BLOCKERS = {
    "repository busy", "unsafe scratch file",
    "unknown or changed scratch files", "legacy lock",
    "worktree reserved", "waiting for host", "git lock", "unregistered directory", "ambiguous worktree or occupied branch",
    "stale git registration", "detached checkout", "current working directory",
    "worktree branch or SHA changed", "dirty or ignored files", "invalid ownership",
    "account changed", "resource registration changed", "new cycle requires fresh release",
    "no verified closure", "protected or changed branch", "branch moved", "open PR",
    "PR head changed", "release in host, then retry", "path mismatch", "environment changed",
}


def retry_reason(error):
    # Never include arbitrary exception text, process arguments or credentials.
    reason = str(error)
    if type(error) is ValueError and reason in BLOCKERS:
        return reason
    return type(error).__name__


def local_state(task, ticket, details):
    data = task.read()
    require(identity(data) == ticket["record"], "resource registration changed")
    require(data["state"] in ("active", "cleaning", "complete"), "unexpected task state")
    details["key"] = task.key
    check_release(data)
    if data["state"] != "complete":
        path = checkout(task, data, ticket["sha"])
        clear_files(task, data)
        details.update(binding(data, path))
        if path and data["managed"]:
            details.update(outcome="waiting-host", reason="waiting for host")
            return None
    return data


@contextlib.contextmanager
def queued_task(ticket_path):
    ticket = json.loads(plain(ticket_path).read_text(encoding="utf8"))
    root = plain(Path(ticket["root"]))
    with contextlib.chdir(root):
        task = Task(ticket["record"]["key"])
        require(task.root == root, "different primary checkout")
        yield task, ticket


def retry_one(ticket_path, details):
    details["stage"] = "validate-ticket"
    with queued_task(ticket_path) as (task, ticket):
        details["key"] = task.key
        details["stage"] = "acquire-repository"
        with exclusive(task, delays=(0.2, 0.5, 1, 2)):
            details["stage"] = "verify-local"
            data = local_state(task, ticket, details)
            if data is None:
                return
            details["stage"] = "verify-account"
            require(int(run("gh", "api", "--hostname", "github.com", "user",
                            "--jq", ".id")) == ticket["owner"], "account changed")
            if data["state"] != "complete":
                opts = argparse.Namespace(apply=True, released=True, environment=ticket["environment"])
                cleanup(task, data, opts, approval=ticket, details=details)
            require(task.read()["state"] == "complete", "cleanup incomplete")
            details["stage"] = "retire-ticket"
            ticket_path.unlink()


def inspect_local(path, details):
    # Advisory only. A real retry checks again under the repository mutex.
    with queued_task(path) as (task, ticket):
        require(not task.record.with_suffix(".lock").exists(), "legacy lock")
        if local_state(task, ticket, details) is not None:
            details["outcome"] = "needs-verification"


def queue_results(paths, action):
    for path in paths:
        details = dict(ticket=path.stem)
        try:
            action(path, details)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            details.update(outcome="blocked", reason=retry_reason(error))
        if "outcome" in details:
            yield details


def docker_call(name, *args):
    module = runpy.run_path(str(Path(__file__).with_name("docker_cleanup.py")))
    return module[name](*args)


def docker_report(apply):
    projects = {PROJECTS[k]: root for k, root in extra_roots().items()}
    report = docker_call("maintain", projects, apply)
    print(json.dumps(report))
    return report


def retry(ticket_id=None):
    folder = inbox()
    enabled = ticket_id is None and plain(folder.parent / "docker.enabled").is_file()
    if ticket_id is not None:
        require(re.fullmatch(r"[a-f0-9]{64}", ticket_id), "invalid cleanup ticket ID")
        ticket = plain(folder / (ticket_id + ".json"))
        require(ticket.is_file(), "cleanup ticket missing")
    elif not folder.exists() and not enabled:
        return

    # Serialize both modes so a scoped retry cannot overwrite a concurrent report.
    report = plain(folder.parent / "cleanup-last-retry.json")
    with plain(folder.parent / ".cleanup-retry-mutex").open("a+b") as lock:
        acquire(lock, (0.2, 0.5, 1, 2))
        if ticket_id is None:
            paths = sorted(folder.glob("*.json"))
            previous = []
        else:
            require(ticket.is_file(), "cleanup ticket missing")
            paths = [ticket]
            snapshot = json.loads(report.read_text(encoding="utf8")) if report.exists() else {}
            previous = [row for row in snapshot.get("pending", []) if row.get("ticket") != ticket_id]

        pending = list(queue_results(paths, retry_one))
        if enabled:
            try:
                write(plain(folder.parent / "docker-last.json"), docker_report(True))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                pending.append(dict(key="docker", outcome="blocked", reason=retry_reason(error)))
        for details in pending:
            print("pending", json.dumps(details))
        write_retry_report(report, previous + pending, ticket_id)
        failures = sum(row["outcome"] != "waiting-host" for row in pending)
        require(not failures, f"{failures} cleanup(s) pending due to errors")


def write_retry_report(report, pending, ticket_id):
    waiting = sum(row["outcome"] == "waiting-host" for row in pending)
    write(report, dict(observed_at=datetime.now().astimezone().isoformat(),
                       scope="all" if ticket_id is None else ticket_id, pending=pending,
                       waiting_host=waiting, blocked=len(pending) - waiting))


def lock_once(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def acquire(handle, delays):
    for delay in (*delays, None):
        try:
            lock_once(handle)
            return
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            if delay is None:
                raise ValueError("repository busy") from error
            time.sleep(delay)


@contextlib.contextmanager
def exclusive(task, *, delays=()):
    # Retry only acquisition. Never replay a partially executed cleanup.
    require(not task.record.with_suffix(".lock").exists(), "legacy lock")
    with plain(task.record.parent / ".task-mutex").open("a+b") as handle:
        acquire(handle, delays)
        yield


def scheduled_python(xml, script):
    import xml.etree.ElementTree as ET
    try:
        job = ET.fromstring(xml)
    except ET.ParseError as error:
        raise ValueError("invalid cleanup task XML") from error
    actions = job.find("{*}Actions")
    require(actions is not None and len(actions) == 1 and
            actions[0].tag.split("}")[-1] == "Exec", "expected one cleanup action")
    action = actions[0]
    require(action.findtext("{*}Arguments") == f'-I -B "{script}" retry'
            and Path(action.findtext("{*}WorkingDirectory") or "") == script.parent,
            "unexpected cleanup script or arguments")
    exe = Path(action.findtext("{*}Command") or "")
    require(exe.is_absolute() and exe.name.lower() in ("python.exe", "pythonw.exe")
            and exe.is_file()
            and "windowsapps" not in str(exe).lower(), "expected standalone cleanup Python")
    console = exe.with_name("python.exe")
    require(console.is_file(), "missing console interpreter")
    return console


def scheduled_run(executable, script, action):
    """Keep the CLI and its children on a private non-visible Windows console."""
    require(action in ("retry", "prepare", "poll-ready"), "unexpected scheduled action")
    directory = inbox().parent
    directory.mkdir(parents=True, exist_ok=True)
    report = dict(started=datetime.now().astimezone().isoformat(), action=action)
    try:
        result = subprocess.run(
            [str(executable.with_name("python.exe")), "-I", "-B", str(script), action],
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        report["exit"] = result.returncode
        return result.returncode
    except OSError as error:
        report.update(error=type(error).__name__, exit=1)
        raise
    finally:
        report["finished"] = datetime.now().astimezone().isoformat()
        write(plain(directory / f"last-{action}.json"), report)
        if report["exit"]:
            write(plain(directory / f"error-{action}.json"), report)


def use_cleanup_python():
    # The Store launcher may redirect LocalAppData even when paths print identically.
    query = Path(os.environ["SystemRoot"]) / "System32" / "schtasks.exe"
    raw = subprocess.check_output([str(query), "/Query", "/TN", "AGF cleanup", "/XML"])
    xml = raw.decode("utf-16" if raw.startswith(b"\xff\xfe") else "oem")
    installed = Path.home() / ".codex/skills/github-flow/scripts/task.py"
    exe = scheduled_python(xml, installed)
    if Path(sys.executable) == exe:
        return
    require("AGF_CLEANUP_REEXEC" not in os.environ, "cleanup interpreter mismatch")
    result = subprocess.run([str(exe), "-I", "-B", str(Path(__file__).absolute()), *sys.argv[1:]],
                            env=dict(os.environ, AGF_CLEANUP_REEXEC="1"))
    sys.exit(result.returncode)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start")
    start.add_argument("--codex", action="store_true")
    start.add_argument("--host-required", action="store_true",
                       help="attest that the host explicitly requires its own worktree location")
    add = commands.add_parser("register")
    add.add_argument("--issue", type=int)
    add.add_argument("--pr", type=int)
    add.add_argument("--attachment", choices=("unknown", "pending", "attached", "failed"))
    add.add_argument("--disposable", action="append")
    clean = commands.add_parser("cleanup")
    clean.add_argument("--apply", action="store_true")
    clean.add_argument("--released", action="store_true")
    clean.add_argument("--environment", choices=("removed", "not-created", "retained", "docker"))
    clean.add_argument("--queue", action="store_true")
    for action in ("request", "release", "claim"):
        commands.add_parser(action).add_argument("--owner", required=True)
    commands.add_parser("docker-overlay")
    for command in commands.choices.values():
        command.add_argument("key")
    commands.add_parser("docker-plan")
    commands.add_parser("check-pilot")
    commands.add_parser("poll-ready")
    commands.add_parser("watch-once")
    commands.add_parser("prepare")
    commands.add_parser("retry").add_argument("--ticket", help="retry only this queued ticket ID")
    commands.add_parser("queue-status").add_argument(
        "--inspect-local", action="store_true", help="read-only local checks without GitHub or cleanup")
    project = commands.add_parser("project")
    project.add_argument("repository")
    project.add_argument("--prepare-agf", action="store_true",
                         help="prepare local directories for VSone Windows registration")
    project.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if os.name == "nt" and (args.action in ("retry", "queue-status") or getattr(args, "queue", False)):
        use_cleanup_python()
    if args.action == "queue-status":
        folder = inbox()
        report = plain(folder.parent / "cleanup-last-retry.json")
        paths = sorted(folder.glob("*.json"))
        status = dict(queued=[p.stem for p in paths],
                      last_retry=json.loads(report.read_text(encoding="utf8")) if report.exists() else None)
        if args.inspect_local:
            status["local"] = list(queue_results(paths, inspect_local))
        print(json.dumps(status))
        return
    if args.action == "docker-plan":
        docker_report(False)
        return
    if args.action == "check-pilot":
        pilot_root()
        return
    if args.action == "project":
        print(json.dumps(project_plan(args.repository, args.apply, prepare_agf=args.prepare_agf)))
        return
    if args.action in ("retry", "prepare", "watch-once", "poll-ready"):
        os.environ.update(GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1", GCM_INTERACTIVE="Never")
        if args.action == "retry":
            return retry(args.ticket)
        return {"prepare": prepare, "watch-once": watch_once, "poll-ready": poll_ready}[args.action]()
    if args.action in ("request", "release", "claim"):
        pilot_root(AGF_ID if args.action == "request" else current_project())
    task = Task(args.key)
    if args.action == "start":
        check_start_route(task, args.codex, args.host_required)
        ensure_ignored(task.root)
    if args.action == "cleanup" and not (args.apply or args.queue):
        cleanup(task, task.read(), args)
        return
    with exclusive(task):
        if args.action == "start":
            if args.host_required:
                check_host_duplicate(task)
            task.start(args.codex)
        elif args.action == "docker-overlay":
            data = task.read()
            require(Path.cwd().resolve() == task.root and task.temp.is_dir(), "expected primary checkout and scratch")
            overlay = docker_call("override", data, repository())
            write(task.record, data)
            print(json.dumps(overlay))
        elif args.action == "request":
            reserve(task, args.owner)
        elif args.action == "claim":
            claim(task, args.owner)
        elif args.action == "release":
            release(task, args.owner)
        elif args.action == "cleanup":
            require(not (args.queue and args.apply), "choose queue or apply")
            if args.queue:
                enqueue(task, task.read(), args)
            else:
                cleanup(task, task.read(), args)
        else:
            register(task, task.read(), args)


if __name__ == "__main__":
    try:
        if os.name == "nt" and Path(sys.executable).name.lower() == "pythonw.exe":
            require(len(sys.argv) == 2, "expected scheduled action")
            sys.exit(scheduled_run(Path(sys.executable), Path(__file__).absolute(), sys.argv[1]))
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as error:
        sys.exit(f"blocked: {error}")
