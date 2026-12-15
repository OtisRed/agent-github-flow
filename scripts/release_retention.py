"""Retain the active release and two verified rollback releases under the deploy lock."""
import argparse
from datetime import datetime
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


def empty_state():
    return {"verified": [], "managed": {}, "schema_pins": [], "pin_details": {}, "prepared": {}}


def load_state(root):
    initial = empty_state()
    state = read_json(root / ".release-retention.json", initial)
    if not isinstance(state, dict) or set(state) not in (
        set(initial), set(initial) - {"pin_details", "prepared"}
    ):
        raise ValueError("Invalid retention state")
    return initial | state


def releases_directory(root, prefix):
    if prefix not in ("", "main-"):
        raise ValueError("Invalid release layout")
    root = root.resolve(strict=True)
    releases = root / "releases"
    if releases.resolve(strict=True) != releases:
        raise ValueError("Unexpected release directory")
    return root, releases


def identity(path, releases):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path
            or info.st_dev != releases.stat().st_dev):
        raise ValueError("Unsafe release directory")
    return [info.st_dev, info.st_ino]


def record_candidate(root, prefix, active, candidate, *, staging=None, failure=None):
    """Record the candidate inode under the same lock as its deployment."""
    root, releases = releases_directory(root, prefix)
    if (root / "current").resolve(strict=True) != releases / (prefix + sha(active)):
        raise ValueError("Verified release differs from current")
    candidate = sha(candidate)
    if candidate == active:
        raise ValueError("Cannot stage the active release")
    state = load_state(root)
    target = releases / (prefix + candidate)
    if staging is not None:
        if staging.parent != releases or not staging.name.startswith("." + prefix):
            raise ValueError("Invalid staging directory")
        if os.path.lexists(target):
            raise ValueError("Candidate destination already exists")
        marker = staging / "RELEASE_COMMIT"
        private_config(marker)
        if marker.read_text(encoding="utf-8").strip() != candidate:
            raise ValueError("Staging release SHA does not match")
        state["managed"][candidate] = identity(staging, releases)
        state["prepared"][candidate] = "prepared"
    elif (failure not in ("probe-failed", "activation-failed", "superseded")
          or candidate not in state["prepared"]
          or state["managed"].get(candidate) != identity(target, releases)):
        raise ValueError("Candidate failure requires a recorded release")
    else:
        state["prepared"][candidate] = failure
    save(root / ".release-retention.json", state)


def unmanaged_inventory(releases, prefix, managed):
    """Report unknown content without signing it up for deletion."""
    entries = []
    for path in sorted(releases.iterdir()):
        commit = path.name.removeprefix(prefix)
        info = path.lstat()
        if path.name.startswith(prefix) and managed.get(commit) == [info.st_dev, info.st_ino]:
            continue
        if stat.S_ISDIR(info.st_mode):
            reason = "unregistered-release" if path.name.startswith(prefix) and SHA.fullmatch(commit) else "unmanaged-directory"
            size = info.st_blocks * 512
            for directory, dirs, files in os.walk(path, followlinks=False):
                for name in dirs + files:
                    size += (Path(directory) / name).lstat().st_blocks * 512
        else:
            reason = "unmanaged-file"
            size = info.st_blocks * 512
        entries.append({"name": path.name, "reason": reason, "allocated_bytes": size})
    return entries


def verify_pin_release(evidence, active, rollback, pin):
    required = {"pin", "active", "rollback", "backup_verified_at", "rollback_tested_at", "evidence"}
    if (not isinstance(evidence, dict) or set(evidence) != required or evidence["pin"] != pin
            or evidence["active"] != active or evidence["rollback"] != rollback[1:] or len(rollback) != 3):
        raise ValueError("Pin evidence must match the current verified releases")
    try:
        backup = datetime.fromisoformat(evidence["backup_verified_at"])
        tested = datetime.fromisoformat(evidence["rollback_tested_at"])
        if backup.utcoffset() is None or tested.utcoffset() is None or backup > tested:
            raise ValueError("Rollback must be tested after verified backup")
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid backup or rollback evidence timestamps") from error
    if not isinstance(evidence["evidence"], str) or not evidence["evidence"].strip():
        raise ValueError("Missing operator evidence reference")


