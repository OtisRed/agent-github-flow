//! One inherited controller lease, one database, one repository, fixed personal Project capabilities only.
use super::*;
use std::{io::Write, os::unix::fs::MetadataExt};
mod api;
mod db;
#[cfg(feature = "postgres-storage")]
pub(crate) mod postgres;
mod pr;
mod storage;
use api::Api;
use db::Row;
use storage::Storage;

#[cfg(feature = "loopback-lab")]
static OFFSET: std::sync::atomic::AtomicI64 = std::sync::atomic::AtomicI64::new(0);
fn now() -> i64 {
    let seconds = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64;
    #[cfg(feature = "loopback-lab")]
    let seconds = seconds + OFFSET.load(std::sync::atomic::Ordering::Relaxed);
    seconds
}
fn hash(x: &V) -> String {
    hex::encode(Sha256::digest(x.to_string()))
}
fn snapshot_hash(x: &V, prs: &V) -> String {
    // Same canonical bytes as the v14 array without cloning entire histories.
    let mut digest = Sha256::new();
    serde_json::to_writer(&mut digest, &[x, prs]).expect("JSON values");
    hex::encode(digest.finalize())
}
fn card(x: &V) -> V {
    json!([x["issue"], x["project_id"], x["item_id"], x["created_at"]])
}
fn frame(input: &mut impl Read) -> Result<V> {
    let mut size = [0; 4];
    input.read_exact(&mut size)?;
    let n = u32::from_be_bytes(size) as usize;
    ensure!((1..65536).contains(&n), "size");
    let mut raw = vec![0; n];
    input.read_exact(&mut raw)?;
    Ok(serde_json::from_slice(&raw)?)
}
fn send(out: &mut impl Write, x: V) -> Result<()> {
    let b = serde_json::to_vec(&x)?;
    ensure!(b.len() < 65536, "reply");
    out.write_all(&(b.len() as u32).to_be_bytes())?;
    out.write_all(&b)?;
    out.flush()?;
    Ok(())
}
fn lease(p: &V) -> Result<()> {
    let fd = i32::try_from(id(&p["lock_fd"])?)?;
    let held = std::fs::metadata(format!("/proc/self/fd/{fd}"))?;
    let lock = std::fs::symlink_metadata(format!("{}.lock", s(&p["state_path"])))?;
    let db = std::fs::symlink_metadata(s(&p["state_path"]))?;
    ensure!(
        fd > 2
            && held.dev() == lock.dev()
            && held.ino() == lock.ino()
            && lock.is_file()
            && db.is_file()
            && (db.mode() | lock.mode()) & 0o077 == 0
            && db.uid() == lock.uid()
            && p["state_dev"].as_u64() == Some(db.dev())
            && p["state_ino"].as_u64() == Some(db.ino()),
        "lease"
    );
    let probe = std::fs::File::open(format!("{}.lock", s(&p["state_path"])))?;
    ensure!(
        matches!(probe.try_lock(), Err(std::fs::TryLockError::WouldBlock)),
        "lease lost"
    );
    // SAFETY: flock accepts a numeric descriptor, never a pointer. The inherited
    // open file description keeps the controller lock even after parent death.
    ensure!(
        unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) } == 0,
        "locked"
    );
    Ok(())
}
struct Engine {
    db: Storage,
    api: Api,
    selected: V,
}
impl Engine {
    fn start(p: V) -> Result<Self> {
        lease(&p)?;
        date(&p["enrolled_at"])?;
        let api = Api::new(p)?;
        let db = Storage::open(&api.cfg)?;
        Ok(Self {
            db,
            api,
            selected: V::Null,
        })
    }
    fn done(&mut self, row: &Row, d: &V, kind: &'static str, wake: bool) -> Result<&'static str> {
        self.db.finish(row, d, kind, wake)?;
        Ok(kind)
    }
    fn plan(&mut self, row: &Row, background: bool) -> Result<&'static str> {
        self.api.verify()?;
        let n = row.n;
        let x = self.api.read(n)?;
        if x["missing_card"] == true {
            if row.k["prior"] != 0 {
                return self.done(row, &block("existing-card-missing"), "blocked", false);
            }
            self.db.defer(row, now() + 60)?;
            return Ok("awaiting-card");
        }
        let archived = x["archived_card"] == true;
        if archived && x["state"] == "CLOSED" {
            return self.done(row, &V::Null, "completed", false);
        }
        let d = policy::decide(&x, &row.k, &self.api.cfg);
        if d["kind"] == "blocked" {
            return self.done(row, &d, "blocked", false);
        }
        if background
            && !archived
            && x["state"] == "CLOSED"
            && x["status"] == "done"
            && d["status"] == "done"
            && row.k["prior"]
                .as_i64()
                .is_some_and(|g| g > 0 && g == row.g - 1)
        {
            let proof = if x["latest_reopen"].is_null() && row.k["comment_id"].is_null() {
                x["scan_version"].clone()
            } else {
                V::Null
            };
            return self.done(row, &json!({"scan_version":proof}), "completed", false);
        }
        let mut prs = V::Null;
        let mut action = if archived {
            Some(("archive", "unarchive".into()))
        } else {
            None
        };
        if !archived && pr::eligible(&self.api.cfg, &x, &d) {
            self.api.stage = "pr-handoff";
            prs = self.api.candidates(n)?;
            if let Some(text) = pr::select(&self.api.cfg, &x, &d, &prs, n)? {
                action = Some(("handoff", text));
            }
        }
        if !archived && action.is_none() {
            if d["kind"] == "no-change" {
                return self.done(row, &d, "completed", false);
            }
            if d["status"] != x["status"] {
                action = Some(("status", s(&d["status"]).to_owned()));
            }
        }
        self.api.stage = if archived {
            "unarchive"
        } else {
            "verify-snapshot"
        };
        let fresh = self.api.read(n)?;
        if fresh != x || (matches!(action, Some(("handoff", _))) && self.api.candidates(n)? != prs)
        {
            return self.done(row, &d, "rescan", false);
        }
        let Some((kind, target)) = action else {
            return self.done(row, &d, "completed", false);
        };
        self.dispatch(row, &x, &prs, &d, kind, &target)
    }
    fn dispatch(
        &mut self,
        row: &Row,
        x: &V,
        prs: &V,
        d: &V,
        kind: &str,
        target: &str,
    ) -> Result<&'static str> {
        let n = row.n;
        let mut payload = json!({"version":14,"repo":self.db.repo(),"num":n,"generation":row.g,"revision":1,
        "phase":"prepared","attempt":0,"review":false,"due":now()+120,"kind":kind,
        "card":hash(&card(x)),"before":snapshot_hash(x,prs),
        "effect":hash(&json!([card(x),kind,target])),"intent":hash(&json!([x["state"],x["comments"],x["latest_reopen"],x["archived_at"],x["closed_at"]]))});
        if kind == "status" {
            payload["target"] = json!(target);
            payload["comment"] = d["comment_id"].clone();
            payload["digest"] = d["comment_digest"].clone();
        }
        if kind == "archive" || kind == "park" {
            payload["intent"] = json!(hash(&json!([x["archived_at"], x["closed_at"]])));
        }
        if kind == "handoff" {
            payload["intent"] = json!(hash(&json!([
                x["latest_reopen"],
                d["comment_id"],
                d["comment_digest"]
            ])));
            payload["author"] = self.api.cfg["pr_flow_app_author_id"].clone();
            payload["since"] = x["updated_at"].clone();
            payload["candidates"] = json!(hash(prs));
            payload["text"] = json!(hash(&json!(target)));
            payload["floor"] = json!(
                list(&x["comments"])?
                    .iter()
                    .filter_map(|c| c["id"].as_i64())
                    .max()
                    .unwrap_or(0)
            );
        }
        self.api.writable(kind)?;
        lease(&self.api.cfg)?;
        let mut op = self.db.reserve(row, payload)?;
        op["phase"] = json!("sent");
        op["due"] = json!(now() + 120);
        self.db.save(row, &mut op, "armed", false)?;
        if let Some(generation) = self.api.write(n, x, &op, target)? {
            op["rejected_generation"] = json!(generation);
            self.db.save(row, &mut op, "rejected-stale", true)?;
            return Ok(if kind == "park" { "waiting" } else { "rescan" });
        }
        if kind != "handoff" {
            let seen = self.api.read(n)?;
            ensure!(self.positive(&op, &seen, &V::Null)?, "unconfirmed");
            op["evidence"] = json!(hash(&seen));
        }
        self.db.save(row, &mut op, "receipt", true)?;
        if kind == "park" {
            return Ok("archived");
        }
        if kind != "status" {
            return self.done(row, d, "rescan", kind == "handoff");
        }
        if d["recheck"] == true && d["reopen_id"].is_null() {
            return self.done(row, d, "rescan", false);
        }
        self.done(
            row,
            d,
            "completed",
            self.api.cfg["pr_flow_enabled"] == true && matches!(target, "agent-ready" | "review"),
        )
    }
    fn park(&mut self, n: i64, proof: &V) -> Result<&'static str> {
        ensure!(
            self.api.until <= now()
                && proof["state"] == "closed"
                && proof["status"] == "done"
                && proof["archived"] == false
                && date(&proof["closed_at"])? / 1_000_000 <= now() - 14 * 86400,
            "eligibility"
        );
        self.db.stage(n, true)?;
        let row = self.db.row(n)?;
        self.api.verify()?;
        let x = self.api.read(n)?;
        ensure!(
            x["state"] == "CLOSED"
                && x["status"] == "done"
                && x["archived_card"] == false
                && x["project_id"] == proof["project"]
                && x["item_id"] == proof["item"]
                && x["issue"] == proof["issue"]
                && x["closed_at"] == proof["closed_at"]
                && self.api.read(n)? == x,
            "changed"
        );
        self.dispatch(&row, &x, &V::Null, &V::Null, "park", "archive")
    }
    fn positive(&self, op: &V, x: &V, prs: &V) -> Result<bool> {
        if x["complete"] != true
            || hash(&card(x)) != op["card"]
            || x["archived_card"] != (op["kind"] == "park")
        {
            return Ok(false);
        }
        let cs = list(&x["comments"])?;
        let mut seen = HashSet::new();
        for c in cs {
            ensure!(
                seen.insert(id(&c["id"])?)
                    && id(&c["author_id"]).is_ok()
                    && c["body"].is_string()
                    && date(&c["updated_at"])? >= date(&c["created_at"])?,
                "comment"
            );
        }
        match s(&op["kind"]) {
            "archive" | "park" => Ok(true),
            "status" => Ok(x["status"] == op["target"]
                && (op["comment"].is_null()
                    || cs.iter().any(|c| {
                        c["id"] == op["comment"]
                            && policy::trusted(&self.api.cfg, &c["author_id"])
                            && policy::digest(c) == op["digest"]
                    }))),
            "handoff" => {
                let mut matches = 0;
                for c in cs {
                    if c["author_id"] == op["author"]
                        && c["id"].as_i64() > op["floor"].as_i64()
                        && c["updated_at"] == c["created_at"]
                        && date(&c["created_at"])? >= date(&op["since"])?
                        && hash(&c["body"]) == op["text"]
                    {
                        matches += 1
                    }
                }
                Ok(matches == 1
                    && op["author"] == self.api.cfg["pr_flow_app_author_id"]
                    && policy::trusted(&self.api.cfg, &op["author"])
                    && hash(prs) == op["candidates"])
            }
            _ => bail!("kind"),
        }
    }
    fn observe(&mut self, row: &Row, op: &V) -> Result<(String, bool, bool, V)> {
        let n = row.n;
        let x = self.api.read(n)?;
        let prs = if op["kind"] == "handoff" {
            self.api.candidates(n)?
        } else {
            V::Null
        };
        let d = if op["kind"] == "status"
            && row.g == op["generation"]
            && self.api.cfg["pr_flow_enabled"] != true
        {
            policy::decide(&x, &row.k, &self.api.cfg)
        } else {
            V::Null
        };
        Ok((
            snapshot_hash(&x, &prs),
            self.positive(op, &x, &prs)?,
            hash(&card(&x)) == op["card"],
            d,
        ))
    }
    fn recover(&mut self, row: &Row, manual: &V) -> Result<&'static str> {
        let mut op = row.op.clone();
        ensure!(
            op["version"] == 14 && row.g >= id(&op["generation"])? && id(&op["due"])? <= now(),
            "due"
        );
        if manual.is_null() {
            let attempt = op["attempt"].as_i64().context("attempt")? + 1;
            ensure!(attempt <= 3 && op["review"] == false, "review");
            op["attempt"] = json!(attempt);
            op["review"] = json!(attempt == 3);
        } else {
            ensure!(
                manual["id"] == op["id"]
                    && manual["revision"] == op["revision"]
                    && manual["live"] == row.g
                    && op["review"] == true
                    && id(&manual["ticket"]).is_ok(),
                "manual"
            );
            if op["quarantine"].is_object() {
                let checks = op["quarantine"]["checks"].as_u64().context("checks")?;
                ensure!(
                    checks < 3
                        && op["phase"] == "sent"
                        && op["quarantine"]["ticket"] != manual["ticket"],
                    "late budget"
                );
                op["quarantine"]["checks"] = json!(checks + 1);
            } else {
                let reviews = op["reviews"].as_i64().unwrap_or(0);
                ensure!(reviews < 3, "operator budget");
                op["reviews"] = json!(reviews + 1);
            }
            op["ticket"] = manual["ticket"].clone();
            op["uid"] = json!(std::fs::metadata("/proc/self")?.uid());
        }
        op["live"] = json!(row.g);
        op["due"] = json!(now() + if op["attempt"] == 1 { 120 } else { 300 });
        self.db.save(
            row,
            &mut op,
            if manual.is_null() { "read" } else { "operator" },
            false,
        )?;
        self.api.verify()?;
        let a = self.observe(row, &op)?;
        let b = self.observe(row, &op)?;
        lease(&self.api.cfg)?;
        op["evidence"] = json!([[a.0, a.1, a.2], [b.0, b.1, b.2]]);
        let event = if a == b && a.1 && a.2 {
            "observed"
        } else if a == b && a.2 && op["phase"] == "prepared" && op["generation"] != row.g {
            "superseded"
        } else if a == b && a.0 == op["before"] && op["phase"] == "prepared" && op["replans"] == 0 {
            "replan"
        } else if op["review"] == true {
            "review"
        } else {
            "backoff"
        };
        let done = !matches!(event, "review" | "backoff");
        let d = &a.3;
        if event == "observed"
            && manual.is_null()
            && d["kind"] == "target"
            && d["status"] == op["target"]
            && d["comment_id"] == op["comment"]
            && d["comment_digest"] == op["digest"]
            && d["recheck"] != true
        {
            op["settle"] = d.clone();
        }
        self.db.save(row, &mut op, event, done)?;
        Ok(if op["settle"].is_object() {
            "completed"
        } else if done {
            "rescan"
        } else {
            "write-uncertain"
        })
    }
    fn process(&mut self, key: &V, manual: &V) -> Result<&'static str> {
        ensure!(key["repository_id"] == self.db.repo(), "owner");
        let row = self.db.row(id(&key["issue_number"])?)?;
        if row.g != id(&key["generation"])? {
            return Ok(if manual.is_null() {
                "rescan"
            } else {
                "waiting"
            });
        }
        if !row.op.is_null() {
            return self.recover(&row, manual);
        }
        ensure!(manual.is_null(), "no op");
        match self.plan(&row, key["foreground"] == 0) {
            Ok(kind) => Ok(kind),
            Err(error) => {
                let again = self.db.row(row.n)?;
                if !again.op.is_null() {
                    return Ok("write-uncertain");
                }
                if again.g != row.g {
                    return self.done(&again, &V::Null, "rescan", false);
                }
                self.db.defer(&row, (now() + 60).max(self.api.until))?;
                Ok(if storage::database_error(&error) {
                    "waiting"
                } else {
                    "read-failed"
                })
            }
        }
    }
    fn command(&mut self, mut cmd: V) -> Result<V> {
        #[cfg(feature = "loopback-lab")]
        OFFSET.store(
            cmd["offset"].as_i64().unwrap_or(0),
            std::sync::atomic::Ordering::Relaxed,
        );
        if self.db.disconnected() {
            self.selected = V::Null;
            self.db = Storage::open(&self.api.cfg)?;
        }
        let measurements = self.db.measurements();
        self.api.begin(cmd["auth"].take());
        let action = s(&cmd["action"]);
        let mut row = V::Null;
        let kind = match action {
            "run" | "park" | "confirm" if !self.api.authorized() => {
                self.api.until = self.db.resume_cooldown(self.api.until)?.max(now() + 60);
                self.api.cause = "rate-deferred";
                self.selected = V::Null;
                "waiting"
            }
            "quarantine" => {
                self.db.quarantine(&cmd)?;
                return Ok(json!({"kind":"quarantined"}));
            }
            "pick" => {
                row = self.db.ready(&cmd["rotation"])?;
                self.selected = row.clone();
                "picked"
            }
            "wake" => {
                ensure!(cmd["repo"] == self.db.repo(), "wrong repository");
                let queued = self.db.enqueue(id(&cmd["number"])?, false, true)?;
                let kind = if queued {
                    "queued"
                } else if cmd["sqlite_busy_v1"] == true {
                    "wake-not-started"
                } else {
                    "refused"
                };
                return Ok(json!({"kind": kind}));
            }
            "stage" => {
                self.db.stage(id(&cmd["number"])?, false)?;
                "staged"
            }
            "park" => {
                self.api.until = self.db.resume_cooldown(self.api.until)?;
                self.park(id(&cmd["number"])?, &cmd["proof"])
                    .unwrap_or("waiting")
            }
            "run" | "confirm" => {
                self.api.until = self.db.resume_cooldown(self.api.until)?;
                let key = if action == "run" {
                    self.selected.take()
                } else {
                    ensure!(cmd["manual"].is_object(), "manual");
                    cmd["key"].clone()
                };
                self.process(&key, &cmd["manual"]).unwrap_or("waiting")
            }
            _ => bail!("command"),
        };
        if action != "pick" {
            self.db.cooldown(self.api.until)?;
        }
        self.api.auth = V::Null;
        let mut metrics = self.db.metrics_since(measurements);
        metrics["http"] = json!(self.api.calls);
        metrics["mutations"] = json!(self.api.writes);
        metrics["pid"] = json!(std::process::id());
        Ok(
            json!({"kind":kind,"stage":self.api.stage,"cause":self.api.cause,"row":row,"rust":metrics}),
        )
    }
}
fn is_queue_busy(action: &str, error: &anyhow::Error) -> bool {
    matches!(action, "pick" | "run")
        && error
            .downcast_ref::<rusqlite::Error>()
            .and_then(rusqlite::Error::sqlite_error_code)
            == Some(rusqlite::ErrorCode::DatabaseBusy)
}

