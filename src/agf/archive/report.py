"""Daily cleanup diagnostics. This module cannot archive cards."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3

from agf.archive.policy import done_inventory, done_items
from agf.issues.protected import archive_token
from mvp_credentials import AppToken, read_private_file
from agf.github.transport import request
from mvp_github import GitHub
from runtime_alerts import find_issue, report_alert
from agf.archive.cleanup_evidence import read_cleanup
from agf.issues.decision import _date
from agf.promotion.github import _completed_cycle, _pages
from agf.github.projects import _node


class ReadBudgetExceeded(ValueError):
    """The report must not publish after reaching its read budget."""


def _inspected_cards(rows, now, fetch, trusted):
    for number, proof, _ in _inspected_cycles(rows, now, fetch, trusted):
        yield number, proof


def _inspected_cycles(rows, now, fetch, trusted):
    """Yield (number, pending, cycle); cycle is None when no closure cycle was verified."""
    for number, closed_at in rows:
        if now - _date(closed_at) < timedelta(days=3):
            yield number, None, None
            continue
        issue = fetch(f"issues/{number}")
        if issue.get("state") == "open" and issue.get("number") == number:
            yield number, None, None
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
        yield number, pending, cycle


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


READ_BUDGET = 200
# Bound the age of evidence cached across daily runs. The read budget can
# defer reinspection; expired results cannot be used for publication.
PROGRESS_TTL = timedelta(days=6)


def _client(config, project, key):
    rid = project["repository_id"]
    counter = {"calls": 0}

    def counted(path, token, **kwargs):
        if counter["calls"] >= READ_BUDGET:
            raise ReadBudgetExceeded("Read budget exceeded")
        counter["calls"] += 1
        return request(path, token, **kwargs)

    app = AppToken(config["app_id"], config["installation_id"], rid, key)
    client = GitHub(repository_id=rid, owner=project["owner"], repository=project["repository"],
                    project_owner=project["project_owner"], project_number=project["project_number"],
                    app_token=app, project_token=archive_token(config, read_private_file),
                    transport=counted)
    return client, app, counted, counter


def revision(candidate, closed, item):
    """Card identity plus revision metadata observable in the existing REST inventory.

    item.updated_at moves on Project field changes (status), content.updated_at
    moves on issue edits, comments, close and reopen, and closed_at pins the
    close. Any missing or malformed value returns None: such a card is never
    reused and blocks publication (fail closed).
    """
    content = item.get("content") if isinstance(item, dict) else None
    if not isinstance(content, dict):
        return None
    number, item_id, node = candidate
    meta = (closed, item.get("updated_at"), content.get("updated_at"))
    try:
        for value in meta:
            _date(value)
    except ValueError:
        return None
    if not _node(content.get("node_id")):
        return None
    return json.dumps([number, item_id, node, content["node_id"], *meta])


def _revisions(client):
    return {candidate[0]: (closed, revision(candidate, closed, item))
            for candidate, closed, item in done_items(client)}


def _progress(db):
    db.execute("""CREATE TABLE IF NOT EXISTS cleanup_progress (
        repository_id INTEGER NOT NULL, number INTEGER NOT NULL, revision TEXT NOT NULL,
        cycle INTEGER NOT NULL, reason TEXT, checked_at TEXT NOT NULL,
        PRIMARY KEY (repository_id, number))""")


def scan_progress(db, config, project, key, *, now=None):
    """Budgeted publish scan that keeps verified per-card results across runs.

    Returns complete=True only when every mature card has a fresh or still valid
    record and a second inventory read matches the first one.
    """
    rid = project["repository_id"]
    client, app, counted, counter = _client(config, project, key)
    now = now or datetime.now(timezone.utc)
    root = f"/repos/{client.owner}/{client.repository}/"
    _progress(db)
    result = dict(cards=None, reads=0, pending={}, complete=False, reason=None, inspected=0, reused=0)
    try:
        listed = _revisions(client)
        result["cards"] = len(listed)
        saved = {n: (rev, cycle, reason, checked) for n, rev, cycle, reason, checked in db.execute(
            "SELECT number, revision, cycle, reason, checked_at FROM cleanup_progress WHERE repository_id=?",
            (rid,))}
        for number, (rev, *_rest) in saved.items():
            if number not in listed or listed[number][1] != rev:
                db.execute("DELETE FROM cleanup_progress WHERE repository_id=? AND number=?", (rid, number))
        db.commit()
        blind = False
        for number, (closed, rev) in sorted(listed.items()):
            if now - _date(closed) < timedelta(days=3):
                continue
            row = saved.get(number)
            fresh = False
            if row and rev is not None and row[0] == rev and type(row[1]) is int and row[1] > 0:
                try:
                    fresh = timedelta(0) <= now - _date(row[3]) < PROGRESS_TTL
                except ValueError:
                    fresh = False
            if fresh:
                cycle, reason = row[1], row[2]
                result["reused"] += 1
            else:
                def fetch(path):
                    issue = counted(root + path, app())[0]
                    if path == f"issues/{number}" and rev is not None:
                        if (not isinstance(issue, dict) or issue.get("state") != "closed"
                                or [issue.get("node_id"), issue.get("closed_at"), issue.get("updated_at")]
                                != expected_issue):
                            raise ValueError("Stale Project snapshot")
                    return issue

                expected_issue = None
                if rev is not None:
                    _, _, _, node, closed_at, _, updated_at = json.loads(rev)
                    expected_issue = [node, closed_at, updated_at]
                (_, proof, cycle), = _inspected_cycles(
                    [(number, closed)], now, fetch, project["trusted_author_ids"])
                result["inspected"] += 1
                if cycle is None:
                    result["reason"] = "inventory-moved"
                    return result
                reason = proof[0] if proof else None
                if rev is None:
                    blind = True
                else:
                    db.execute("INSERT OR REPLACE INTO cleanup_progress VALUES (?, ?, ?, ?, ?, ?)",
                               (rid, number, rev, cycle, reason,
                                now.isoformat().replace("+00:00", "Z")))
                    db.commit()
            if reason is not None:
                result["pending"][number] = (reason, cycle, now - _date(closed) >= timedelta(days=7))
        if blind:
            result["reason"] = "revision-unavailable"
            return result
        result["reason"] = "verify-deferred"
        if _revisions(client) != listed:
            result["reason"] = "inventory-moved"
            return result
        result.update(complete=True, reason=None)
        return result
    except ReadBudgetExceeded:
        if result["reason"] is None:
            result["reason"] = "read-budget"
        return result
    finally:
        result["reads"] = counter["calls"]


def scan(config, project, key, *, after=None):
    """Read-only diagnostic scan; unchanged CLI behaviour without --publish."""
    client, app, counted, counter = _client(config, project, key)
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
        return dict(cards=cards, reads=counter["calls"], pending=pending, complete=False, next=last)
    return dict(cards=cards, reads=counter["calls"], pending=pending, complete=after is None, next=None)


def main():
    from agf.controller.service import _load_archive as _load, _lock
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--after", type=int, help="Continue a read-only scan after this issue number.")
    args = parser.parse_args()
    if args.after is not None and (args.publish or args.after <= 0):
        parser.error("--after requires a positive issue number and read-only mode")
    config = _load("/etc/agent-github-flow-mvp/config.json", standalone_report=True)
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
        with closing(sqlite3.connect(state / "cleanup-report.sqlite")) as db:
            report = scan_progress(db, config, project, key)
            print(json.dumps(report), flush=True)
            if not report["complete"]:
                raise ReadBudgetExceeded(f"Incomplete cleanup scan ({report['reason']}); alert state preserved")
            app = AppToken(config["app_id"], config["installation_id"], project["repository_id"],
                           key, purpose="runtime_alert")
            print(publish(db, project, report["pending"], app()))
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