def run(root, prefix, active, *, managed=False, seed=(), pin=None, inspect=False,
        transition=None, unpin=None, evidence=None, settled_main=False):
    root, releases = releases_directory(root, prefix)
    active = sha(active)
    if (root / "current").resolve(strict=True) != releases / (prefix + active):
        raise ValueError("Verified release differs from current")
    if any((root / name).exists() or (root / name).is_symlink()
           for name in ("pending", ".pending-next", "current.next", ".current-next")):
        return {"mode": "blocked", "reason": "activation-pending"}

    state_file = root / ".release-retention.json"
    state = load_state(root)
    if seed and state != empty_state():
        raise ValueError("Existing history cannot be reseeded")
    recorded = [sha(value) for value in (seed or state["verified"])]
    state["verified"] = list(dict.fromkeys([active, *recorded]))
    pinned = set(map(sha, state["schema_pins"]))
    if transition is not None and (not pin or len(transition) != 2 or transition[0] == transition[1]):
        raise ValueError("Expected distinct schema trees and a release to pin")
    if pin:
        pin = sha(pin)
        pinned.add(pin)
        detail = {"reason": "schema-transition"}
        if transition:
            detail["migration_trees"] = [sha(tree) for tree in transition]
        state["pin_details"][pin] = detail
    if unpin:
        unpin = sha(unpin)
        if unpin not in pinned or pin == unpin:
            raise ValueError("Expected an existing migration pin")
        verify_pin_release(evidence, active, state["verified"][:3], unpin)
        pinned.remove(unpin)
        state["pin_details"].pop(unpin, None)
    state["schema_pins"] = sorted(pinned)
    pinned.update(map(sha, read_json(root / "retention-pins.json", [])))

    def path_for(commit):
        return releases / (prefix + sha(commit))

    if active in state["prepared"]:
        if state["managed"].get(active) != identity(path_for(active), releases):
            raise ValueError("Activated candidate no longer matches recorded identity")
        del state["prepared"][active]
    elif managed:
        state["managed"][active] = identity(path_for(active), releases)
    if settled_main:
        state["prepared"] = {commit: "superseded" if reason == "prepared" else reason
                             for commit, reason in state["prepared"].items()}
    rollback = state["verified"][:3]
    for commit in rollback:
        identity(path_for(commit), releases)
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
            if (commit in preserve or state["prepared"].get(commit) == "prepared"
                    or not os.path.lexists(path)):
                continue
            if identity(path, releases) == expected:
                plan[commit] = path

    enabled = root / ".release-retention-enable"
    apply = os.path.lexists(enabled) and not inspect and not unpin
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
            if identity(path, releases) != state["managed"][commit]:
                raise ValueError("Release changed during retention")
            shutil.rmtree(path)
            deleted.append(commit)
        for commit in deleted:
            del state["managed"][commit]
            state["prepared"].pop(commit, None)
        state["verified"] = rollback
        save(state_file, state)
    result = {"mode": "apply" if apply else "pin-released" if unpin and not inspect else "dry-run",
              "active": active, "rollback": rollback[1:], "pinned": sorted(preserve - set(rollback)),
              "candidates": list(plan), "deleted": deleted, "history_ready": len(rollback) == 3}
    if inspect:
        result.update(unmanaged=unmanaged_inventory(releases, prefix, state["managed"]),
                      prepared=state["prepared"],
                      pin_details={commit: state["pin_details"].get(commit, {"reason": "legacy-schema-pin"})
                                   for commit in state["schema_pins"]})
    return result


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
    parser.add_argument("--transition", nargs=2, metavar=("BEFORE", "AFTER"))
    parser.add_argument("--candidate")
    parser.add_argument("--staging", type=Path)
    parser.add_argument("--failure", choices=("probe-failed", "activation-failed", "superseded"))
    parser.add_argument("--unpin")
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--settled-main", action="store_true", help="Active release is the freshly checked main")
    args = parser.parse_args()
    if args.candidate:
        if args.inspect or args.managed or args.pin_previous or args.seed or args.transition or args.unpin or args.evidence or args.settled_main:
            parser.error("Candidate registration is a separate operation")
        if bool(args.staging) == bool(args.failure):
            parser.error("Choose either --staging or --failure")
        record_candidate(args.root, args.prefix, args.active, args.candidate,
                         staging=args.staging, failure=args.failure)
        return
    if args.staging or args.failure or bool(args.unpin) != bool(args.evidence):
        parser.error("Candidate and pin release require their corresponding inputs")
    result = run(args.root, args.prefix, args.active, managed=args.managed, seed=args.seed,
                 pin=args.pin_previous, inspect=args.inspect, transition=args.transition, unpin=args.unpin,
                 evidence=read_json(args.evidence, None) if args.evidence else None, settled_main=args.settled_main)
    if args.inspect or not args.quiet_empty or result.get("candidates") or result["mode"] == "blocked":
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

