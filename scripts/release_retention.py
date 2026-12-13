"""Retain the active release and two verified rollback releases under the deploy lock."""
import argparse
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path


SHA = re.compile(r"[0-9a-f]{40}")


def sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Invalid release SHA")
    return value


def private_config(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError("Untrusted retention metadata")


def read_json(path, default):
    try:
        private_config(path)
    except FileNotFoundError:
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(data, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def referenced(paths):
    """Also retain releases still referenced by a running process."""
    by_path = {str(path): commit for commit, path in paths.items()}
    active = set()

    def include(value):
        active.update(commit for path, commit in by_path.items() if value == path or value.startswith(path + "/"))

    for proc in Path("/proc").glob("[0-9]*"):
        links = [proc / name for name in ("cwd", "exe", "root")]
        try:
            links += list((proc / "fd").iterdir())
        except FileNotFoundError:
            continue
        for link in links:
            try:
                include(os.readlink(link))
            except FileNotFoundError:
                continue
            except ProcessLookupError:
                continue
    return active


def run(root, prefix, active, *, managed=False, seed=(), pin=None, inspect=False):
    if prefix not in ("", "main-"):
        raise ValueError("Invalid release layout")
    root = root.resolve(strict=True)
    releases = root / "releases"
    if releases.resolve(strict=True) != releases:
        raise ValueError("Unexpected release directory")
    active = sha(active)
    if (root / "current").resolve(strict=True) != releases / (prefix + active):
        raise ValueError("Verified release differs from current")
    if any((root / name).exists() or (root / name).is_symlink()
           for name in ("pending", ".pending-next", "current.next", ".current-next")):
        return {"mode": "blocked", "reason": "activation-pending"}

    state_file = root / ".release-retention.json"
    initial = {"verified": [], "managed": {}, "schema_pins": []}
    state = read_json(state_file, initial)
    if set(state) != set(initial):
        raise ValueError("Invalid retention state")
    if seed and state != initial:
        raise ValueError("Existing history cannot be reseeded")
    recorded = [sha(value) for value in (seed or state["verified"])]
    state["verified"] = list(dict.fromkeys([active, *recorded]))
    pinned = set(map(sha, state["schema_pins"]))
    if pin:
        pinned.add(sha(pin))
    state["schema_pins"] = sorted(pinned)
    pinned.update(map(sha, read_json(root / "retention-pins.json", [])))

    def path_for(commit):
        return releases / (prefix + sha(commit))

    def identity(path):
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path
                or info.st_dev != releases.stat().st_dev):
            raise ValueError("Unsafe release directory")
        return [info.st_dev, info.st_ino]

    if managed:
        state["managed"][active] = identity(path_for(active))
    rollback = state["verified"][:3]
    for commit in rollback:
        identity(path_for(commit))
    preserve = set(rollback) | pinned
    for alias in root.iterdir():
        if alias.is_symlink():
            target = alias.resolve()
            if target.is_relative_to(releases) and target != releases:
                name = target.relative_to(releases).parts[0]
                if name.startswith(prefix) and SHA.fullmatch(name.removeprefix(prefix)):
                    preserve.add(name.removeprefix(prefix))
    plan = {}
    if len(rollback) == 3:
        for commit, expected in state["managed"].items():
            path = path_for(commit)
            if commit in preserve or not os.path.lexists(path):
                continue
            if identity(path) == expected:
                plan[commit] = path

    enabled = root / ".release-retention-enable"
    apply = os.path.lexists(enabled) and not inspect
    if apply:
        private_config(enabled)
    if plan:
        for commit in referenced(plan):
            del plan[commit]
        # refuse mounts, including bind mounts on the same filesystem
        mounts = [line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
        plan = {commit: path for commit, path in plan.items()
                if not any(mount == str(path) or mount.startswith(str(path) + "/") for mount in mounts)}
    if not inspect:
        save(state_file, state)
    deleted = []
    if apply:
        if not shutil.rmtree.avoids_symlink_attacks:
            raise RuntimeError("Safe directory removal is unavailable")
        for commit, path in plan.items():
            if (root / "current").resolve(strict=True) != path_for(active):
                raise ValueError("Active release changed during retention")
            if identity(path) != state["managed"][commit]:
                raise ValueError("Release changed during retention")
            shutil.rmtree(path)
            deleted.append(commit)
        for commit in deleted:
            del state["managed"][commit]
        state["verified"] = rollback
        save(state_file, state)
    return {"mode": "apply" if apply else "dry-run", "active": active, "rollback": rollback[1:],
            "pinned": sorted(preserve - set(rollback)), "candidates": list(plan), "deleted": deleted,
            "history_ready": len(rollback) == 3}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--active", required=True)
    parser.add_argument("--managed", action="store_true")
    parser.add_argument("--seed", action="append", default=[])
    parser.add_argument("--pin-previous")
    parser.add_argument("--inspect", action="store_true", help="Never write metadata or delete a release")
    parser.add_argument("--quiet-empty", action="store_true")
    args = parser.parse_args()
    result = run(args.root, args.prefix, args.active, managed=args.managed, seed=args.seed,
                 pin=args.pin_previous, inspect=args.inspect)
    if not args.quiet_empty or result.get("candidates") or result["mode"] == "blocked":
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

