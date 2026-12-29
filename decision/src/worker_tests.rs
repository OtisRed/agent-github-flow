use super::*;
fn run(inputs: Vec<V>) -> Result<Vec<String>> {
    let mut data = vec![];
    for (i, v) in inputs.into_iter().enumerate() {
        let p = serde_json::to_vec(&json!(["a".repeat(32), i, v]))?;
        data.extend_from_slice(&(p.len() as u32).to_be_bytes());
        data.extend(p);
    }
    let mut c = Channel {
        input: data.as_slice(),
        output: Vec::new(),
        seq: 0,
        nonce: String::new(),
    };
    c.turn()?;
    ensure!(c.input.is_empty(), "unused");
    let mut buf = c.output.as_slice();
    let mut ops = vec![];
    while !buf.is_empty() {
        let size = u32::from_be_bytes(buf[..4].try_into()?) as usize;
        let v: V = serde_json::from_slice(&buf[4..4 + size])?;
        assert_eq!(v[1], ops.len());
        ops.push(s(&v[2]).to_owned());
        buf = &buf[4 + size..];
    }
    Ok(ops)
}
fn snap() -> V {
    json!([
        1,
        "b".repeat(32),
        "OPEN",
        "review",
        "2026-02-01T00:00:00Z",
        "2026-01-01T00:00:00Z",
        null,
        null,
        []
    ])
}
fn start() -> V {
    json!([false, false, false, false, false])
}
#[test]
fn status_protocol() -> Result<()> {
    let yes = json!(true);
    let mut a = vec![start(), snap()];
    a.extend(vec![yes.clone(); 6]);
    assert_eq!(
        run(a.clone())?,
        [
            "read", "policy", "verify", "reserve", "write", "confirm", "commit", "complete"
        ]
    );
    for i in 2..8 {
        let mut b = a[..=i].to_vec();
        b[i] = json!(false);
        let ops = run(b)?;
        assert_eq!(
            ops.last().unwrap(),
            if i < 5 { "rescan" } else { "uncertain" }
        );
        assert_eq!(
            ops.iter().filter(|x| *x == "write").count(),
            usize::from(i >= 5)
        );
    }
    let mut x = snap();
    x[3] = json!("needs-design");
    assert_eq!(
        run(vec![
            json!([true, false, false, false, false]),
            x,
            yes.clone(),
            yes
        ])?,
        ["read", "policy", "checkpoint", "complete"]
    );
    Ok(())
}
#[test]
fn archive_protocol() -> Result<()> {
    let mut a = vec![start(), json!("archived-open")];
    a.extend(vec![json!(true); 4]);
    assert_eq!(
        run(a.clone())?,
        [
            "read",
            "verify-archive",
            "reserve-archive",
            "unarchive",
            "confirm-archive",
            "archive-complete"
        ]
    );
    for i in 2..6 {
        let mut b = a[..=i].to_vec();
        b[i] = json!(false);
        assert_eq!(
            run(b)?.last().unwrap(),
            if i < 4 { "rescan" } else { "uncertain" }
        );
    }
    for (k, op) in [
        ("archived-closed", "close-archive"),
        ("archive-conflict", "hold"),
        ("missing", "await-card"),
    ] {
        assert_eq!(run(vec![start(), json!(k)])?, ["read", op]);
    }
    Ok(())
}
#[test]
fn recovery_handoff_and_settled() -> Result<()> {
    let r = json!([false, false, true, true, true]);
    assert_eq!(run(vec![r.clone(), json!("absent")])?, ["read", "hold"]);
    assert_eq!(
        run(vec![r.clone(), json!("observed"), json!("missing")])?,
        ["read", "resolve", "missing-existing"]
    );
    assert_eq!(
        run(vec![
            r,
            json!("observed"),
            snap(),
            json!(true),
            json!(false)
        ])?,
        ["read", "resolve", "policy", "handoff", "handoff-end"]
    );
    let mut x = snap();
    x[2] = json!("CLOSED");
    x[3] = json!("done");
    assert_eq!(
        run(vec![
            json!([true, true, false, false, true]),
            x,
            json!(true)
        ])?,
        ["background", "policy", "settled"]
    );
    let mut b = snap();
    b[4] = b[5].clone();
    assert_eq!(run(vec![start(), b])?, ["read", "block"]);
    Ok(())
}
#[test]
fn invalid_protocol() {
    assert!(run(vec![json!([])]).is_err());
    assert!(run(vec![json!([1, 2, 3, 4, 5])]).is_err());
    assert!(run(vec![start(), snap(), json!(42)]).is_err());
    assert!(serve(&[0xff; 4][..], Vec::new()).is_err());
    assert!(run(vec![start()]).is_err());
}

