//! PostgreSQL storage for the existing direct decision engine.
//! Local process ownership and the wire protocol remain in the controller.
use super::{
    db::{Row, owner_ids, rejected_generation},
    hash, id, now, s,
};
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value as V, json};
use std::{io::Read, path::Path, time::Duration};
use tokio::runtime::{Builder, Runtime};
use tokio_postgres::{Client, Config, Row as PgRow, Transaction, config::SslMode, types::ToSql};
use tokio_postgres_rustls::MakeRustlsConnect;

pub struct Postgres {
    pub repo: i64,
    owners: String,
    client: Client,
    runtime: Runtime,
}

const READY: &str = "SELECT repository_id,issue_number,coalesce(live,0),generation
    FROM work_queue JOIN issues USING(repository_id,issue_number) LEFT JOIN queue_info USING(position)
    WHERE generation>greatest(completed_generation,blocked_generation)
      AND (uncertain_since IS NULL OR uncertain_since <= $1::bigint-120)
      AND (retry_after IS NULL OR retry_after <= $1::bigint OR
        (repository_id IN (SELECT value::bigint FROM jsonb_array_elements_text($2::text::jsonb)) AND EXISTS
        (SELECT 1 FROM native_ops WHERE repo=repository_id AND num=issue_number AND due <= $1::bigint AND review=0)))
      AND (repository_id NOT IN (SELECT value::bigint FROM jsonb_array_elements_text($2::text::jsonb)) OR
        coalesce((SELECT until_time FROM direct_budget WHERE repo=repository_id),0) <= $1::bigint)
    ORDER BY (coalesce(live,0)=$3::bigint) DESC,
        (repository_id <= CASE WHEN live<>0 THEN $4::bigint ELSE $5::bigint END),repository_id,position LIMIT 1";

fn required(affected: u64) -> Result<()> {
    ensure!(affected == 1, "operation changed");
    Ok(())
}

async fn audit(tx: &Transaction<'_>, op: &V, event: &str) -> Result<()> {
    tx.execute("INSERT INTO native_log(repo,num,id,revision,event,at,payload) VALUES ($1,$2,$3,$4,$5,$6::bigint,$7)",
        &[&id(&op["repo"])?, &id(&op["num"])?, &s(&op["id"]), &id(&op["revision"])?, &event, &now(), &op.to_string()]).await?;
    Ok(())
}

async fn complete(tx: &Transaction<'_>, repo: i64, row: &Row, d: &V, wake: bool) -> Result<()> {
    let extra = i64::from(wake || d["recheck"] == true);
    required(tx.execute("UPDATE issues SET completed_generation=generation,generation=generation+$1,
        comment_id=coalesce($2,comment_id),comment_digest=coalesce($3,comment_digest),reopen_id=coalesce($4,reopen_id),
        error_code=NULL,retry_after=NULL WHERE repository_id=$5 AND issue_number=$6 AND uncertain_since IS NULL",
        &[&extra,&d["comment_id"].as_i64(),&d["comment_digest"].as_str(),&d["reopen_id"].as_i64(),&repo,&row.n]).await?)?;
    tx.execute(
        "DELETE FROM scan_proofs WHERE repository_id=$1 AND issue_number=$2",
        &[&repo, &row.n],
    )
    .await?;
    if let Some(proof) = d["scan_version"].as_str() {
        tx.execute(
            "INSERT INTO scan_proofs VALUES($1,$2,$3,$4,$5::bigint)",
            &[&repo, &row.n, &row.g, &proof, &now()],
        )
        .await?;
    }
    if super::db::uses_workspace_ready(repo) {
        tx.execute(
            "DELETE FROM workspace_ready WHERE repository_id=$1 AND issue_number=$2",
            &[&repo, &row.n],
        )
        .await?;
        if d["status"] == "agent-ready"
            && let Some(cid) = d["comment_id"].as_i64()
        {
            tx.execute(
                "INSERT INTO workspace_ready VALUES($1,$2,$3,$4)",
                &[&repo, &row.n, &row.g, &cid],
            )
            .await?;
        }
    }
    Ok(())
}

