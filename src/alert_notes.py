"""Typed, issue-bound annotations for the local operational alert socket."""
import re
from datetime import datetime, timezone

from mvp_errors import GitHubRequestError

REASONS = {
    "shopping-publication": {"missing", "stale", "failed", "backlog", "needs_attention",
                             "shopping_publication_rate_limit_state", "shopping_publication_write_not_armed"},
    "focus-write": {"focus_writer_attention", "failed"},
    "followup-write": {"operator_action_required", "failed"},
}


def validate(data):
    kind, reason = data.get("kind"), data.get("reason")
    allowed = {"kind", "version", "reason", "issue", "incident", "failures", "lastSuccess",
               "release", "reportAgeSeconds"}
    if (set(data) - allowed or type(data.get("version")) is not int or data["version"] != 2
            or not isinstance(kind, str) or kind not in REASONS or not isinstance(reason, str)):
        raise ValueError("Invalid diagnostic")
    if (reason != "ok" and reason not in REASONS[kind]
            and not (kind == "shopping-publication" and re.fullmatch(r"shopping_todoist_http_[45][0-9]{2}", reason))):
        raise ValueError("Invalid reason")
    for field in ("issue", "failures", "lastSuccess", "reportAgeSeconds"):
        if field in ("lastSuccess", "reportAgeSeconds") and field not in data:
            continue
        low = 0 if field in ("failures", "reportAgeSeconds") else 1
        high = 253402300799999 if field == "lastSuccess" else 2**53 - 1
        if type(data.get(field)) is not int or not low <= data[field] <= high:
            raise ValueError("Invalid count")
    if (data["failures"] == 0) != (reason == "ok"):
        raise ValueError("Inconsistent recovery")
    for field, size in (("incident", 32), ("release", 40)):
        if field == "release" and field not in data:
            continue
        if not isinstance(data.get(field), str) or not re.fullmatch("[0-9a-f]{%d}" % size, data[field]):
            raise ValueError("Invalid identifier")


def comment(data, marker):
    lines = [marker, "Powrót do normy." if data["reason"] == "ok" else
             f"Alarm `{data['reason']}`. Liczba kolejnych nieudanych kontroli wynosi {data['failures']}."]
    if "reportAgeSeconds" in data:
        lines.append(f"Wiek raportu wynosi {data['reportAgeSeconds']} s.")
    if "lastSuccess" in data:
        when = datetime.fromtimestamp(data["lastSuccess"] / 1000, timezone.utc)
        lines.append(f"Ostatni sukces {when:%Y-%m-%d %H:%M:%S} UTC.")
    if "release" in data:
        lines.append(f"Wydanie `{data['release']}`.")
    return "\n".join(lines)


def annotate(db, route, data, token, transport):
    validate(data)
    repo_id, repository, alerts = route
    kind, number = data["kind"], data["issue"]
    saved = db.execute("SELECT number FROM alerts WHERE repository_id=? AND kind=?", (repo_id, kind)).fetchone()
    if saved != (number,):
        return {"status": "denied"}
    phase = "ok" if data["reason"] == "ok" else "failure"
    marker = f"<!-- agf-note:{repo_id}:{kind}:{number}:{data['incident']}:{phase} -->"
    db.execute("CREATE TABLE IF NOT EXISTS alert_notes(marker TEXT PRIMARY KEY, confirmed INTEGER NOT NULL)")
    note = db.execute("SELECT confirmed FROM alert_notes WHERE marker=?", (marker,)).fetchone()
    if note == (1,):
        return {"status": "duplicate", "issue": number}

    base = f"/repos/{repository}"
    if transport(base, token)[0].get("id") != repo_id:
        raise ValueError("Unexpected repository")
    endpoint = f"{base}/issues/{number}"
    issue = transport(endpoint, token)[0]
    markers = {f"<!-- agf-runtime-alert:v1:{kind} -->", alerts[kind][2]}
    if (issue.get("number") != number or "pull_request" in issue or
            not markers.intersection((issue.get("body") or "").splitlines())):
        return {"status": "denied"}
    if issue.get("state") != "open":
        if issue.get("state") != "closed":
            raise ValueError("Invalid issue state")
        return {"status": "closed", "issue": number}
    endpoint += "/comments"
    if note:
        # Never blindly retry an ambiguous GitHub write.
        for page in range(1, 11):
            rows = transport(f"{endpoint}?per_page=100&page={page}", token)[0]
            if any(marker in (row.get("body") or "").splitlines() for row in rows):
                break
            if len(rows) < 100:
                return {"status": "pending"}
        else:
            return {"status": "pending"}
    else:
        db.execute("INSERT INTO alert_notes VALUES (?,0)", (marker,))
        db.commit()
        try:
            transport(endpoint, token, body={"body": comment(data, marker)})
        except GitHubRequestError as exc:
            if exc.category in {"http-401", "http-403", "http-404", "http-429"}:
                db.execute("DELETE FROM alert_notes WHERE marker=?", (marker,))
                db.commit()
            raise
    db.execute("UPDATE alert_notes SET confirmed=1 WHERE marker=?", (marker,))
    db.commit()
    return {"status": "recorded", "issue": number}
