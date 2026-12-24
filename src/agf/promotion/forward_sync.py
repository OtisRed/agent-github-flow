"""Publish a tree-preserving forward sync through a protected GitHub PR."""
import base64
import os
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

from mvp_errors import GitHubRequestError
from agf.promotion.prefix_plan import SHA
from agf.promotion.flow import prepare_forward_sync

ENABLE_AUTO_MERGE = """mutation($id:ID!) {
  enablePullRequestAutoMerge(input:{pullRequestId:$id,mergeMethod:MERGE}) {
    pullRequest { id }
  }
}"""


def fetch_refs(path, repository, token):
    """Fetch only the two branch histories. Keep authorization out of argv and Git config."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    url = f"https://github.com/{repository}.git"
    options = ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(path)]
    subprocess.run([*options, "init", "--bare", "--quiet"], env=env, check=True,
                   capture_output=True, timeout=20)
    authorization = base64.b64encode(("x-access-token:" + token).encode("ascii")).decode("ascii")
    env.update(GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0=f"http.{url}.extraHeader",
               GIT_CONFIG_VALUE_0="Authorization: Basic " + authorization,
               GIT_CONFIG_KEY_1="http.followRedirects", GIT_CONFIG_VALUE_1="false")
    try:
        subprocess.run([*options, "fetch", "--quiet", "--no-tags", url,
                        "refs/heads/main:refs/remotes/origin/main", "refs/heads/smoke:refs/remotes/origin/smoke"],
                       env=env, check=True, capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        print("FLOW retry: forward-sync stage=candidate cause=git-fetch-timeout",
              file=sys.stderr, flush=True)
        raise GitHubRequestError("timeout") from None


def _blocked(stage, cause):
    print(f"FLOW attention: forward-sync-blocked stage={stage} cause={cause}",
          file=sys.stderr, flush=True)
    return "forward-sync-blocked"


def publish_forward_sync(transport, token, project, journal, pr, main, verify_app_id, *, fetch=fetch_refs):
    owner, name = project["owner"], project["repository"]
    repository = f"{owner}/{name}"
    repository_id, bot_id = project["repository_id"], project.get("admission_sync_bot_id")
    if (not SHA.fullmatch(main) or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9][A-Za-z0-9_.-]*", repository)
            or type(bot_id) is not int or bot_id <= 0 or type(verify_app_id) is not int or verify_app_id <= 0):
        return _blocked("configuration", "invalid-settings")

    root = f"/repos/{repository}"
    branch = f"sync-main/{main}"

    def get(path):
        return transport(root + path, token)[0]

    def post(path, body):
        return transport(root + path, token, body=body)[0]

    def ref(name):
        sha = get(f"/git/ref/heads/{name}")["object"]["sha"]
        if not SHA.fullmatch(sha):
            raise ValueError("Invalid ref")
        return sha

    def branch_problem(smoke):
        policy = get("/branches/smoke/protection")
        checks = policy.get("required_status_checks") or {}
        if (checks.get("strict") is not True or (policy.get("enforce_admins") or {}).get("enabled") is not True
                or {"context": "verify", "app_id": verify_app_id} not in checks.get("checks", [])
                or get("/rules/branches/smoke") != []):
            return "protection-unverified"
        if ref("main") != main:
            return "main-sha-changed"
        if ref("smoke") != smoke:
            return "smoke-sha-changed"
        return None

    def commit_problem(head, smoke, tree):
        commit = get(f"/git/commits/{head}")
        if commit["sha"] != head:
            return "commit-sha-mismatch"
        if [item["sha"] for item in commit["parents"]] != [smoke, main]:
            return "parents-mismatch"
        if commit["tree"]["sha"] != tree:
            return "tree-mismatch"
        return None

    stage = "repository"
    try:
        details = get("")
        if (details["id"] != repository_id or details.get("allow_merge_commit") is not True
                or details.get("allow_auto_merge") is not True):
            return _blocked(stage, "repository-settings-mismatch")
        stage = "preflight"
        smoke = ref("smoke")
        comparison = get(f"/compare/{main}...{smoke}?per_page=1")
        if (comparison.get("status") in ("ahead", "identical")
                and (comparison.get("merge_base_commit") or {}).get("sha") == main
                and ref("smoke") == smoke):
            return "merged"
        problem = branch_problem(smoke)
        if problem:
            return _blocked(stage, problem)

        stage = "candidate"
        with tempfile.TemporaryDirectory(prefix="agf-sync-") as path:
            fetch(path, repository, token)
            candidate = prepare_forward_sync(path, journal, repository_id, pr, smoke)
        if candidate["kind"] != "sync-ready" or candidate["main"] != main:
            return _blocked(stage, "candidate-unverified")
        tree = candidate["tree"]

        stage = "sync-branch"
        try:
            head = ref(branch)
        except GitHubRequestError as error:
            if error.category != "http-404":
                raise
            problem = branch_problem(smoke)
            if problem:
                return _blocked(stage, problem)
            head = post("/git/commits", {"message": f"Sync main {main} into smoke",
                                         "tree": tree, "parents": [smoke, main]})["sha"]
            if not SHA.fullmatch(head):
                return _blocked(stage, "invalid-commit-sha")
            problem = commit_problem(head, smoke, tree) or branch_problem(smoke)
            if problem:
                return _blocked(stage, problem)
            post("/git/refs", {"ref": f"refs/heads/{branch}", "sha": head})
        problem = commit_problem(head, smoke, tree)
        if problem:
            return _blocked(stage, problem)
        if ref(branch) != head:
            return _blocked(stage, "sync-sha-changed")
        problem = branch_problem(smoke)
        if problem:
            return _blocked(stage, problem)

        stage = "pull-request"
        query = urlencode({"state": "all", "head": f"{owner}:{branch}", "base": "smoke", "per_page": 100})
        rows = get(f"/pulls?{query}")
        if len(rows) >= 100:
            return _blocked(stage, "pr-list-incomplete")
        rows = [row for row in rows if row["state"] == "open" or row["head"]["sha"] == head]
        if len(rows) > 1:
            return _blocked(stage, "ambiguous-pr")
        if not rows:
            created = post("/pulls", {"base": "smoke", "head": branch, "draft": False,
                                      "title": "Synchronize main into smoke after selective promotion"})
            number = created["number"]
        else:
            number = rows[0]["number"]
        pull = get(f"/pulls/{number}")
        if (pull["number"] != number or pull["state"] != "open" or pull["draft"] is not False
                or pull["user"]["id"] != bot_id or pull["base"]["ref"] != "smoke"
                or pull["head"]["ref"] != branch or pull["base"]["sha"] != smoke or pull["head"]["sha"] != head
                or pull["base"]["repo"]["id"] != repository_id or pull["head"]["repo"]["id"] != repository_id):
            return _blocked(stage, "pr-mismatch")
        problem = branch_problem(smoke)
        if problem:
            return _blocked(stage, problem)
        if ref(branch) != head:
            return _blocked(stage, "sync-sha-changed")

        stage = "auto-merge"
        auto = pull["auto_merge"]
        if auto is not None:
            if auto["enabled_by"]["id"] == bot_id and auto["merge_method"] == "merge":
                return "waiting-checks"
            return _blocked(stage, "existing-auto-merge-mismatch")
        result, _ = transport("/graphql", token, body={"query": ENABLE_AUTO_MERGE,
                                                      "variables": {"id": pull["node_id"]}})
        if result.get("errors"):
            return _blocked(stage, "api-refused")
        if result["data"]["enablePullRequestAutoMerge"]["pullRequest"]["id"] != pull["node_id"]:
            return _blocked(stage, "response-pr-mismatch")
        return "waiting-checks"
    except GitHubRequestError as error:
        if (error.category in {"http-5xx", "http-429", "timeout", "network", "rate-deferred", "graphql-rate-limit"}
                or (error.category == "http-403" and error.retry_seconds is not None)):
            raise
        return _blocked(stage, error.category)
    except (KeyError, TypeError, ValueError):
        return _blocked(stage, "invalid-data")
    except (OSError, subprocess.SubprocessError):
        return _blocked(stage, "local-operation-failed")
