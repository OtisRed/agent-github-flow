//! Single stdin frame, no paths, settings, clients, database or command dispatch.
use super::*;
const LIMIT: u64 = 131072;
fn comment(row: &V) -> Result<V> {
    let [number, trusted, created, updated, signal] = list(row)?.as_slice() else {
        bail!("shape")
    };
    let author = if trusted.as_bool().context("trust")? {
        1
    } else {
        2
    };
    let body = match signal {
        V::Null => String::new(),
        V::Bool(false) => "[FLOW]".into(),
        V::String(status) if policy::STATUSES.contains(&status.as_str()) => {
            format!("[FLOW]\nRola: x\nStan docelowy: {status}\nWykonano: x\nNastępny krok: x")
        }
        _ => bail!("signal"),
    };
    date(created)?;
    date(updated)?;
    Ok(
        json!({"id":id(number)?,"author_id":author,"created_at":created,"updated_at":updated,"body":body}),
    )
}
fn reopen(row: &V) -> Result<V> {
    if row.is_null() {
        return Ok(V::Null);
    }
    let [number, created] = list(row)?.as_slice() else {
        bail!("reopen")
    };
    date(created)?;
    Ok(json!({"id":id(number)?,"created_at":created}))
}
pub(super) fn projected(frame: &V) -> Result<V> {
    let [
        version,
        nonce,
        state,
        status,
        created,
        boundary,
        latest,
        prior,
        rows,
    ] = list(frame)?.as_slice()
    else {
        bail!("shape")
    };
    ensure!(
        version == 1 && re("^[a-f0-9]{32}$").is_match(s(nonce)),
        "version"
    );
    ensure!(
        matches!(s(state), "OPEN" | "CLOSED")
            && (status.is_null() || policy::STATUSES.contains(&s(status))),
        "state"
    );
    date(created)?;
    date(boundary)?;
    if !prior.is_null() {
        id(prior)?;
    }
    let comments = list(rows)?;
    ensure!(comments.len() <= 1024, "count");
    let items = comments.iter().map(comment).collect::<Result<Vec<_>>>()?;
    let x = json!({"complete":true,"state":state,"status":status,"created_at":created,"comments":items,"latest_reopen":reopen(latest)?});
    // Python has checked continuity over the original bytes. Never return a
    // digest of sanitized text as a real issue checkpoint.
    let mut decision = policy::decide(
        &x,
        &json!({"reopen_id":prior}),
        &json!({"trusted_author_ids":[1],"enrolled_at":boundary}),
    );
    decision
        .as_object_mut()
        .context("decision")?
        .remove("comment_digest");
    Ok(decision)
}
fn decide(raw: &[u8]) -> Result<V> {
    let decision = projected(&serde_json::from_slice(raw)?)?;
    Ok(json!([1, hex::encode(Sha256::digest(raw)), decision]))
}
fn process(args: &[String], input: impl Read) -> Result<V> {
    ensure!(args.is_empty(), "arguments");
    let mut raw = Vec::new();
    input.take(LIMIT + 1).read_to_end(&mut raw)?;
    ensure!(raw.len() <= LIMIT as usize, "size");
    decide(&raw)
}
pub(super) fn run(args: &[String]) -> Result<V> {
    process(args, std::io::stdin().lock()).map_err(|_| anyhow::anyhow!("decision refused"))
}
#[cfg(test)]
#[path = "bridge_tests.rs"]
mod tests;