async fn move_tail(tx: &Transaction<'_>, repo: i64, n: i64) -> Result<()> {
    let prior: i64 = tx
        .query_one(
            "DELETE FROM work_queue WHERE repository_id=$1 AND issue_number=$2 RETURNING position",
            &[&repo, &n],
        )
        .await?
        .try_get(0)?;
    let next = tx
        .query_opt(
            "INSERT INTO work_queue(repository_id,issue_number)
        SELECT repository_id,issue_number FROM issues WHERE repository_id=$1 AND issue_number=$2
          AND generation>greatest(completed_generation,blocked_generation) RETURNING position",
            &[&repo, &n],
        )
        .await?;
    if let Some(next) = next {
        let position: i64 = next.try_get(0)?;
        tx.execute(
            "UPDATE queue_info SET position=$1 WHERE position=$2",
            &[&position, &prior],
        )
        .await?;
    } else {
        tx.execute("DELETE FROM queue_info WHERE position=$1", &[&prior])
            .await?;
    }
    Ok(())
}

async fn issue_lock(tx: &Transaction<'_>, repo: i64, row: &Row) -> Result<()> {
    issue_lock_for(tx, repo, row, None).await
}

async fn issue_lock_for(tx: &Transaction<'_>, repo: i64, row: &Row, rejected: Option<i64>) -> Result<()> {
    let exact = rejected.is_none().then_some(row.g);
    ensure!(tx.query_opt("SELECT generation FROM issues WHERE repository_id=$1 AND issue_number=$2
        AND (generation=$3 OR generation>=$4) AND generation>greatest(completed_generation,blocked_generation) FOR UPDATE",
        &[&repo,&row.n,&exact,&rejected]).await?.is_some(), "generation");
    Ok(())
}