pub fn serve() -> Result<()> {
    let mut input = std::io::stdin();
    let mut output = std::io::stdout();
    let mut worker = Engine::start(frame(&mut input)?)?;
    send(
        &mut output,
        json!({"kind":"ready","repo":worker.db.repo(),"version":match worker.api.cfg["direct_owners"].as_array() {
            Some(ids) if ids.len() > 3 => 19,
            Some(_) => 18,
            None => 16,
        }}),
    )?;
    loop {
        let cmd = frame(&mut input)?;
        lease(&worker.api.cfg)?;
        let queue_action = match (cmd["sqlite_busy_v1"] == true, s(&cmd["action"])) {
            (true, "pick") => "pick",
            (true, "run") => "run",
            _ => "",
        };
        let result = match worker.command(cmd) {
            Ok(result) => result,
            Err(error) if is_queue_busy(queue_action, &error) => {
                worker.selected = V::Null;
                worker.api.auth = V::Null;
                json!({"kind":"queue-busy"})
            }
            Err(_) => json!({"kind":"refused"}),
        };
        send(&mut output, result)?;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_busy_pick_or_run_defers_the_queue() {
        let busy = anyhow::Error::new(rusqlite::Error::SqliteFailure(
            rusqlite::ffi::Error::new(rusqlite::ffi::SQLITE_BUSY),
            None,
        ))
        .context("queue access");
        assert!(is_queue_busy("pick", &busy));
        assert!(is_queue_busy("run", &busy));
        for action in ["wake", "stage", "confirm", "park"] {
            assert!(!is_queue_busy(action, &busy));
        }
        let io = anyhow::Error::new(rusqlite::Error::SqliteFailure(
            rusqlite::ffi::Error::new(rusqlite::ffi::SQLITE_IOERR),
            None,
        ));
        assert!(!is_queue_busy("run", &io));
    }
}
