"""Retire one AGF promotion candidate after verified main -> smoke sync."""
import json
import re
import subprocess
import sys

REPO = "OtisRed/agent-github-flow"
RID = 1441717950
SHA = re.compile("[0-9a-f]{40}")
BRANCH = re.compile(r"(codex/selective-|promote/agf-)[a-z0-9][a-z0-9._-]*")


def read(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{REPO}/{path}"], encoding="utf-8"))


def merged(pr, base, result):
    return (pr["merged"] is True and pr["merge_commit_sha"] == result
            and pr["base"]["ref"] == base and pr["base"]["repo"]["id"] == RID
            and pr["head"]["repo"]["id"] == RID)


def find_squash(sync, get):
    commit = get(f"git/commits/{sync}")
    match = re.match(r"Merge pull request #([1-9]\d*) from OtisRed/sync-main/([a-f0-9]{40})(?:\s|$)",
                     commit["message"])
    if not match or commit["sha"] != sync:
        return None
    number, squash = match.groups()
    pr = get(f"pulls/{number}")
    if not (merged(pr, "smoke", sync) and pr["head"]["ref"] == "sync-main/" + squash
            and pr["user"]["login"] == "agent-github-flow[bot]"):
        return None
    parents = [p["sha"] for p in commit["parents"]]
    if len(parents) != 2 or parents[1] != pr["head"]["sha"]:
        return None
    bridge = get(f"git/commits/{parents[1]}")
    if [p["sha"] for p in bridge["parents"]] != [parents[0], squash]:
        return None
    return squash


def candidate(squash, get):
    commit = get(f"git/commits/{squash}")
    if commit["sha"] != squash or len(commit["parents"]) != 1:
        return None
    line = commit["message"].splitlines()[0]
    manifest, end = json.JSONDecoder().raw_decode(line)
    match = re.fullmatch(r"\s*\(#([1-9]\d*)\)\s*", line[end:])
    if not (match and manifest["repository_id"] == RID and manifest["sources"]
            and manifest["tree"] == commit["tree"]["sha"]
            and manifest["main"] == commit["parents"][0]["sha"]):
        return None
    pr = get("pulls/" + match[1])
    branch, head = pr["head"]["ref"], pr["head"]["sha"]
    if not (merged(pr, "main", squash) and pr["user"]["login"] == "OtisRed"
            and BRANCH.fullmatch(branch) and SHA.fullmatch(head)):
        return None
    # Retain reused or shared branches even when the final tree is identical.
    if pr["commits"] != 1 or get(f"git/commits/{head}")["tree"]["sha"] != manifest["tree"]:
        return None
    return branch, head


def retire(sync, apply=False, get=read):
    if not SHA.fullmatch(sync):
        raise ValueError("Invalid sync SHA")
    squash = find_squash(sync, get)
    target = candidate(squash, get) if squash else None
    if not target:
        return "unverified"
    branch, head = target
    for sha, ref in ((sync, "smoke"), (squash, "main")):
        if get(f"compare/{sha}...{ref}?per_page=1")["merge_base_commit"]["sha"] != sha:
            return "diverged"
    ref = "refs/heads/" + branch
    current = subprocess.check_output(["git", "ls-remote", "--refs", "origin", ref],
                                      encoding="utf-8").strip()
    if not current:
        return "absent"
    if current != head + "\t" + ref:
        return "changed"
    info = get("branches/" + branch)
    if info["protected"] is not False or info["commit"]["sha"] != head:
        return "protected-or-changed"
    if get("pulls?state=open&head=OtisRed:" + branch) or get("pulls?state=open&base=" + branch):
        return "in-use"
    if not apply:
        return "eligible"
    subprocess.run(["git", "push", "--force-with-lease=" + ref + ":" + head,
                    "origin", ":" + ref], check=True)
    if subprocess.check_output(["git", "ls-remote", "--refs", "origin", ref]):
        raise RuntimeError("Branch still present")
    return "removed"


if __name__ == "__main__":
    result = retire(sys.argv[1], sys.argv[2:] == ["--apply"])
    print(result)
    if result not in ("eligible", "absent", "removed"):
        sys.exit(1)
