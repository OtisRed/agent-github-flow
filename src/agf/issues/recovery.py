"""Proof projection for the private worker. No arbitrary selectors from IPC."""
import hashlib
import json

from agf.issues.decision import _date
from agf.issues.rust_decision import require, _id
from agf.issues.worker import _intent_intact
from mvp_errors import GitHubRequestError


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def card(x):
    require(x.get("complete") is True and x.get("project_id") and x.get("item_id"))
    return digest([x["project_id"], x["item_id"], x["created_at"]])


def binding(x, kind, target, app=None, candidates=None):
    identity = card(x)
    result = dict(card=identity, effect=digest([identity, kind, target]), before=digest([x, candidates]))
    result["intent"] = digest([x["state"], x.get("latest_reopen"), x["comments"], app])
    if kind == "handoff":
        result.update(since=x["updated_at"], author=app, floor=max((c["id"] for c in x["comments"]), default=0),
                      text=digest(target), candidates=digest(candidates))
    if kind == "status":
        result["target"] = target
    if kind == "archive":
        result["archived"] = target
    return result


def observe(turn, op, authors, pr):
    x = turn.github.read(*turn.key)
    if x.get("missing_card") or card(x) != op["card"]:
        return None
    candidates = None
    active = x.get("archived_card") is False
    kind = op["kind"]
    if kind == "status":
        ok = (active and x["status"] == turn.row["uncertain_target"]
              and _intent_intact(turn.row, x, authors)
              and digest([op["card"], kind, x["status"]]) == op["effect"])
    elif kind == "archive":
        ok = x.get("archived_card") is op["archived"]
    else:
        require(pr and op["author"] == pr["app_author_id"] and op["author"] in authors)
        candidates = turn.github.read_pr_candidates(turn.key[1])
        ids = [c["id"] for c in x["comments"]]
        require(all(_id(i) for i in ids) and len(ids) == len(set(ids)))
        matches = [c for c in x["comments"] if c["id"] > op["floor"]
                   and c["author_id"] == op["author"] and c["updated_at"] == c["created_at"]
                   and _date(c["created_at"]) >= _date(op["since"])
                   and digest(c["body"]) == op["text"]]
        ok = len(matches) == 1 and digest(candidates) == op["candidates"]
    return [op["effect"] if ok else None, digest([x, candidates])]


def delay(exc):
    seconds = exc.retry_seconds if isinstance(exc, GitHubRequestError) else None
    return seconds if type(seconds) is int and 0 < seconds < 2**53 else 120


def reconcile(turn, authors, pr, manual):
    store, engine = turn.store, turn.worker
    op = store.claim(turn.row, manual)
    turn.reserved = True
    facts = []
    try:
        engine.start()
        engine.operation = op["id"]
        frame = {k: op[k] for k in ("id","kind","phase","generation","live","attempt",
                                   "manual","effect","before","replans")}
        turn.ask(frame, "observe-" + op["kind"])
        first = observe(turn, op, authors, pr)
        facts.append(first)
        if first:
            turn.ask(first, "observe-again")
            facts.append(observe(turn, op, authors, pr))
        same = first and first == facts[-1]
        newer = op["live"] > op["generation"]
        if same and first[0] == op["effect"]:
            expected = "observed-newer" if newer else "observed"
        elif same and op["phase"] == "prepared" and newer:
            expected = "superseded"
        elif same and op["phase"] == "prepared" and first[1] == op["before"] and not op["replans"]:
            expected = "replan"
        else:
            expected = "review" if op["review"] else "backoff"
        action = turn.ask(facts[-1], expected)
        wait = engine.wait if action == "backoff" else 0
    except Exception as exc:
        engine.close()
        action, wait = "read-failed", delay(exc)
    done = store.record(op, action, delay=wait, proof=facts)
    return {"kind": "rescan" if done else "write-uncertain"}

def nightly_write(store, github, row, candidate, first):
    """Only after Python verified eligibility twice. A reopen goes to the issue FIFO."""
    from agf.archive.policy import ARCHIVE_MUTATION, _snapshot
    key = row["repository_id"], row["issue_number"]
    x = github.read(*key)
    if (x.get("item_id") != first["item"] or x.get("project_id") != first["project"]
            or x.get("archived_card") is not False or x["state"] != "CLOSED" or x["status"] != "done"
            or _snapshot(github, candidate) != first):
        return "skipped"
    op = store.reserve_native(row, "archive", binding=binding(x, "archive", True), nightly=True)
    if not op:
        return "skipped"
    store.arm(op)
    try:
        data = github._graphql(ARCHIVE_MUTATION, {"project": first["project"], "item": first["item"]})
        require(data["archiveProjectV2Item"]["item"]["id"] == first["item"])
        seen = github.read(*key)
        require(card(seen) == op["card"] and seen["archived_card"] is True)
    except Exception as exc:
        store.record(op, "uncertain", delay=delay(exc))
        raise
    store.record(op, "receipt")
    return "archived"
