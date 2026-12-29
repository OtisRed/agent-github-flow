use super::*;
fn draft(n: i64) -> String {
    format!(
        "[FLOW]\nRola: automat\nStan docelowy: review\nWykonano: Przygotowano PR #{n} do review.\nNastępny krok: Wykonać review i zakończyć testy."
    )
}
fn merged(n: i64) -> String {
    format!(
        "[FLOW]\nRola: automat\nStan docelowy: smoke\nWykonano: Scalono PR #{n} do smoke.\nNastępny krok: Wykonać wspólny smoke."
    )
}
fn matches_ref(body: &str, n: i64) -> bool {
    let r = re(r"(?i)^\s*Refs\s+#([1-9][0-9]*)\s*$");
    let refs: Vec<_> = body
        .lines()
        .filter_map(|line| r.captures(line).map(|m| m[1].to_string()))
        .collect();
    refs == [n.to_string()]
}
fn review(body: &str, n: i64) -> bool {
    let lines: Vec<_> = body.lines().collect();
    if lines.len() != 5
        || lines[1]
            .trim_start_matches("Rola:")
            .trim()
            .eq_ignore_ascii_case("automat")
    {
        return false;
    }
    let refs: Vec<_> = re(r"(?i)\bPR\s+#([1-9][0-9]*)\b")
        .captures_iter(lines[3])
        .map(|m| m[1].to_string())
        .collect();
    refs == [n.to_string()]
}
pub fn eligible(p: &V, x: &V, d: &V) -> bool {
    p["pr_flow_enabled"] == true
        && x["state"] == "OPEN"
        && matches!(s(&x["status"]), "review" | "agent-ready")
        && (d["kind"] == "no-change" || (d["status"] == x["status"] && !d["comment_id"].is_null()))
}
pub fn select(p: &V, x: &V, d: &V, prs: &V, n: i64) -> Result<Option<String>> {
    let boundary = date(&p["pr_flow_enrolled_at"])?;
    let comments = list(&x["comments"])?;
    let last = comments
        .iter()
        .find(|c| c["id"] == d["comment_id"])
        .unwrap_or(&V::Null);
    let t = if last.is_null() {
        i64::MIN
    } else {
        date(&last["created_at"])?
    };
    let reopen = if x["latest_reopen"].is_null() {
        i64::MIN
    } else {
        date(&x["latest_reopen"]["created_at"])?
    };
    let mut outcomes = vec![];
    for pr in list(prs)? {
        let created = date(&pr["created_at"])?;
        if pr["same"] != true
            || pr["base"] != "smoke"
            || !pr["head"].is_string()
            || s(&pr["head"]).starts_with("sync-main/")
            || !matches_ref(s(&pr["body"]), n)
            || created <= reopen
            || t == boundary
            || (t > boundary && t <= reopen)
        {
            continue;
        }
        let key = id(&pr["id"])?;
        let ready = x["status"] == "agent-ready";
        if pr["state"] == "open"
            && pr["merged"] == false
            && ready
            && ((t > boundary && t <= created) || date(&pr["updated_at"])? > t.max(boundary))
        {
            outcomes.push(draft(key));
        }
        if pr["state"] == "closed" && pr["merged"] == true {
            let m = date(&pr["merged_at"])?;
            ensure!(m >= created, "merge");
            let bot = last["author_id"] == p["pr_flow_app_author_id"];
            let ok = if t < boundary {
                m > boundary
            } else if ready {
                m > t
            } else if bot {
                last["body"] == draft(key) && m >= t
            } else {
                created <= t && t <= m && review(s(&last["body"]), key)
            };
            if ok {
                outcomes.push(merged(key));
            }
        }
    }
    if outcomes.len() != 1 {
        return Ok(None);
    }
    if t < boundary {
        for c in comments {
            ensure!(
                !(policy::trusted(p, &c["author_id"])
                    && s(&c["body"]).trim_start().starts_with("[FLOW]")
                    && date(&c["created_at"])? <= boundary
                    && date(&c["updated_at"])? > boundary),
                "legacy edit"
            );
        }
    }
    Ok(outcomes.pop())
}
#[cfg(test)]
#[path = "pr_tests.rs"]
mod tests;
