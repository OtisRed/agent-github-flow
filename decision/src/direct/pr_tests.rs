use super::*;
#[test]
fn merged_handoff_boundary_and_actor() -> Result<()> {
    let time = "2026-11-02T01:00:00Z";
    let old = "2026-10-01T00:00:00Z";
    let p = json!({"trusted_author_ids":[10,99],"pr_flow_app_author_id":99,"pr_flow_enrolled_at":"2026-11-01T00:00:00Z"});
    let mut x = json!({"status":"review","comments":[{"author_id":99,"id":4,"body":draft(14),"created_at":time,"updated_at":time}]});
    let d = json!({"comment_id":4});
    let pr = json!({"id":14,"same":true,"base":"smoke","head":"branch","state":"closed","merged":true,"created_at":time,"merged_at":"2026-11-03T00:00:00Z","body":"Refs #7"});
    let one = json!([pr]);
    assert_eq!(select(&p, &x, &d, &one, 7)?, Some(merged(14)));
    assert_eq!(select(&p, &x, &d, &json!([pr, pr]), 7)?, None);
    assert_eq!(select(&p, &x, &d, &one, 8)?, None);
    assert!(!review(&draft(14), 14));
    x["comments"][0]["author_id"] = json!(10);
    x["comments"][0]["body"] = json!(draft(14).replace("automat", "human"));
    assert_eq!(select(&p, &x, &d, &one, 7)?, Some(merged(14)));
    x["status"] = json!("agent-ready");
    assert_eq!(select(&p, &x, &d, &one, 7)?, Some(merged(14)));
    x["latest_reopen"] = json!({"created_at":time});
    assert_eq!(select(&p, &x, &d, &one, 7)?, None);
    x["latest_reopen"] = V::Null;
    x["comments"][0]["created_at"] = json!(old);
    assert!(select(&p, &x, &V::Null, &one, 7).is_err());
    x["comments"][0]["updated_at"] = json!(old);
    assert_eq!(select(&p, &x, &V::Null, &one, 7)?, Some(merged(14)));
    Ok(())
}
