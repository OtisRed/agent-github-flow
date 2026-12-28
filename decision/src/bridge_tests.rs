use super::*;
const EARLY: &str = "2026-01-01T00:00:00Z";
const LATE: &str = "2026-02-01T00:00:00Z";
fn frame() -> V {
    json!([
        1,
        "a".repeat(32),
        "OPEN",
        "review",
        EARLY,
        LATE,
        null,
        null,
        []
    ])
}
fn answer(v: &V) -> Result<V> {
    let data = serde_json::to_vec(v)?;
    let out = process(&[], data.as_slice())?;
    assert_eq!(out[0], 1);
    assert_eq!(out[1], hex::encode(Sha256::digest(&data)));
    Ok(out[2].clone())
}
#[test]
fn redacted_latest_trusted_only_and_blocks() -> Result<()> {
    let mut a = frame();
    assert_eq!(answer(&a)?, json!({"kind":"no-change"}));
    a[5] = json!(EARLY);
    a[4] = json!(LATE);
    a[8] = json!([
        [4, false, LATE, LATE, "smoke"],
        [2, true, LATE, LATE, "audit"],
        [3, true, LATE, LATE, null]
    ]);
    assert_eq!(
        answer(&a)?,
        json!({"kind":"target","status":"audit","comment_id":2})
    );
    a[8][1][4] = json!(false);
    assert_eq!(answer(&a)?, block("invalid-flow-comment"));
    a[8][1][4] = json!("done");
    assert_eq!(answer(&a)?, block("open-issue-cannot-be-done"));
    a[8][1][0] = json!(4);
    assert_eq!(answer(&a)?, block("invalid-comment"));
    Ok(())
}
#[test]
fn reopen_closed_and_checkpoint() -> Result<()> {
    let mut a = frame();
    a[5] = json!(EARLY);
    a[4] = json!(LATE);
    a[6] = json!([7, LATE]);
    assert_eq!(
        answer(&a)?,
        json!({"kind":"target","status":"needs-design","reopen_id":7,"recheck":true})
    );
    a[7] = json!(7);
    assert_eq!(answer(&a)?, json!({"kind":"no-change"}));
    a[6] = V::Null;
    assert_eq!(answer(&a)?, block("reopen-history-missing"));
    a[7] = V::Null;
    a[2] = json!("CLOSED");
    assert_eq!(answer(&a)?, json!({"kind":"target","status":"done"}));
    Ok(())
}
#[test]
fn malformed_or_oversized_ipc_has_no_decision() {
    for (n, v) in [
        (0, json!(true)),
        (1, json!("wrong")),
        (2, json!("PR")),
        (3, json!("other")),
        (4, json!(4)),
        (5, V::Null),
        (6, json!([7])),
        (7, json!(0)),
        (8, json!([[1]])),
        (8, json!([[1, true, LATE, LATE, "other"]])),
        (8, json!(vec![V::Null; 1025])),
    ] {
        let mut a = frame();
        a[n] = v;
        assert!(answer(&a).is_err());
    }
    assert!(answer(&json!([])).is_err());
    assert!(process(&["extra".into()], &b""[..]).is_err());
    assert!(process(&[], vec![b' '; LIMIT as usize + 1].as_slice()).is_err());
    assert!(process(&[], &b"{}{}"[..]).is_err());
}