#[test]
fn checkpoint_evidence_is_not_interchangeable() {
    let p = json!({"trusted_author_ids":[1],"enrolled_at":"2026-01-01T00:00:00Z"});
    let t = "2026-03-01T00:00:00Z";
    let mut x = json!({"complete":true,"state":"OPEN","created_at":t,"status":"review"});
    let check = |x: &V, k: &V| policy::decide(x, k, &p);
    assert_eq!(check(&x, &json!({})), block("incomplete-comments"));
    x["comments"] = json!([{"id":3,"author_id":1,"created_at":t,"updated_at":t,"body":"note"}]);
    let k = json!({"comment_id":3,"comment_digest":policy::digest(&x["comments"][0])});
    assert_eq!(
        check(&x, &k),
        json!({"kind":"target","status":"needs-design"})
    );
    x["comments"][0]["author_id"] = json!(2);
    assert_eq!(check(&x, &k), block("checkpoint-untrusted"));
    x["comments"][0]["body"] = json!("edited");
    assert_eq!(check(&x, &k), block("checkpoint-changed"));
    x["comments"] = json!([]);
    assert_eq!(check(&x, &k), block("checkpoint-missing"));
    assert_eq!(
        check(&x, &json!({"reopen_id":-1})),
        block("invalid-checkpoint")
    );
    x["latest_reopen"] = json!({"id":false});
    assert_eq!(check(&x, &json!({})), block("invalid-reopen"));
    x["complete"] = json!(false);
    assert_eq!(check(&x, &k), block("invalid-snapshot"));
}
#[test]
fn reconciliation_is_read_only_and_generation_bound() -> Result<()> {
    let key = "a".repeat(64);
    let initial = "b".repeat(64);
    let proof = json!([key, initial]);
    let mut op = json!({"id":key,"kind":"status","attempt":1,"generation":7,"live":7,
        "manual":false,"effect":key,"phase":"sent","before":initial,"replans":0});
    for (kind, cmd) in [
        ("status", "observe-status"),
        ("handoff", "observe-handoff"),
        ("archive", "observe-archive"),
    ] {
        op["kind"] = json!(kind);
        assert_eq!(
            run(vec![op.clone(), proof.clone(), proof.clone()])?,
            [cmd, "observe-again", "observed"]
        );
    }
    assert_eq!(
        run(vec![op.clone(), V::Null])?,
        ["observe-archive", "backoff"]
    );
    op["attempt"] = json!(2);
    assert_eq!(
        run(vec![op.clone(), proof.clone(), V::Null])?
            .last()
            .unwrap(),
        "backoff"
    );
    op["attempt"] = json!(3);
    assert_eq!(run(vec![op.clone(), V::Null])?.last().unwrap(), "review");
    let absent = json!([null, initial]);
    assert_eq!(
        run(vec![op.clone(), absent.clone(), absent.clone()])?
            .last()
            .unwrap(),
        "review"
    );
    op["live"] = json!(8);
    assert_eq!(
        run(vec![op.clone(), proof.clone(), proof])?.last().unwrap(),
        "observed-newer"
    );
    op["phase"] = json!("prepared");
    assert_eq!(
        run(vec![op.clone(), absent.clone(), absent.clone()])?
            .last()
            .unwrap(),
        "superseded"
    );
    op["live"] = json!(7);
    assert_eq!(
        run(vec![op.clone(), absent.clone(), absent.clone()])?
            .last()
            .unwrap(),
        "replan"
    );
    op["replans"] = json!(1);
    assert_eq!(
        run(vec![op.clone(), absent.clone(), absent])?
            .last()
            .unwrap(),
        "review"
    );
    op["live"] = json!(6);
    assert!(run(vec![op]).is_err());
    Ok(())
}
