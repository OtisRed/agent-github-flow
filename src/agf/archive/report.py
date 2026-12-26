"""Daily cleanup diagnostics. This module cannot archive cards."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3

from agf.archive.policy import done_inventory
from mvp_credentials import AppToken, read_private_file
from agf.github.transport import request
from mvp_github import GitHub
from runtime_alerts import find_issue, report_alert
from agf.archive.cleanup_evidence import read_cleanup
from agf.issues.decision import _date
from agf.promotion.github import _completed_cycle, _pages


class ReadBudgetExceeded(ValueError):
    """The report must not publish after reaching its read budget."""


def _inspected_cards(rows, now, fetch, trusted):
    for number, closed_at in rows:
        if now - _date(closed_at) < timedelta(days=3):
            yield number, None
            continue
        issue = fetch(f"issues/{number}")
        if issue.get("state") == "open" and issue.get("number") == number:
            yield number, None
            continue
        if issue.get("closed_at") != closed_at:
            raise ValueError("Stale Project snapshot")

        def read(path):
            return issue if path == f"issues/{number}" else fetch(path)

        cycle, _, end = _completed_cycle(read, lambda _: "done", number, allow_not_planned=True)
        comments = _pages(read, f"issues/{number}/comments") if issue.get("comments") != 0 else ()
        proof = read_cleanup(comments, cycle, end, trusted, issue=number)
        pending = None
        if proof["kind"] != "confirmed":
            pending = (proof["reason"], cycle, now - _date(closed_at) >= timedelta(days=7))
        yield number, pending


def inspect_cards(rows, now, fetch, trusted):
    """Return all mature done cards with outstanding evidence, or raise on incomplete reads."""
    return {number: proof for number, proof in _inspected_cards(rows, now, fetch, trusted) if proof is not None}

KIND = "cleanup-backlog"
MARKER = "<!-- agf-cleanup-list:v1 -->"


def summary(pending):
    lines = [f"- #{number} · {reason} · cykl {cycle}"
             for number, (reason, cycle, overdue) in sorted(pending.items()) if overdue]
    return MARKER + "\n" + ("Zaległe potwierdzenia po 7 dniach\n\n" + "\n".join(lines)
                            if lines else "Brak zaległych potwierdzeń starszych niż 7 dni.")


def publish(db, project, pending, token, transport=request):
    """Reuse the runtime alert reservation. Only append when the list changes."""
    rid = project["repository_id"]
    repo = f"{project['owner']}/{project['repository']}"
    bot = project["admission_sync_bot_id"]
    root = "/repos/" + repo + "/"
    overdue = any(item[2] for item in pending.values())
    if not overdue:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alerts'").fetchone():
            return "idle"
        row = db.execute("SELECT number, attempt FROM alerts WHERE repository_id=? AND kind=?", (rid, KIND)).fetchone()
        if not row:
            return "idle"
        number, attempt = row
        if number is None:
            marker = f"<!-- agf-runtime-alert-attempt:v1:{attempt} -->"
            number = find_issue(lambda url: transport(url, token)[0], root + "issues",
                                (marker,), state="all")
            if number is None:
                raise ValueError("Unconfirmed previous alert")
            db.execute("UPDATE alerts SET number=? WHERE repository_id=? AND kind=?", (number, rid, KIND))
            db.commit()
    else:
        route = (rid, repo, {KIND: ("AGF · zaległe potwierdzenia sprzątania",
                                    "Lista w komentarzach. Sprawdź zasoby lokalne przed potwierdzeniem.", None)})
        result = report_alert(db, route, KIND, token, transport=transport)
        if result["status"] not in ("created", "existing"):
            raise ValueError("Alert creation uncertain")
        number = result["issue"]

    def get(path):
        return transport(root + path, token)[0]

    issue = get(f"issues/{number}")
    if (issue.get("number") != number or "pull_request" in issue
            or issue["user"]["id"] != bot or issue["user"]["type"] != "Bot"
            or f"<!-- agf-runtime-alert:v1:{KIND} -->" not in issue["body"].splitlines()):
        raise ValueError("Untrusted alert target")
    if issue["state"] == "closed" and not overdue:
        return "idle"
    if issue["state"] != "open":
        raise ValueError("Alert closed during scan")
    path = f"issues/{number}/comments"
    previous = [c["body"] for c in _pages(get, path)
                if c["user"] and c["user"]["id"] == bot and c["body"].startswith(MARKER)]
    body = summary(pending)
    if previous and previous[-1] == body:
        return "unchanged"
    posted = transport(root + path, token, body={"body": body})[0]
    if posted["user"]["id"] != bot or posted["body"] != body:
        raise ValueError("Comment unconfirmed")
    return "updated"


def scan(config, project, key, *, after=None):
    rid = project["repository_id"]
    calls = 0

    def counted(path, token, **kwargs):
        nonlocal calls
        if calls >= 200:
            raise ReadBudgetExceeded("Read budget exceeded")
        calls += 1
        return request(path, token, **kwargs)

    app = AppToken(config["app_id"], config["installation_id"], rid, key)
    client = GitHub(repository_id=rid, owner=project["owner"], repository=project["repository"],
                    project_owner=project["project_owner"], project_number=project["project_number"],
                    app_token=app, project_token=read_private_file(config["project_token_path"]).decode().strip(),
                    transport=counted)
    now = datetime.now(timezone.utc)
    pending = {}
    last = after
    cards = None
    root = f"/repos/{client.owner}/{client.repository}/"
    try:
        rows = sorted((candidate[0], closed) for candidate, closed in done_inventory(client))
        cards = len(rows)
        remaining = (row for row in rows if after is None or row[0] > after)
        for number, proof in _inspected_cards(remaining, now, lambda path: counted(root + path, app())[0],
                                              project["trusted_author_ids"]):
            if proof is not None:
                pending[number] = proof
            last = number
    except ReadBudgetExceeded:
        return dict(cards=cards, reads=calls, pending=pending, complete=False, next=last)
    return dict(cards=cards, reads=calls, pending=pending, complete=after is None, next=None)


def main():
    from agf.controller.service import _load, _lock
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--after", type=int, help="Continue a read-only scan after this issue number.")
    args = parser.parse_args()
    if args.after is not None and (args.publish or args.after <= 0):
        parser.error("--after requires a positive issue number and read-only mode")
    config = _load("/etc/agent-github-flow-mvp/config.json")
    project, = [p for p in config["projects"] if p["owner"] == "OtisRed"
                and p["repository"] == "agent-github-flow" and p["repository_id"] == 1441717950]
    if not (project.get("archive_require_evidence") and config.get("archive_enabled")):
        raise ValueError("Archive evidence disabled")
    key = read_private_file(config["app_key_path"])
    if not args.publish:
        print(json.dumps(scan(config, project, key, after=args.after)))
        return
    state = Path(config["state_path"]).parent
    fd = _lock(str(state / "cleanup-report.lock"))
    try:
        report = scan(config, project, key)
        print(json.dumps(report), flush=True)
        if not report["complete"]:
            raise ReadBudgetExceeded("Incomplete cleanup scan; alert state preserved")
        app = AppToken(config["app_id"], config["installation_id"], project["repository_id"],
                       key, purpose="runtime_alert")
        with closing(sqlite3.connect(state / "cleanup-report.sqlite")) as db:
            print(publish(db, project, report["pending"], app()))
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
