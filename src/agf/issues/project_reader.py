"""Read the negotiated Project inventory through the controller's existing transport."""
import json
import os
import socket
import stat
import subprocess
import time
from urllib.parse import urlencode

from agf.issues.rust_decision import _id, _unique, require
from mvp_github import API, _node


def _send(pipe, payload, limit):
    require(len(payload) <= limit)
    pipe.sendall(len(payload).to_bytes(4, "big") + payload)


def _receive(pipe, size, deadline):
    data = bytearray()
    while len(data) < size:
        pipe.settimeout(max(0.001, deadline - time.monotonic()))
        chunk = pipe.recv(size - len(data))
        require(chunk and time.monotonic() < deadline)
        data.extend(chunk)
    return data


def _read(pipe, deadline):
    length = int.from_bytes(_receive(pipe, 4, deadline), "big")
    require(0 < length <= 8192)
    result = json.loads(_receive(pipe, length, deadline), object_pairs_hook=_unique)
    require(isinstance(result, dict))
    return result


def _project_result(value, client, number, issue):
    require(isinstance(value, dict))
    if value == {"kind": "needs-archive-lookup"}:
        return None
    require(set(value) == {"kind", "id", "node_id", "project_url"} and value["kind"] == "active"
            and _id(value["id"]) and _node(value["node_id"])
            and isinstance(value["project_url"], str) and 0 < len(value["project_url"]) <= 2048)
    return dict(id=value["id"], node_id=value["node_id"], project_url=value["project_url"],
                content_type="Issue", archived_at=None,
                content=dict(node_id=issue, number=number, repository_url=f"{API}/repos/{client.owner}/{client.repository}"))


def read_inventory(binary, client, number, issue, fetch, deadline):
    """The child requests only a cursor. The broker owns the URL, token and time budget."""
    request = dict(owner=client.owner, repository=client.repository, project_owner=client.project_owner,
                   project_number=client.project_number, issue_number=number, issue_node=issue)
    path = f"/users/{client.project_owner}/projectsV2/{client.project_number}/items"
    with open(binary, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as image:
        fd = image.fileno()
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.geteuid())
                and not info.st_mode & 0o6022 and info.st_mode & 0o100)
        pipe, peer = socket.socketpair()
        with pipe:
            with peer:
                proc = subprocess.Popen([f"/proc/self/fd/{fd}", "project-card-broker-v1"], cwd="/", env={},
                                        pass_fds=(fd,), stdin=peer, stdout=peer, stderr=subprocess.DEVNULL)
            try:
                pipe.settimeout(max(0.001, deadline - time.monotonic()))
                _send(pipe, json.dumps(request).encode(), 8192)
                seen = set()
                for _ in range(129):  # Pool admits at most 128 requests in a step.
                    control = _read(pipe, deadline)
                    if set(control) == {"result"}:
                        require(seen and proc.wait(timeout=max(0.001, deadline - time.monotonic())) == 0)
                        return _project_result(control["result"], client, number, issue)
                    require(set(control) == {"after"})
                    after = control["after"]
                    require((after is None and not seen) or
                            (bool(seen) and isinstance(after, str) and 0 < len(after) <= 2048 and after not in seen))
                    seen.add(after)
                    params = {"per_page": 100}
                    if after is not None:
                        params["after"] = after
                    raw, link = fetch(path + "?" + urlencode(params), client.project_token)
                    # Raw API bodies stay in this dedicated trusted reader, never in the worker IPC.
                    require(client.project_token.encode() not in raw)
                    pipe.settimeout(max(0.001, deadline - time.monotonic()))
                    _send(pipe, (link or "").encode(), 131072)
                    _send(pipe, raw, 8000000)
                raise ValueError("Project read request budget")
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=2)

