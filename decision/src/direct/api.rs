use super::*;
use std::time::{Duration, Instant};
use url::Url;
const HOST: &str = "https://api.github.com";
pub struct Api {
    agent: ureq::Agent,
    base: String,
    root: String,
    pub cfg: V,
    pub auth: V,
    pub calls: u32,
    pub writes: u32,
    pub until: i64,
    pub cause: &'static str,
    pub stage: &'static str,
    start: Instant,
    bytes: usize,
    previous_card: V,
}
fn node(x: &V) -> Result<&str> {
    let v = s(x);
    ensure!(
        !v.is_empty() && v.len() <= 256 && v.bytes().all(|b| b.is_ascii_graphic()),
        "node"
    );
    Ok(v)
}
pub fn component(v: &V) -> Result<&str> {
    let t = node(v)?;
    ensure!(
        t != "."
            && t != ".."
            && t.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-._".contains(&b)),
        "component"
    );
    Ok(t)
}
pub fn endpoint(p: &V) -> Result<String> {
    #[cfg(feature = "loopback-lab")]
    return Ok(format!(
        "http://127.0.0.1:{}",
        u16::try_from(id(&p["lab_port"])?)?
    ));
    #[cfg(not(feature = "loopback-lab"))]
    {
        ensure!(p.get("lab_port").is_none(), "no override");
        Ok(HOST.to_owned())
    }
}
impl Api {
    pub fn new(p: V) -> Result<Self> {
        let root = format!(
            "/repos/{}/{}",
            component(&p["owner"])?,
            component(&p["repository"])?
        );
        component(&p["project_owner"])?;
        id(&p["project_number"])?;
        Ok(Self {
            agent: ureq::AgentBuilder::new()
                .try_proxy_from_env(false)
                .redirects(0)
                .timeout(Duration::from_secs(10))
                .max_idle_connections(2)
                .build(),
            base: endpoint(&p)?,
            root,
            cfg: p,
            auth: V::Null,
            calls: 0,
            writes: 0,
            until: 0,
            cause: "invalid-data",
            stage: "snapshot",
            start: Instant::now(),
            bytes: 0,
            previous_card: V::Null,
        })
    }
    pub fn begin(&mut self, auth: V) {
        self.cause = "invalid-data";
        self.stage = "snapshot";
        self.auth = auth;
        self.calls = 0;
        self.bytes = 0;
        self.previous_card = V::Null;
        self.writes = 0;
        self.start = Instant::now();
    }
    pub fn authorized(&self) -> bool {
        ["app", "pr"].into_iter().all(|role| {
            if role == "pr" && self.cfg["pr_flow_enabled"] != true {
                return true;
            }
            let token = s(&self.auth[role][0]);
            !token.is_empty()
                && token.len() <= 4096
                && token.bytes().all(|b| b.is_ascii_graphic())
                && self.auth[role][1]
                    .as_i64()
                    .is_some_and(|t| t > now() + 60 && t <= now() + 28860)
        })
    }
    pub fn writable(&self, kind: &str) -> Result<()> {
        let role = if kind == "handoff" { "pr" } else { "app" };
        ensure!(
            self.calls < 127
                && self.start.elapsed().as_secs() < 43
                && now() >= self.until
                && id(&self.auth[role][1])? > now() + 30
                && self.bytes < 15_900_000,
            "preflight"
        );
        Ok(())
    }
    fn request(
        &mut self,
        path: &str,
        role: &str,
        body: Option<V>,
        write: bool,
    ) -> Result<(V, String)> {
        ensure!(
            self.calls < 128 && self.start.elapsed().as_secs() < 45 && now() >= self.until,
            "budget"
        );
        let token = s(&self.auth[role][0]);
        ensure!(
            token.len() <= 4096
                && !token.is_empty()
                && token.bytes().all(|b| b.is_ascii_graphic())
                && id(&self.auth[role][1])? > now() + 15
                && id(&self.auth[role][1])? <= now() + 28860,
            "expired"
        );
        let req = self
            .agent
            .request(
                if body.is_some() { "POST" } else { "GET" },
                &format!("{}{path}", self.base),
            )
            .set("Authorization", &format!("Bearer {token}"))
            .set("Accept", "application/vnd.github+json")
            .set("X-GitHub-Api-Version", "2026-03-10")
            .set("Content-Type", "application/json");
        self.calls += 1;
        self.writes += u32::from(write);
        let response = match body {
            Some(b) => req.send_bytes(&serde_json::to_vec(&b)?),
            None => req.call(),
        };
        let resp = match response {
            Ok(r) | Err(ureq::Error::Status(_, r)) => r,
            _ => {
                self.cause = "network";
                bail!("transport")
            }
        };
        let header = |name| resp.header(name).and_then(|v| v.parse::<i64>().ok());
        let limited =
            matches!(resp.status(), 403 | 429) || header("X-RateLimit-Remaining") == Some(0);
        if limited || header("Retry-After").is_some() {
            self.until = (now().saturating_add(header("Retry-After").unwrap_or(120).max(60)))
                .max(header("X-RateLimit-Reset").unwrap_or(0));
        }
        if !matches!(resp.status(), 200 | 201) {
            self.cause = match resp.status() {
                401 => "http-401",
                403 => "http-403",
                404 => "http-404",
                429 => "http-429",
                _ => "http-other",
            };
            bail!("http")
        }
        let links = resp.all("Link").join(",");
        let len = header("Content-Length");
        ensure!(
            len.is_some()
                || resp
                    .header("Transfer-Encoding")
                    .is_some_and(|v| v.eq_ignore_ascii_case("chunked")),
            "framing"
        );
        let mut raw = vec![];
        resp.into_reader().take(8_000_001).read_to_end(&mut raw)?;
        self.bytes += raw.len();
        ensure!(
            self.bytes <= 16_000_000
                && raw.len() <= 8_000_000
                && len.is_none_or(|n| n == raw.len() as i64),
            "length"
        );
        Ok((serde_json::from_slice(&raw)?, links))
    }
    fn get(&mut self, path: &str, role: &str) -> Result<V> {
        Ok(self.request(path, role, None, false)?.0)
    }
    fn project_call(&mut self, req: V) -> Result<V> {
        ensure!(
            self.start.elapsed().as_secs() < 45 && self.until <= now(),
            "deadline"
        );
        super::lease(&self.cfg)?;
        super::send(&mut std::io::stdout().lock(), json!({"project":req}))?;
        let mut response = super::frame(&mut std::io::stdin().lock())?;
        if let Some(delay) = response["retry"].as_i64() {
            self.until = self.until.max(now().saturating_add(delay));
        }
        ensure!(response["ok"] == true, "project refused");
        Ok(response["value"].take())
    }
    pub fn verify(&mut self) -> Result<()> {
        let r = self.get(&self.root.clone(), "app")?;
        ensure!(
            r["id"] == self.cfg["repository_id"]
                && s(&r["full_name"]).eq_ignore_ascii_case(&self.root[7..]),
            "repo"
        );
        Ok(())
    }
    fn pages(&mut self, path: &str, role: &str, filter: &str) -> Result<Vec<V>> {
        let mut all = vec![];
        let mut seen = HashSet::new();
        for page in 1..=100 {
            let suffix = format!("&page={page}");
            let (v, links) = self.request(
                &format!("{path}?{filter}per_page=100{suffix}"),
                role,
                None,
                false,
            )?;
            let V::Array(rows) = v else { bail!("page") };
            let n = rows.len();
            ensure!(n <= 100, "size");
            all.extend(rows);
            if links.is_empty() && n < 100 {
                return Ok(all);
            }
            if links.is_empty() {
                continue;
            }
            let mut next = None;
            for part in links.split(',') {
                let (href, rel) = part
                    .trim()
                    .strip_prefix('<')
                    .context("link")?
                    .split_once(">;")
                    .context("rel")?;
                let rel = rel
                    .trim()
                    .strip_prefix("rel=\"")
                    .and_then(|r| r.strip_suffix('"'))
                    .context("rel")?;
                ensure!(
                    matches!(rel, "next" | "last" | "prev" | "first"),
                    "relation"
                );
                if rel != "next" {
                    continue;
                }
                let u = Url::parse(href)?;
                ensure!(
                    next.is_none()
                        && u.origin().ascii_serialization() == HOST
                        && u.username().is_empty()
                        && u.password().is_none()
                        && u.fragment().is_none()
                        && (u.path() == path
                            || (u.path()
                                == path.replacen(
                                    &self.root,
                                    &format!("/repositories/{}", self.cfg["repository_id"]),
                                    1
                                ))),
                    "origin"
                );
                let values: Vec<_> = u.query_pairs().filter(|(k, _)| k == "page").collect();
                ensure!(values.len() == 1, "pagination");
                let value = values[0].1.to_string();
                ensure!(
                    !value.is_empty()
                        && value.len() < 1024
                        && value == (page + 1).to_string()
                        && seen.insert(value.clone()),
                    "progress"
                );
                next = Some(value);
            }
            if next.is_none() {
                return Ok(all);
            }
        }
        bail!("page limit")
    }
    pub fn read(&mut self, n: i64) -> Result<V> {
        let path = format!("{}/issues/{n}", self.root);
        let h = self.get(&path, "app")?;
        ensure!(
            h["number"] == n
                && h.get("pull_request").is_none()
                && matches!(s(&h["state"]), "open" | "closed"),
            "header"
        );
        date(&h["created_at"])?;
        date(&h["updated_at"])?;
        let mut cs = self.pages(&format!("{path}/comments"), "app", "")?;
        ensure!(
            cs.len() <= 1024
                && h.get("comments")
                    .is_none_or(|v| v.as_u64() == Some(cs.len() as u64)),
            "history"
        );
        for c in &mut cs {
            ensure!(c.is_object() && c["user"].is_object(), "comment");
            *c = json!({"id":c["id"].take(),"author_id":c["user"]["id"].take(),"body":c["body"].take(),"created_at":c["created_at"].take(),"updated_at":c["updated_at"].take()});
        }
        let mut latest = V::Null;
        let mut last = (i64::MIN, 0);
        for e in self.pages(&format!("{path}/events"), "app", "")? {
            ensure!(e.is_object(), "event");
            if e["event"] == "reopened" {
                let key = (date(&e["created_at"])?, id(&e["id"])?);
                if key > last {
                    last = key;
                    latest = json!({"id":key.1,"created_at":e["created_at"]});
                }
            }
        }
        let mut x = self.project_call(json!(["read", n, node(&h["node_id"])?, h["created_at"]]))?;
        if x == true {
            ensure!(self.previous_card.is_object(), "missing first observation");
            x = self.previous_card.clone();
        } else {
            ensure!(x.is_object(), "card");
            self.previous_card = x.clone();
        }
        if x["missing_card"] == true {
            self.previous_card = V::Null;
            return Ok(x);
        }
        let again = self.get(&path, "app")?;
        ensure!(
            ["number", "node_id", "state", "created_at", "updated_at"]
                .iter()
                .all(|k| h[k] == again[k]),
            "changed"
        );
        if again["state"] == "closed"
            && x["status"] == "done"
            && x["archived_card"] == false
            && again["comments"].is_u64()
            && again["comments"] == h["comments"]
            && h["closed_at"] == again["closed_at"]
            && let Ok(closed) = date(&again["closed_at"])
            && date(&again["created_at"])? <= closed
            && closed <= date(&again["updated_at"])?
        {
            let parts = [
                &again["number"],
                &again["node_id"],
                &x["item_id"],
                &again["comments"],
                &again["created_at"],
                &again["closed_at"],
                &again["updated_at"],
            ];
            let identity = parts
                .iter()
                .map(|v| v.to_string())
                .collect::<Vec<_>>()
                .join(", ");
            if identity.is_ascii() {
                x["scan_version"] = json!(hex::encode(Sha256::digest(format!("[{identity}]"))));
            }
        }
        ensure!(
            h["closed_at"] == again["closed_at"] && h["comments"] == again["comments"],
            "changed"
        );
        x["closed_at"] = h["closed_at"].clone();
        x["complete"] = json!(true);
        x["issue"] = h["node_id"].clone();
        x["state"] = json!(s(&h["state"]).to_uppercase());
        x["created_at"] = h["created_at"].clone();
        x["updated_at"] = h["updated_at"].clone();
        x["comments"] = V::Array(cs);
        x["latest_reopen"] = latest;
        Ok(x)
    }
    pub fn candidates(&mut self, n: i64) -> Result<V> {
        let mut numbers = std::collections::BTreeSet::new();
        for e in self.pages(&format!("{}/issues/{n}/timeline", self.root), "pr", "")? {
            let h = &e["source"]["issue"];
            if e["event"] != "cross-referenced" || h["pull_request"].is_null() {
                continue;
            }
            let url = format!("{HOST}{}", self.root);
            if !s(&h["repository_url"]).eq_ignore_ascii_case(&url) {
                continue;
            }
            let i = id(&h["number"])?;
            ensure!(
                s(&h["pull_request"]["url"]).eq_ignore_ascii_case(&format!("{url}/pulls/{i}")),
                "pr"
            );
            numbers.insert(i);
        }
        let mut prs = vec![];
        for i in numbers {
            let r = self.get(&format!("{}/pulls/{i}", self.root), "pr")?;
            ensure!(
                r["number"] == i
                    && r["head"]["ref"].is_string()
                    && r["base"]["ref"].is_string()
                    && date(&r["updated_at"])? >= date(&r["created_at"])?
                    && r["merged"].is_boolean()
                    && matches!(s(&r["state"]), "open" | "closed"),
                "pr"
            );
            prs.push(json!({"id":i,"state":r["state"],"merged":r["merged"],"created_at":r["created_at"],"updated_at":r["updated_at"],"merged_at":r["merged_at"],"head":r["head"]["ref"],"base":r["base"]["ref"],"body":r["body"],"same":r["head"]["repo"]["id"]==self.cfg["repository_id"] && r["base"]["repo"]["id"]==self.cfg["repository_id"]}));
        }
        Ok(V::Array(prs))
    }
    pub fn write(&mut self, n: i64, x: &V, op: &V, target: &str) -> Result<Option<i64>> {
        super::lease(&self.cfg)?;
        let kind = s(&op["kind"]);
        match kind {
            "handoff" => {
                let path = format!("{}/issues/{n}/comments", self.root);
                let (r, _) = self.request(&path, "pr", Some(json!({"body":target})), true)?;
                let receipt = id(&r["id"])?;
                ensure!(
                    list(&x["comments"])?
                        .iter()
                        .all(|c| c["id"].as_i64().is_some_and(|i| i < receipt)),
                    "receipt"
                );
            }
            "archive" | "park" | "status" => {
                let reply = self.project_call(json!(["commit", n, op["id"], op["revision"]]))?;
                if reply != true {
                    let generation = id(&reply["generation"])?;
                    ensure!(
                        generation > id(&op["generation"])?
                            && reply == json!({"refused":"stale-generation","id":op["id"],
                                "revision":op["revision"],"generation":generation}),
                        "not confirmed"
                    );
                    return Ok(Some(generation));
                }
            }
            _ => bail!("kind"),
        }
        Ok(None)
    }
}
