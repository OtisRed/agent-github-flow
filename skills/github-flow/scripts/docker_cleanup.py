"""Local Docker Desktop only. No daemon startup, global volume prune or force removal."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

PIPE = "npipe:////./pipe/dockerDesktopLinuxEngine"
PROJECT = "com.docker.compose.project"
PROFILES = {
    "otisred/secosystem": ("secosystem-smoke", "deploy/smoke/Dockerfile",
                           "db prepare-volumes panel", "database credentials snapshots media", "smoke"),
    "otisred/dydaktyka": ("dydaktyka-local-smoke", "deploy/local-smoke/Dockerfile",
                          "db prepare web", "sessions database", "database frontend"),
}


def check(condition):
    if not condition:
        raise ValueError("Docker resource ownership or state changed")


def cli(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKER_", "BUILDX_"))}
    return subprocess.check_output(["docker", "--context", "desktop-linux", *args],
                                   env=env, text=True, timeout=120).strip()


def online():
    if os.name != "nt" or "dockerDesktopLinuxEngine" not in os.listdir(r"\\.\pipe"):
        return False
    check(cli("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}") == PIPE)
    try:
        return cli("info", "--format", "{{.OSType}}") == "linux"
    except subprocess.CalledProcessError:
        return False


def override(data, repo):
    """Emit a unique Compose overlay for a new disposable sandbox only."""
    repo = repo.lower()
    _, _, services, volumes, networks = PROFILES[repo]
    check(data.get("reservation", {}).get("state") not in ("ready", "released"))
    check(data["state"] == "active" and data.get("issue") and not data.get("docker"))
    token = secrets.token_hex(16)
    labels = {"agf.lifecycle": "temporary", "agf.task": data["key"], "agf.repo": repo,
              "agf.issue": str(data["issue"]), "agf.id": token}
    name = "agf-" + token
    data["docker"] = dict(project=name, labels=labels)
    result = {"name": name}
    for section, keys in zip(("services", "volumes", "networks"), (services, volumes, networks)):
        result[section] = {key: {"labels": labels} for key in keys.split()}
    return result


def inspect(kind, *ids):
    return json.loads(cli(kind, "inspect", *ids)) if ids else []


def inventory():
    # Project only metadata, never container environment variables.
    fields = ("Id", "Name", "Image", "Mounts", "State", "Config.Labels", "NetworkSettings.Networks")
    template = " ".join("{{json ." + field + "}}" for field in fields)
    ids = cli("ps", "-aq", "--no-trunc").split()
    rows = []
    for start in range(0, len(ids), 80):
        lines = cli("container", "inspect", "--format", template, *ids[start:start + 80]).splitlines()
        for line in lines:
            decoder = json.JSONDecoder()
            row = {}
            for field in fields:
                value, end = decoder.raw_decode(line)
                row[field.split(".")[-1]] = value
                line = line[end:].lstrip()
            rows.append(row)
    return rows, Counter(m["Name"] for c in rows for m in c["Mounts"] if m["Type"] == "volume")


def labels_for(row):
    return (row.get("Config") or row).get("Labels") or {}


def verify(row, registration):
    labels = labels_for(row)
    check(labels.get(PROJECT) == registration["project"])
    check(all(labels.get(k) == v for k, v in registration["labels"].items()))


def resources(registration):
    project = registration["project"]
    check(re.fullmatch("agf-[0-9a-f]{32}", project))
    check(registration["labels"].get("agf.lifecycle") == "temporary")
    check(project == "agf-" + registration["labels"]["agf.id"])
    rows, counts = inventory()
    group = [c for c in rows if labels_for(c).get(PROJECT) == project]
    ids = {c["Id"] for c in group}
    owned = Counter()
    for c in group:
        verify(c, registration)
        check(c["State"]["Status"] in ("created", "exited"))
        for mount in c["Mounts"]:
            check(mount["Type"] == "volume")
            owned[mount["Name"]] += 1
    result = {"container": sorted(ids)}
    foreign = {net for row in rows if row["Id"] not in ids
               for net in (row.get("Networks") or {})}
    for kind in ("network", "volume"):
        names = cli(kind, "ls", "-q", "--filter", "label=" + PROJECT + "=" + project).split()
        result[kind] = []
        for obj in inspect(kind, *names):
            verify(obj, registration)
            check(obj["Name"].startswith(project + "_"))
            if kind == "network":
                check(obj["Name"] not in foreign and set(obj.get("Containers") or {}) <= ids)
                result[kind].append(obj["Id"])
            else:
                check(obj["Driver"] == "local" and not obj.get("Options"))
                check(counts[obj["Name"]] == owned[obj["Name"]])
                result[kind].append(obj["Name"])
    check(set(owned) <= set(result["volume"]))
    return result


def teardown(registration, apply):
    check(online())
    plan = resources(registration)
    if apply:
        for kind, names in plan.items():
            for name in names:
                check(name in resources(registration)[kind])
                cli(kind, "rm", name)
        check(not any(resources(registration).values()))
    return plan


def old(stamp, now):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")) < now - timedelta(days=7)


def disposable(image, used, roots, now):
    tags = image.get("RepoTags") or []
    if len(tags) != 1 or image["Id"] in used or not old(image["Created"], now):
        return False
    name, _, sha = tags[0].partition(":")
    if name not in roots or not re.fullmatch("[0-9a-f]{40}", sha):
        return False
    root, dockerfile = roots[name]
    return subprocess.run(["git", "-C", str(root), "cat-file", "-e", sha + ":" + dockerfile],
                          timeout=10, stderr=subprocess.DEVNULL).returncode == 0


def maintain(projects, apply=False):
    if not online():
        return {"status": "offline"}
    roots = {}
    for repo, root in projects.items():
        if repo.lower() in PROFILES:
            name, path = PROFILES[repo.lower()][:2]
            roots[name] = (root, path)
    now = datetime.now(timezone.utc)
    rows, _ = inventory()
    used = {c["Image"] for c in rows}
    stale = [c["Name"] for c in rows if c["State"]["Status"] == "exited"
             and old(c["State"]["FinishedAt"], now)]
    ids = set(cli("image", "ls", "-q", "--no-trunc").split()) - used
    plan = []
    ordered = sorted(ids)
    images = (image for i in range(0, len(ordered), 80)
              for image in inspect("image", *ordered[i:i+80]))
    for image in images:
        key = image["Id"]
        if disposable(image, used, roots, now):
            plan.append(key)
            if apply and not cli("ps", "-aq", "--filter", "ancestor=" + key):
                if disposable(inspect("image", key)[0], used, roots, now):
                    cli("image", "rm", key)
    if apply:
        builder = cli("buildx", "inspect", "desktop-linux")
        check(re.findall(r"(?m)^Endpoint:\s+(\S+)", builder) == ["desktop-linux"])
        check(re.search(r"(?m)^Driver:\s+docker$", builder))
        cli("buildx", "prune", "--builder", "desktop-linux", "--filter", "until=168h",
            "--max-used-space", "2gb", "--force")
    return dict(status="applied" if apply else "plan", images=plan, inspect_only=stale)
