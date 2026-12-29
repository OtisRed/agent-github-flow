use super::*;
pub const STATUSES: [&str; 8] = [
    "decision-gate",
    "needs-design",
    "audit",
    "spike",
    "agent-ready",
    "review",
    "smoke",
    "done",
];
fn trim(c: char) -> bool {
    c == '\u{feff}' || c.is_whitespace() && c != '\u{85}'
}
pub fn flow(b: &str) -> Option<&str> {
    let mut lines = b.split_terminator('\n');
    let mut target = "";
    for (i, k) in [
        "[FLOW]",
        "Rola:",
        "Stan docelowy:",
        "Wykonano:",
        "Następny krok:",
    ]
    .iter()
    .enumerate()
    {
        let l = lines.next()?;
        let l = if i != 4 || b.ends_with('\n') {
            l.strip_suffix('\r').unwrap_or(l)
        } else {
            l
        };
        let v = l.strip_prefix(k)?.trim_matches(trim);
        if i == 0 && l != *k || i != 0 && (v.is_empty() || v.contains('\r')) {
            return None;
        }
        if i == 2 {
            target = v
        }
    }
    (lines.next().is_none() && STATUSES.contains(&target)).then_some(target)
}
pub fn digest(c: &V) -> String {
    format!(
        "{:x}",
        Sha256::digest(format!("{}\0{}", s(&c["updated_at"]), s(&c["body"])))
    )
}
pub fn trusted(p: &V, a: &V) -> bool {
    p["trusted_author_ids"]
        .as_array()
        .is_some_and(|v| v.contains(a))
}
pub fn decide(x: &V, k: &V, p: &V) -> V {
    decision(x, k, p).unwrap_or_else(|_| block("invalid-snapshot"))
}
fn decision(x: &V, k: &V, p: &V) -> Result<V> {
    let authors = list(&p["trusted_author_ids"])?;
    ensure!(
        x["complete"] == true
            && matches!(s(&x["state"]), "OPEN" | "CLOSED")
            && (x["status"].is_null() || STATUSES.contains(&s(&x["status"])))
            && k.is_object()
            && !authors.is_empty()
            && authors.iter().all(|a| id(a).is_ok()),
        "invalid"
    );
    let boundary = date(&p["enrolled_at"])?;
    let created = date(&x["created_at"])?;
    let Some(cs) = x["comments"].as_array() else {
        return Ok(block("incomplete-comments"));
    };
    let mut seen = HashSet::new();
    let mut ordered = vec![];
    for c in cs {
        if id(&c["id"]).is_err()
            || id(&c["author_id"]).is_err()
            || !seen.insert(id(&c["id"])?)
            || !c["body"].is_string()
            || date(&c["updated_at"])? < date(&c["created_at"])?
        {
            return Ok(block("invalid-comment"));
        }
        ordered.push((date(&c["created_at"])?, id(&c["id"])?, c));
    }
    ordered.sort_by_key(|a| (a.0, a.1));
    ensure!(
        k["comment_id"].is_null() == k["comment_digest"].is_null(),
        "bad checkpoint"
    );
    if !k["comment_id"].is_null() {
        id(&k["comment_id"])?;
        ensure!(
            s(&k["comment_digest"]).len() == 64
                && s(&k["comment_digest"])
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
            "digest"
        );
        let Some(c) = cs.iter().find(|c| c["id"] == k["comment_id"]) else {
            return Ok(block("checkpoint-missing"));
        };
        if k["comment_digest"] != digest(c) {
            return Ok(block("checkpoint-changed"));
        }
        if !trusted(p, &c["author_id"]) {
            return Ok(block("checkpoint-untrusted"));
        }
    }
    issue_target(x, k, p, boundary, created, ordered)
}
fn comment_target(ordered: Vec<(i64, i64, &V)>, p: &V, boundary: i64, created: i64) -> Result<V> {
    let mut latest = None;
    for (t, _, c) in ordered {
        if trusted(p, &c["author_id"])
            && s(&c["body"]).trim_start_matches(trim).starts_with("[FLOW]")
        {
            if t == boundary {
                return Ok(block("ambiguous-comment-boundary"));
            }
            if t > boundary {
                latest = Some(c)
            }
        }
    }
    if let Some(c) = latest {
        return Ok(match flow(s(&c["body"])) {
            None => block("invalid-flow-comment"),
            Some("done") => block("open-issue-cannot-be-done"),
            Some(v) => {
                json!({"kind":"target","status":v,"comment_id":c["id"],"comment_digest":digest(c)})
            }
        });
    }
    Ok(if created > boundary {
        json!({"kind":"target","status":"needs-design"})
    } else {
        json!({"kind":"no-change"})
    })
}
fn issue_target(
    x: &V,
    k: &V,
    p: &V,
    mut boundary: i64,
    created: i64,
    ordered: Vec<(i64, i64, &V)>,
) -> Result<V> {
    let r = &x["latest_reopen"];
    let old = &k["reopen_id"];
    if !r.is_null() && id(&r["id"]).is_err() {
        return Ok(block("invalid-reopen"));
    }
    let rt = if r.is_null() {
        i64::MIN
    } else {
        date(&r["created_at"])?
    };
    if !old.is_null() {
        if id(old).is_err() {
            return Ok(block("invalid-checkpoint"));
        }
        if rt <= boundary {
            return Ok(block("reopen-history-missing"));
        }
    }
    if x["state"] == "CLOSED" {
        return Ok(json!({"kind":"target","status":"done"}));
    }
    if created == boundary {
        return Ok(block("ambiguous-issue-boundary"));
    }
    if rt > boundary {
        if r["id"] != *old {
            return Ok(
                json!({"kind":"target","status":"needs-design","reopen_id":r["id"],"recheck":true}),
            );
        }
        boundary = rt
    }
    if x["status"] == "done" {
        return Ok(json!({"kind":"target","status":"needs-design","recheck":true}));
    }
    comment_target(ordered, p, boundary, created)
}
