use super::*;
use rusqlite::{
    Connection, OpenFlags, OptionalExtension, Transaction, TransactionBehavior, params,
};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::Duration;
pub static READS: AtomicU32 = AtomicU32::new(0);
pub struct Db {
    pub c: Connection,
    pub repo: i64,
    owners: String,
}
#[derive(Clone)]
pub struct Row {
    pub n: i64,
    pub g: i64,
    pub k: V,
    pub op: V,
}
const READY:&str="SELECT repository_id,issue_number,coalesce(live,0),generation
    FROM work_queue JOIN issues USING(repository_id,issue_number) LEFT JOIN queue_info USING(position)
    WHERE generation>max(completed_generation,blocked_generation)
    AND (uncertain_since IS NULL OR uncertain_since<=?1-120)
    AND (retry_after IS NULL OR retry_after<=?1 OR (repository_id IN (SELECT value FROM json_each(?2)) AND EXISTS(
       SELECT 1 FROM native_ops WHERE repo=repository_id AND num=issue_number AND due<=?1 AND review=0)))
    AND (repository_id NOT IN (SELECT value FROM json_each(?2)) OR coalesce((SELECT until_time FROM direct_budget WHERE repo=repository_id),0)<=?1)
    ORDER BY (coalesce(live,0)=?3) DESC,(repository_id<=CASE WHEN live THEN ?4 ELSE ?5 END),repository_id,position LIMIT 1";