pub(crate) async fn connect_database(release: bool) -> Result<Client> {
    let env = |name| std::env::var(name).context(name);
    let host = env("PGHOST")?;
    let database = env("PGDATABASE")?;
    let prefix = if release { "agf_queue_release_" } else { "agf_queue_test_" };
    let username = env("PGUSER")?;
    ensure!(
        release != cfg!(feature = "loopback-lab") && host == "mws03.mikr.us"
            && database.strip_prefix(prefix).is_some_and(|suffix| !suffix.is_empty()
                && suffix.bytes().all(|byte| byte.is_ascii_digit()))
            && (!release || username == format!("{database}_worker")),
        "PostgreSQL profile boundary"
    );
    ensure!(env("PGSSLMODE")? == "verify-full", "verified TLS required");
    let port = env("PGPORT")?.parse::<u16>()?;
    let ca = std::fs::read(Path::new(&env("PGSSLROOTCERT")?))?;
    let mut roots = rustls::RootCertStore::empty();
    for cert in rustls_pemfile::certs(&mut ca.as_slice()) {
        roots.add(cert?)?;
    }
    ensure!(!roots.is_empty(), "trust store empty");
    let tls = MakeRustlsConnect::new(
        rustls::ClientConfig::builder()
            .with_root_certificates(roots)
            .with_no_client_auth(),
    );
    let mut config = Config::new();
    config
        .host(&host)
        .port(port)
        .dbname(&database)
        .user(&username)
        .password(env("PGPASSWORD")?)
        .ssl_mode(SslMode::Require)
        .connect_timeout(Duration::from_secs(8));
    let (client, task) = config.connect(tls).await?;
    tokio::spawn(async move {
        let _ = task.await;
    });
    client
        .batch_execute(
            "SET search_path=agf_direct,pg_catalog; SET lock_timeout='1500ms';
        SET statement_timeout='10000ms'; SET synchronous_commit=on",
        )
        .await?;
    Ok(client)
}
impl Postgres {
    pub fn open(p: &V) -> Result<Self> {
        let repo = id(&p["repository_id"])?;
        let owners = owner_ids(p, repo)?;
        let runtime = Builder::new_current_thread().enable_all().build()?;
        let client = runtime.block_on(connect_database(p["state_backend"] == "postgres-release"))?;
        runtime.block_on(async {
            let acquired: bool = client.query_one("SELECT pg_try_advisory_lock(-$1::bigint)", &[&repo])
                .await?.try_get(0)?;
            ensure!(acquired, "PostgreSQL repository already owned");
            let metadata=client.query_one("SELECT version FROM backend_version", &[]).await?;
            let version: i64=metadata.try_get(0)?;
            ensure!(matches!(version,14|16),"postgres backend version");
            let boundary: String=client.query_one("SELECT enrolled_at FROM project_boundaries WHERE repository_id=$1",&[&repo]).await?.try_get(0)?;
            ensure!(boundary==p["enrolled_at"],"boundary");
            let invalid: bool=client.query_one("SELECT EXISTS(SELECT 1 FROM issues WHERE repository_id=$1 AND
                (uncertain_since IS NOT NULL OR retry_after>=253402300799 OR error_code ~ '^v1[1234]-')
                AND NOT EXISTS(SELECT 1 FROM native_ops WHERE repo=repository_id AND num=issue_number AND error_code LIKE 'v14-%'))
                OR EXISTS(SELECT 1 FROM native_ops WHERE repo NOT IN (SELECT value::bigint FROM jsonb_array_elements_text($2::text::jsonb))
                OR (payload::jsonb->>'version')::bigint IS DISTINCT FROM 14)
                OR ($3::bigint=16 AND EXISTS(SELECT 1 FROM native_log WHERE event='quarantine'
                AND repo NOT IN (SELECT value::bigint FROM jsonb_array_elements_text($2::text::jsonb))))",
                &[&repo,&owners,&version]).await?.try_get(0)?;
            ensure!(!invalid,"legacy");
            Ok::<_,anyhow::Error>(())
        })?;
        Ok(Self {
            repo,
            owners,
            client,
            runtime,
        })
    }

    pub fn disconnected(&self) -> bool {
        self.client.is_closed()
    }

    fn query(&self, sql: &str, params: &[&(dyn ToSql + Sync)]) -> Result<Option<PgRow>> {
        Ok(self.runtime.block_on(self.client.query_opt(sql, params))?)
    }

    pub fn ready(&self, rotation: &V) -> Result<V> {
        let row = self.query(
            READY,
            &[
                &now(),
                &self.owners,
                &rotation[0].as_i64(),
                &rotation[1].as_i64(),
                &rotation[2].as_i64(),
            ],
        )?;
        let Some(row) = row else { return Ok(V::Null) };
        Ok(
            json!({"repository_id": row.try_get::<_,i64>(0)?, "issue_number": row.try_get::<_,i64>(1)?,
                 "foreground": row.try_get::<_,i64>(2)?, "generation": row.try_get::<_,i64>(3)?}),
        )
    }

    pub fn row(&self, n: i64) -> Result<Row> {
        let data=self.query("SELECT generation,comment_id,comment_digest,reopen_id,completed_generation,payload
            FROM issues LEFT JOIN native_ops ON repo=repository_id AND num=issue_number
            WHERE repository_id=$1 AND issue_number=$2 AND generation>greatest(completed_generation,blocked_generation)",
            &[&self.repo,&n])?.context("generation")?;
        let payload: Option<String> = data.try_get(5)?;
        Ok(Row {
            n,
            g: data.try_get(0)?,
            k: json!({"comment_id":data.try_get::<_,Option<i64>>(1)?,
            "comment_digest":data.try_get::<_,Option<String>>(2)?,"reopen_id":data.try_get::<_,Option<i64>>(3)?,
            "prior":data.try_get::<_,i64>(4)?}),
            op: serde_json::from_str(payload.as_deref().unwrap_or("null"))?,
        })
    }

    pub fn enqueue(&mut self, n: i64, nightly: bool, live: bool) -> Result<bool> {
        let repo = self.repo;
        self.runtime.block_on(async {
            let tx=self.client.transaction().await?;
            tx.execute("INSERT INTO issues(repository_id,issue_number) VALUES($1,$2) ON CONFLICT DO NOTHING",&[&repo,&n]).await?;
            let pending:bool=tx.query_one("SELECT generation<>completed_generation OR error_code IS NOT NULL
              OR uncertain_since IS NOT NULL OR retry_after IS NOT NULL FROM issues
              WHERE repository_id=$1 AND issue_number=$2 FOR UPDATE",&[&repo,&n]).await?.try_get(0)?;
            ensure!(!(nightly&&pending),"busy");
            tx.execute("UPDATE issues SET generation=generation+1,retry_after=CASE WHEN
              generation>greatest(completed_generation,blocked_generation) THEN retry_after END
              WHERE repository_id=$1 AND issue_number=$2",&[&repo,&n]).await?;
            tx.execute("INSERT INTO work_queue(repository_id,issue_number) VALUES($1,$2) ON CONFLICT DO NOTHING",&[&repo,&n]).await?;
            tx.execute("INSERT INTO queue_info(position,live,queued_at)
              SELECT position,$1,$2::bigint FROM work_queue WHERE repository_id=$3 AND issue_number=$4
              ON CONFLICT(position) DO UPDATE SET live=greatest(queue_info.live,excluded.live)",
                &[&i64::from(live),&now(),&repo,&n]).await?;
            tx.commit().await?;
            Ok(true)
        })
    }

    pub fn stage(&mut self, n: i64, nightly: bool) -> Result<()> {
        self.enqueue(n, nightly, false)?;
        Ok(())
    }

    pub fn cooldown(&self, until: i64) -> Result<()> {
        if until > now() {
            self.runtime.block_on(self.client.execute("INSERT INTO direct_budget VALUES($1,$2)
                ON CONFLICT(repo) DO UPDATE SET until_time=greatest(direct_budget.until_time,excluded.until_time)",
                &[&self.repo,&until]))?;
        }
        Ok(())
    }

    pub fn resume_cooldown(&self, pending: i64) -> Result<i64> {
        let persisted: i64 = self
            .query(
                "SELECT coalesce((SELECT until_time FROM direct_budget WHERE repo=$1),0)",
                &[&self.repo],
            )?
            .context("cooldown")?
            .try_get(0)?;
        if pending > persisted {
            self.cooldown(pending)?;
        }
        Ok(pending.max(persisted))
    }

    pub fn reserve(&mut self, row: &Row, mut op: V) -> Result<V> {
        let repo = self.repo;
        self.runtime.block_on(async {
            let tx=self.client.transaction().await?;
            issue_lock(&tx,repo,row).await?;
            if op["kind"]!="handoff" {
                let previous=if op["kind"]=="park" {"archive"} else {"park"};
                let cycle=tx.query_opt("SELECT id FROM native_log WHERE repo=$1 AND num=$2 AND event IN ('observed','receipt')
                    AND payload::jsonb->>'kind'=$3 ORDER BY log_position DESC LIMIT 1",&[&repo,&row.n,&previous]).await?
                    .map(|r| r.try_get::<_,String>(0)).transpose()?;
                op["intent"]=json!(hash(&json!([op["intent"],cycle])));
            }
            let same:bool=tx.query_one("SELECT EXISTS(SELECT 1 FROM native_log WHERE repo=$1 AND num=$2
                AND event IN ('observed','receipt') AND payload::jsonb->>'effect'=$3 AND payload::jsonb->>'intent'=$4
                AND (event='observed' OR payload::jsonb->>'kind' IN ('handoff','archive','park')
                    OR (payload::jsonb->>'generation')::bigint=$5))",
                &[&repo,&row.n,&s(&op["effect"]),&s(&op["intent"]),&row.g]).await?.try_get(0)?;
            ensure!(!same,"regressed");
            let quarantined:bool=tx.query_one("SELECT EXISTS(SELECT 1 FROM native_log WHERE repo=$1 AND num=$2
                AND event='quarantine' AND payload::jsonb->>'effect'=$3)",&[&repo,&row.n,&s(&op["effect"])]).await?.try_get(0)?;
            ensure!(!quarantined,"quarantined effect");
            op["replans"]=json!(tx.query_one("SELECT count(*) FROM native_log WHERE repo=$1 AND num=$2
                AND event='replan' AND (payload::jsonb->>'generation')::bigint=$3",&[&repo,&row.n,&row.g]).await?.try_get::<_,i64>(0)?);
            let mut opaque_id=[0_u8;32];
            std::fs::File::open("/dev/urandom")?.read_exact(&mut opaque_id)?;
            op["id"]=json!(hex::encode(opaque_id));
            let status=op["kind"]=="status";
            required(tx.execute("UPDATE issues SET error_code=$1,retry_after=253402300799,
                uncertain_since=$2::bigint,uncertain_generation=$3,uncertain_target=$4,
                uncertain_comment_id=$5,uncertain_comment_digest=$6 WHERE repository_id=$7 AND issue_number=$8
                AND uncertain_since IS NULL AND coalesce(retry_after,0)<=$9::bigint",
                &[&format!("v14-{}",s(&op["kind"])),&status.then(now),&status.then_some(row.g),
                    &op["target"].as_str(),&op["comment"].as_i64(),&op["digest"].as_str(),&repo,&row.n,&now()]).await?)?;
            tx.execute("INSERT INTO native_ops VALUES($1,$2,$3,1,$4::bigint,0,$5)",
                &[&repo,&row.n,&s(&op["id"]),&id(&op["due"])?,&op.to_string()]).await?;
            audit(&tx,&op,"prepared").await?;
            tx.commit().await?;
            Ok(op)
        })
    }

    pub fn quarantine(&mut self, request: &V) -> Result<()> {
        let repo = self.repo;
        let n = id(&request["num"])?;
        let row = self.row(n)?;
        let mut op = row.op.clone();
        let rev = id(&request["revision"])?;
        let ticket = id(&request["ticket"])?;
        super::db::validate_quarantine(repo, n, &row, request, rev)?;
        self.runtime.block_on(async {
            let tx=self.client.transaction().await?;
            issue_lock(&tx,repo,&row).await?;
            use std::os::unix::fs::MetadataExt;
            let uid=std::fs::metadata("/proc/self")?.uid();
            op["quarantine"]=json!({"uid":uid,"ticket":ticket,"live":row.g,"checks":0,"at":now()});
            op["revision"]=json!(rev.checked_add(1).context("revision")?);
            required(tx.execute("UPDATE native_ops SET revision=revision+1,payload=$1 WHERE repo=$2 AND num=$3
              AND id=$4 AND revision=$5 AND review=1 AND due<=$6::bigint AND EXISTS(SELECT 1 FROM issues
                WHERE repository_id=$2 AND issue_number=$3 AND retry_after>=253402300799 AND error_code=$7)
              AND EXISTS(SELECT 1 FROM native_log l WHERE l.id=native_ops.id AND l.revision=native_ops.revision AND l.payload=native_ops.payload)",
              &[&op.to_string(),&repo,&n,&s(&op["id"]),&rev,&now(),&format!("v14-{}",s(&op["kind"]))]).await?)?;
            audit(&tx,&op,"quarantine").await?;
            required(tx.execute("UPDATE backend_version SET version=16",&[]).await?)?;
            tx.commit().await?;
            Ok(())
        })
    }

    pub fn save(&mut self, row: &Row, op: &mut V, event: &str, finish: bool) -> Result<()> {
        let repo = self.repo;
        self.runtime.block_on(async {
            let tx=self.client.transaction().await?;
            let rejected=rejected_generation(row,op,event,finish)?;
            issue_lock_for(&tx,repo,row,rejected).await?;
            let rev=id(&op["revision"])?;
            required(tx.execute("DELETE FROM native_ops WHERE repo=$1 AND num=$2 AND id=$3 AND revision=$4",
                &[&repo,&row.n,&s(&op["id"]),&rev]).await?)?;
            op["revision"]=json!(rev+1);
            audit(&tx,op,event).await?;
            if finish {
                let positive=matches!(event,"observed"|"receipt");
                ensure!(positive||rejected.is_some()||op["phase"]=="prepared","unsafe");
                required(tx.execute("UPDATE issues SET retry_after=NULL,error_code=NULL,
                    comment_id=coalesce(CASE WHEN $1::boolean THEN uncertain_comment_id END,comment_id),
                    comment_digest=coalesce(CASE WHEN $1::boolean THEN uncertain_comment_digest END,comment_digest),
                    uncertain_since=NULL,uncertain_generation=NULL,uncertain_target=NULL,uncertain_comment_id=NULL,uncertain_comment_digest=NULL
                    WHERE repository_id=$2 AND issue_number=$3 AND error_code=$4",
                    &[&positive,&repo,&row.n,&format!("v14-{}",s(&op["kind"]))]).await?)?;
                if event=="observed" && op["settle"].is_object() {
                    ensure!(op["kind"]=="status"&&op["generation"]==row.g,"settle");
                    complete(&tx,repo,row,&op["settle"],false).await?;
                }
                if event!="receipt" { move_tail(&tx,repo,row.n).await?; }
            } else {
                let review=op["review"].as_bool().map(i64::from);
                tx.execute("INSERT INTO native_ops VALUES($1,$2,$3,$4,$5::bigint,$6,$7)",
                    &[&repo,&row.n,&s(&op["id"]),&(rev+1),&id(&op["due"])?,&review,&op.to_string()]).await?;
            }
            tx.commit().await?;
            Ok(())
        })
    }

    pub fn defer(&self, row: &Row, until: i64) -> Result<()> {
        self.runtime.block_on(self.client.execute(
            "UPDATE issues SET retry_after=$1::bigint WHERE repository_id=$2
            AND issue_number=$3 AND generation=$4 AND coalesce(retry_after,0)<253402300799",
            &[&until, &self.repo, &row.n, &row.g],
        ))?;
        Ok(())
    }

    pub fn finish(&mut self, row: &Row, d: &V, kind: &str, wake: bool) -> Result<()> {
        let repo = self.repo;
        self.runtime.block_on(async {
            let tx=self.client.transaction().await?;
            issue_lock(&tx,repo,row).await?;
            if wake {
                tx.execute("INSERT INTO work_queue(repository_id,issue_number) VALUES($1,$2) ON CONFLICT DO NOTHING",&[&repo,&row.n]).await?;
                tx.execute("UPDATE queue_info SET live=1 WHERE position=(SELECT position FROM work_queue
                    WHERE repository_id=$1 AND issue_number=$2)",&[&repo,&row.n]).await?;
            }
            match kind {
                "completed"=>complete(&tx,repo,row,d,wake).await?,
                "blocked"=>{ tx.execute("UPDATE issues SET blocked_generation=generation,error_code=$1
                    WHERE repository_id=$2 AND issue_number=$3",&[&s(&d["reason"]),&repo,&row.n]).await?; },
                "rescan" if wake=>{ tx.execute("UPDATE issues SET generation=generation+1
                    WHERE repository_id=$1 AND issue_number=$2",&[&repo,&row.n]).await?; },
                "rescan"=>(),
                _=>bail!("outcome"),
            }
            if kind!="rescan" || !wake { move_tail(&tx,repo,row.n).await?; }
            tx.commit().await?;
            Ok(())
        })
    }
}
