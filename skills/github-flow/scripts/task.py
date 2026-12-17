"""Shared GitHub Flow task workspace CLI. Use from any checkout of the repo."""
import argparse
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


def sync():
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
    tmp = plain(path.with_suffix(".writing"))
    with tmp.open("x", encoding="utf8") as f:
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

    def start(self, managed):
        require(not self.record.exists() and not self.temp.exists(), "task exists")
        sha = sync()
        path = (Path.home() / ".codex" / "worktrees" / self.key / self.root.name
                if managed else self.root / ".worktrees" / self.key)
        require(not plain(path).exists(), "destination exists")
        data = dict(key=self.key, branch=self.branch, path=str(path), base=sha,
                    origin=origin_id(), managed=managed, files={}, state="creating",
                    issue=int(self.key.split("-")[0]) if self.key[0].isdigit() else None)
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


def origin_id():
    return hashlib.sha256(git("remote", "get-url", "origin").encode()).hexdigest()


def register(task, data, args):
    require(data["state"] == "active", "task no longer active")
    for field in ("issue", "pr"):
        value = getattr(args, field)
        if value is not None:
            require(value > 0 and data.get(field) in (None, value), "invalid or conflicting " + field)
            data[field] = value
    if args.disposable:
        files = inventory(task.temp)
        for name in args.disposable:
            require(name in files and name not in data["files"], "unknown or already registered file")
            data["files"][name] = files[name]
    write(task.record, data)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start")
    start.add_argument("--codex", action="store_true")
    add = commands.add_parser("register")
    add.add_argument("--issue", type=int)
    add.add_argument("--pr", type=int)
    add.add_argument("--disposable", action="append")
    for command in commands.choices.values():
        command.add_argument("key")
    args = parser.parse_args()
    task = Task(args.key)
    if args.action == "start":
        ensure_ignored(task.root)
    lock = task.record.with_suffix(".lock")
    handle = lock.open("x")
    try:
        with handle:
            if args.action == "start":
                task.start(args.codex)
            else:
                register(task, task.read(), args)
    finally:
        lock.unlink()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as error:
        sys.exit(f"blocked: {error}")