fn require_one(n: usize) -> Result<()> {
    ensure!(n == 1, "operation changed");
    Ok(())
}
fn audit(t: &Transaction, op: &V, event: &str) -> Result<()> {
    t.execute(
        "INSERT INTO native_log VALUES(?,?,?,?,?,?,?)",
        params![
            id(&op["repo"])?,
            id(&op["num"])?,
            s(&op["id"]),
            id(&op["revision"])?,
            event,
            now(),
            op.to_string()
        ],
    )?;
    Ok(())
}
fn move_tail(t: &Transaction, repo: i64, n: i64) -> Result<()> {
    let prior: i64 = t
        .prepare_cached("SELECT position FROM work_queue WHERE repository_id=? AND issue_number=?")?
        .query_row([repo, n], |r| r.get(0))?;
    t.prepare_cached("DELETE FROM work_queue WHERE position=?")?
        .execute([prior])?;
    let pending=t.execute("INSERT INTO work_queue(repository_id,issue_number) SELECT repository_id,issue_number FROM issues WHERE repository_id=? AND issue_number=? AND generation>max(completed_generation,blocked_generation)",[repo,n])?;
    if pending == 0 {
        t.prepare_cached("DELETE FROM queue_info WHERE position=?")?
            .execute([prior])?;
    } else {
        t.execute(
            "UPDATE queue_info SET position=? WHERE position=?",
            [t.last_insert_rowid(), prior],
        )?;
    }
    Ok(())
}
fn complete(t: &Transaction, repo: i64, row: &Row, d: &V, wake: bool) -> Result<()> {
    let key = [repo, row.n];
    require_one(t.execute("UPDATE issues SET completed_generation=generation,generation=generation+?,
                comment_id=coalesce(?,comment_id),comment_digest=coalesce(?,comment_digest),reopen_id=coalesce(?,reopen_id),error_code=NULL,retry_after=NULL
                WHERE repository_id=? AND issue_number=? AND uncertain_since IS NULL",params![wake||d["recheck"]==true,d["comment_id"].as_i64(),d["comment_digest"].as_str(),d["reopen_id"].as_i64(),repo,row.n])?)?;
    t.execute(
        "DELETE FROM scan_proofs WHERE repository_id=? AND issue_number=?",
        key,
    )?;
    if let Some(proof) = d["scan_version"].as_str() {
        t.execute(
            "INSERT INTO scan_proofs VALUES(?,?,?,?,?)",
            params![repo, row.n, row.g, proof, now()],
        )?;
    }
    if uses_workspace_ready(repo) {
        t.execute(
            "DELETE FROM workspace_ready WHERE repository_id=? AND issue_number=?",
            key,
        )?;
        if d["status"] == "agent-ready"
            && let Some(cid) = d["comment_id"].as_i64()
        {
            t.execute(
                "INSERT INTO workspace_ready VALUES(?,?,?,?)",
                [repo, row.n, row.g, cid],
            )?;
        }
    }
    Ok(())
}
pub(super) fn uses_workspace_ready(repo: i64) -> bool {
    matches!(
        repo,
        1177770130
            | 1389497586
            | 1441717950
            | 1444254170
            | 1445437304
            | 1450293166
            | 1462623765
            | 1465201818
            | 1519280514
    )
}
pub(super) fn owner_ids(p: &V, repo: i64) -> Result<String> {
    let Some(list) = p.get("direct_owners") else {
        return Ok(json!([repo]).to_string());
    };
    let ids = list.as_array().ok_or_else(|| anyhow::anyhow!("owners"))?;
    let cap = if cfg!(feature = "postgres-storage")
        && matches!(s(&p["state_backend"]), "postgres" | "postgres-release") {
        7
    } else {
        6
    };
    ensure!(
        (2..=cap).contains(&ids.len()) && ids.contains(&json!(repo)),
        "owners"
    );
    for (i, item) in ids.iter().enumerate() {
        ensure!(id(item)? > 0 && !ids[..i].contains(item), "invalid owner");
    }
    Ok(list.to_string())
}

pub(super) fn validate_quarantine(
    repo: i64,
    n: i64,
    row: &Row,
    request: &V,
    rev: i64,
) -> Result<()> {
    let op = &row.op;
    ensure!(
        request["repo"] == repo
            && request["live"] == row.g
            && op["repo"] == repo
            && op["num"] == n
            && op["version"] == 14
            && op["phase"] == "sent"
            && op["review"] == true
            && op["attempt"] == 3
            && matches!(s(&op["kind"]), "status" | "handoff")
            && op["quarantine"].is_null()
            && id(&op["generation"])? <= row.g
            && id(&op["due"])? <= now()
            && op["revision"] == rev
            && op["id"] == request["id"]
            && s(&op["id"]).len() == 64
            && s(&op["effect"]).len() == 64
            && s(&op["card"]).len() == 64,
        "quarantine"
    );
    Ok(())
}
pub(super) fn rejected_generation(
    row: &Row, op: &V, event: &str, finish: bool,
) -> Result<Option<i64>> {
    if event != "rejected-stale" {
        return Ok(None);
    }
    let generation = id(&op["rejected_generation"])?;
    ensure!(
        finish && op["phase"] == "sent" && op["revision"] == 2 && op["attempt"] == 0
            && matches!(s(&op["kind"]), "status" | "archive" | "park")
            && op["generation"] == row.g && generation > row.g,
        "unsafe refusal"
    );
    Ok(Some(generation))
}

impl Db {
    pub fn open(p: &V) -> Result<Self> {
        let repo = id(&p["repository_id"])?;
        let owners = owner_ids(p, repo)?;
        let mut c = Connection::open_with_flags(
            s(&p["state_path"]),
            OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        use rusqlite::trace::{TraceEvent, TraceEventCodes};
        c.trace_v2(
            TraceEventCodes::SQLITE_TRACE_STMT,
            Some(|event| {
                if let TraceEvent::Stmt(_, sql) = event
                    && sql.trim_start().starts_with("SELECT")
                {
                    READS.fetch_add(1, Ordering::Relaxed);
                }
            }),
        );
        c.busy_timeout(Duration::from_millis(350))?;
        c.execute_batch("PRAGMA synchronous=FULL; PRAGMA cache_size=-128; PRAGMA trusted_schema=OFF; PRAGMA temp_store=MEMORY")?;
        let t = c.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let version: i64 = t.query_row("PRAGMA user_version", [], |r| r.get(0))?;
        ensure!(
            matches!(version, 2 | 12 | 13 | 14 | 16)
                && t.query_row("PRAGMA application_id", [], |r| r.get::<_, i64>(0))? == 0x4147464d,
            "db"
        );
        if version == 16 {
            ensure!(
                !t.query_row(
                    "SELECT EXISTS(SELECT 1 FROM native_log WHERE event='quarantine' AND repo NOT IN (SELECT value FROM json_each(?)))",
                    [&owners],
                    |r| r.get::<_, bool>(0)
                )?,
                "quarantine owner"
            );
        } else {
            t.execute_batch(include_str!("schema.sql"))?;
        }
        let boundary = t.query_row(
            "SELECT enrolled_at FROM project_boundaries WHERE repository_id=?",
            [repo],
            |r| r.get::<_, String>(0),
        )?;
        ensure!(boundary == p["enrolled_at"], "boundary");
        ensure!(!t.query_row("SELECT EXISTS(SELECT 1 FROM issues WHERE repository_id=? AND
       (uncertain_since IS NOT NULL OR retry_after>=253402300799 OR error_code GLOB 'v1[1234]-*')
       AND NOT EXISTS(SELECT 1 FROM native_ops WHERE repo=repository_id AND num=issue_number AND error_code GLOB 'v14-*')) OR
       EXISTS(SELECT 1 FROM native_ops WHERE repo NOT IN (SELECT value FROM json_each(?)) OR json_extract(payload,'$.version') IS NOT 14)",params![repo,owners],|r|r.get::<_,bool>(0))?,"legacy");
        t.commit()?;
        Ok(Self { c, repo, owners })
    }
    pub fn ready(&self, rotation: &V) -> Result<V> {
        Ok(self.c.prepare_cached(READY)?.query_row(params![now(),self.owners,rotation[0].as_i64(),rotation[1].as_i64(),rotation[2].as_i64()],|r|{
        Ok(json!({"repository_id":r.get::<_,i64>(0)?,"issue_number":r.get::<_,i64>(1)?,"foreground":r.get::<_,i64>(2)?,"generation":r.get::<_,i64>(3)?}))
    }).optional()?.unwrap_or(V::Null))
    }
    pub fn row(&self, n: i64) -> Result<Row> {
        let(g,k,data)=self.c.prepare_cached("SELECT generation,comment_id,comment_digest,reopen_id,completed_generation,payload
    FROM issues LEFT JOIN native_ops ON repo=repository_id AND num=issue_number
    WHERE repository_id=? AND issue_number=? AND generation>max(completed_generation,blocked_generation)")?
    .query_row([self.repo,n],|r|Ok((r.get(0)?,json!({"comment_id":r.get::<_,Option<i64>>(1)?,"comment_digest":r.get::<_,Option<String>>(2)?,"reopen_id":r.get::<_,Option<i64>>(3)?,"prior":r.get::<_,i64>(4)?}),r.get::<_,Option<String>>(5)?)))?;
        Ok(Row {
            n,
            g,
            k,
            op: serde_json::from_str(data.as_deref().unwrap_or("null"))?,
        })
    }
    pub fn stage(&mut self, n: i64, nightly: bool) -> Result<()> {
        ensure!(
            self.enqueue(n, nightly, false)?,
            "database busy before enqueue"
        );
        Ok(())
    }

    // False means BEGIN IMMEDIATE failed before any enqueue statement ran.
    // Once a transaction starts, every error remains a refused operation.
    pub fn enqueue(&mut self, n: i64, nightly: bool, live: bool) -> Result<bool> {
        let repo = self.repo;
        let t = match self
            .c
            .transaction_with_behavior(TransactionBehavior::Immediate)
        {
            Ok(transaction) => transaction,
            Err(error)
                if matches!(
                    error.sqlite_error_code(),
                    Some(rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked)
                ) =>
            {
                return Ok(false);
            }
            Err(error) => return Err(error.into()),
        };
        let key = [repo, n];
        if nightly {
            ensure!(!t.query_row("SELECT EXISTS(SELECT 1 FROM issues WHERE repository_id=? AND issue_number=? AND
            (generation!=completed_generation OR error_code IS NOT NULL OR uncertain_since IS NOT NULL OR retry_after IS NOT NULL))",key,|r|r.get::<_,bool>(0))?,"busy");
        }
        t.prepare_cached("INSERT INTO issues(repository_id,issue_number,generation) VALUES(?,?,1)
            ON CONFLICT(repository_id,issue_number) DO UPDATE SET generation=generation+1,
            retry_after=CASE WHEN generation>max(completed_generation,blocked_generation) THEN retry_after ELSE NULL END")?.execute(key)?;
        t.prepare_cached(
            "INSERT OR IGNORE INTO work_queue(repository_id,issue_number) VALUES(?,?)",
        )?
        .execute(key)?;
        t.prepare_cached(
            "INSERT INTO queue_info(position,live,queued_at)
           SELECT position,?,? FROM work_queue WHERE repository_id=? AND issue_number=?
           ON CONFLICT(position) DO UPDATE SET live=max(live,excluded.live)",
        )?
        .execute(params![live, now(), repo, n])?;
        t.commit()?;
        Ok(true)
    }
    pub fn cooldown(&self, until: i64) -> Result<()> {
        if until > now() {
            self.c.execute("INSERT INTO direct_budget VALUES(?,?) ON CONFLICT(repo) DO UPDATE SET until_time=max(until_time,excluded.until_time)",[self.repo,until])?;
        }
        Ok(())
    }
    pub fn pause(&self) -> Result<i64> {
        Ok(self
            .c
            .prepare_cached(
                "SELECT coalesce((SELECT until_time FROM direct_budget WHERE repo=?),0)",
            )?
            .query_row([self.repo], |r| r.get(0))?)
    }
    pub fn resume_cooldown(&self, pending: i64) -> Result<i64> {
        let persisted = self.pause()?;
        // A previous turn could have received a rate limit and then failed
        // to persist it. Keep the deadline until SQLite accepts the write.
        if pending > persisted {
            self.cooldown(pending)?;
        }
        Ok(pending.max(persisted))
    }
    fn transaction(&mut self, row: &Row) -> Result<Transaction<'_>> {
        self.transaction_for(row, None)
    }
    fn transaction_for(&mut self, row: &Row, rejected: Option<i64>) -> Result<Transaction<'_>> {
        let t = self
            .c
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let exact = rejected.is_none().then_some(row.g);
        ensure!(t.query_row("SELECT EXISTS(SELECT 1 FROM issues WHERE repository_id=? AND issue_number=?
            AND (generation=? OR generation>=?) AND generation>max(completed_generation,blocked_generation))",
            params![self.repo,row.n,exact,rejected], |r|r.get::<_,bool>(0))?,"generation");
        Ok(t)
    }
    pub fn reserve(&mut self, row: &Row, mut op: V) -> Result<V> {
        let repo = self.repo;
        let t = self.transaction(row)?;
        // An identical effect is distinct only after an independently confirmed
        // opposite archive transition. A wakeup alone is not a new archive cycle.
        if op["kind"] != "handoff" {
            let previous = if op["kind"] == "park" {
                "archive"
            } else {
                "park"
            };
            let cycle=t.query_row("SELECT id FROM native_log WHERE repo=? AND num=? AND event IN ('observed','receipt')
                AND json_extract(payload,'$.kind')=? ORDER BY rowid DESC LIMIT 1",params![repo,row.n,previous],|r|r.get::<_,String>(0)).optional()?;
            op["intent"] = json!(hash(&json!([op["intent"], cycle])));
        }
        let same=t.query_row("SELECT EXISTS(SELECT 1 FROM native_log WHERE repo=? AND num=? AND event IN ('observed','receipt')
      AND json_extract(payload,'$.effect')=? AND json_extract(payload,'$.intent')=?
      AND (event='observed' OR json_extract(payload,'$.kind') IN ('handoff','archive','park') OR json_extract(payload,'$.generation')=?))",
      params![repo,row.n,s(&op["effect"]),s(&op["intent"]),row.g],|r|r.get::<_,bool>(0))?;
        ensure!(!same, "regressed");
        // A late receipt must never turn a stale read into a second identical send.
        ensure!(!t.query_row("SELECT EXISTS(SELECT 1 FROM native_log WHERE repo=? AND num=? AND event='quarantine' AND json_extract(payload,'$.effect')=?)",
            params![repo,row.n,s(&op["effect"])],|r|r.get::<_,bool>(0))?,"quarantined effect");
        let count=t.query_row("SELECT count(*) FROM native_log WHERE repo=? AND num=? AND event='replan' AND json_extract(payload,'$.generation')=?",[repo,row.n,row.g],|r|r.get::<_,i64>(0))?;
        op["replans"] = json!(count);
        op["id"] = json!(t.query_row("SELECT lower(hex(randomblob(32)))", [], |r| {
            r.get::<_, String>(0)
        })?);
        let status = op["kind"] == "status";
        require_one(t.execute("UPDATE issues SET error_code=?,retry_after=253402300799,uncertain_since=?,uncertain_generation=?,uncertain_target=?,uncertain_comment_id=?,uncertain_comment_digest=? WHERE repository_id=? AND issue_number=? AND uncertain_since IS NULL AND coalesce(retry_after,0)<=?",
        params![format!("v14-{}",s(&op["kind"])),status.then(now),status.then_some(row.g),op["target"].as_str(),op["comment"].as_i64(),op["digest"].as_str(),repo,row.n,now()])?)?;
        t.execute(
            "INSERT INTO native_ops VALUES(?,?,?,1,?,0,?)",
            params![repo, row.n, s(&op["id"]), id(&op["due"])?, op.to_string()],
        )?;
        audit(&t, &op, "prepared")?;
        t.commit()?;
        Ok(op)
    }
    pub fn quarantine(&mut self, request: &V) -> Result<()> {
        let repo = self.repo;
        let n = id(&request["num"])?;
        let row = self.row(n)?;
        let mut op = row.op.clone();
        let rev = id(&request["revision"])?;
        let ticket = id(&request["ticket"])?;
        validate_quarantine(repo, n, &row, request, rev)?;
        let t = self.transaction(&row)?;
        let uid = std::fs::metadata("/proc/self")?.uid();
        op["quarantine"] = json!({"uid":uid,"ticket":ticket,"live":row.g,"checks":0,"at":now()});
        op["revision"] = json!(rev.checked_add(1).context("revision")?);
        require_one(t.execute("UPDATE native_ops SET revision=revision+1,payload=? WHERE repo=? AND num=? AND id=? AND revision=? AND review=1 AND due<=?
            AND EXISTS(SELECT 1 FROM issues WHERE repository_id=? AND issue_number=? AND retry_after>=253402300799 AND error_code=?)
            AND EXISTS(SELECT 1 FROM native_log l WHERE l.id=native_ops.id AND l.revision=native_ops.revision AND l.payload=native_ops.payload)",
            params![op.to_string(),repo,n,s(&op["id"]),rev,now(),repo,n,format!("v14-{}",s(&op["kind"]))])?)?;
        audit(&t, &op, "quarantine")?;
        // A pre-v16 reader cannot enforce the durable post-observation barrier.
        t.execute_batch("PRAGMA user_version=16")?;
        t.commit()?;
        Ok(())
    }
    pub fn save(&mut self, row: &Row, op: &mut V, event: &str, finish: bool) -> Result<()> {
        let repo = self.repo;
        let rejected = rejected_generation(row, op, event, finish)?;
        let t = self.transaction_for(row, rejected)?;
        let rev = id(&op["revision"])?;
        require_one(t.execute(
            "DELETE FROM native_ops WHERE repo=? AND num=? AND id=? AND revision=?",
            params![repo, row.n, s(&op["id"]), rev],
        )?)?;
        op["revision"] = json!(rev + 1);
        audit(&t, op, event)?;
        if finish {
            let positive = matches!(event, "observed" | "receipt");
            ensure!(positive || rejected.is_some() || op["phase"] == "prepared", "unsafe");
            require_one(t.execute("UPDATE issues SET retry_after=NULL,error_code=NULL,
          comment_id=coalesce(CASE WHEN ? THEN uncertain_comment_id END,comment_id),comment_digest=coalesce(CASE WHEN ? THEN uncertain_comment_digest END,comment_digest),
          uncertain_since=NULL,uncertain_generation=NULL,uncertain_target=NULL,uncertain_comment_id=NULL,uncertain_comment_digest=NULL
          WHERE repository_id=? AND issue_number=? AND error_code=?",params![positive,positive,repo,row.n,format!("v14-{}",s(&op["kind"]))])?)?;
            if event == "observed" && op["settle"].is_object() {
                ensure!(
                    op["kind"] == "status" && op["generation"] == row.g,
                    "settle"
                );
                complete(&t, repo, row, &op["settle"], false)?;
            }
            if event != "receipt" {
                move_tail(&t, repo, row.n)?;
            }
        } else {
            t.execute(
                "INSERT INTO native_ops VALUES(?,?,?,?,?,?,?)",
                params![
                    repo,
                    row.n,
                    s(&op["id"]),
                    rev + 1,
                    id(&op["due"])?,
                    op["review"].as_bool(),
                    op.to_string()
                ],
            )?;
        }
        t.commit()?;
        Ok(())
    }
    pub fn defer(&self, row: &Row, until: i64) -> Result<()> {
        self.c.execute("UPDATE issues SET retry_after=? WHERE repository_id=? AND issue_number=? AND generation=? AND coalesce(retry_after,0)<253402300799",[until,self.repo,row.n,row.g])?;
        Ok(())
    }
    pub fn finish(&mut self, row: &Row, d: &V, kind: &str, wake: bool) -> Result<()> {
        let repo = self.repo;
        let t = self.transaction(row)?;
        let key = [repo, row.n];
        if wake {
            t.execute(
                "INSERT OR IGNORE INTO work_queue(repository_id,issue_number) VALUES(?,?)",
                key,
            )?;
            t.execute("UPDATE queue_info SET live=1 WHERE position=(SELECT position FROM work_queue WHERE repository_id=? AND issue_number=?)",key)?;
        }
        match kind {
            "completed" => complete(&t, repo, row, d, wake)?,
            "blocked" => {
                t.execute("UPDATE issues SET blocked_generation=generation,error_code=? WHERE repository_id=? AND issue_number=?",params![s(&d["reason"]),repo,row.n])?;
            }
            "rescan" if wake => {
                t.execute("UPDATE issues SET generation=generation+1 WHERE repository_id=? AND issue_number=?",key)?;
            }
            "rescan" => (),
            _ => bail!("outcome"),
        }
        if kind != "rescan" || !wake {
            move_tail(&t, repo, row.n)?;
        }
        t.commit()?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn seventh_owner_is_only_available_to_the_postgres_integration() {
        let mut profile = json!({"direct_owners":[1,2,3,4,5,6,7]});
        assert!(owner_ids(&profile, 1).is_err());
        profile["state_backend"] = json!("postgres");
        assert_eq!(
            owner_ids(&profile, 1).is_ok(),
            cfg!(feature = "postgres-storage")
        );
        profile["direct_owners"] = json!([1, 2, 3, 4, 5, 6, 7, 8]);
        assert!(owner_ids(&profile, 1).is_err());
    }

    #[test]
    fn a_busy_cooldown_is_persisted_before_the_next_turn() -> Result<()> {
        let path = "file:agf-pending-cooldown-test?mode=memory&cache=shared";
        let holder = Connection::open(path)?;
        holder.execute_batch(
            "CREATE TABLE direct_budget(repo INTEGER PRIMARY KEY, until_time INTEGER NOT NULL)",
        )?;
        let db = Db {
            c: Connection::open(path)?,
            repo: 1,
            owners: "[1]".into(),
        };
        let deadline = now() + 120;
        holder.execute_batch("BEGIN IMMEDIATE")?;
        assert!(db.resume_cooldown(deadline).is_err());
        holder.execute_batch("ROLLBACK")?;
        assert_eq!(db.pause()?, 0);
        assert_eq!(db.resume_cooldown(deadline)?, deadline);
        assert_eq!(db.pause()?, deadline);
        assert_eq!(db.resume_cooldown(0)?, deadline);
        Ok(())
    }

    #[test]
    fn only_a_busy_begin_reports_not_started() -> Result<()> {
        let path = "file:agf-wake-contention-test?mode=memory&cache=shared";
        let holder = Connection::open(path)?;
        holder.execute_batch(
            "CREATE TABLE issues(repository_id, issue_number, generation,
                completed_generation DEFAULT 0, blocked_generation DEFAULT 0, retry_after,
                UNIQUE(repository_id, issue_number));
             CREATE TABLE work_queue(position INTEGER PRIMARY KEY, repository_id, issue_number,
                UNIQUE(repository_id, issue_number));
             CREATE TABLE queue_info(position INTEGER PRIMARY KEY, live, queued_at);",
        )?;
        let mut db = Db {
            c: Connection::open(path)?,
            repo: 1,
            owners: "[1]".into(),
        };
        db.c.busy_timeout(Duration::ZERO)?;
        holder.execute_batch("BEGIN IMMEDIATE")?;
        assert!(!db.enqueue(9, false, true)?);
        holder.execute_batch("ROLLBACK")?;
        assert!(db.enqueue(9, false, true)?);
        let generation: i64 =
            db.c.query_row("SELECT generation FROM issues", [], |row| row.get(0))?;
        assert_eq!(generation, 1);

        holder.execute_batch("DROP TABLE queue_info")?;
        assert!(db.enqueue(9, false, true).is_err());
        let generation: i64 =
            db.c.query_row("SELECT generation FROM issues", [], |row| row.get(0))?;
        assert_eq!(generation, 1);
        Ok(())
    }
}
