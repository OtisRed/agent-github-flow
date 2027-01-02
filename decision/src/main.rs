use anyhow::{Context, Result, bail, ensure};
use regex::Regex;
use serde_json::{Value as V, json};
use sha2::{Digest, Sha256};
use std::{collections::HashSet, io::Read};
mod bridge;
#[cfg(target_os = "linux")]
mod direct;
#[cfg(all(target_os = "linux", feature = "rust-ingress"))]
mod ingress;
mod policy;
mod project_read;
#[cfg(target_os = "linux")]
mod worker;
fn s(x: &V) -> &str {
    x.as_str().unwrap_or("")
}
fn id(x: &V) -> Result<i64> {
    x.as_i64().filter(|i| *i > 0).context("invalid ID")
}
fn list(x: &V) -> Result<&Vec<V>> {
    x.as_array().context("expected array")
}
fn date(x: &V) -> Result<i64> {
    Ok(chrono::DateTime::parse_from_rfc3339(s(x))?.timestamp_micros())
}
fn block(r: &str) -> V {
    json!({"kind":"blocked","reason":r})
}
fn re(p: &str) -> Regex {
    Regex::new(p).expect("constant regex")
}

fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    #[cfg(all(target_os = "linux", feature = "rust-ingress"))]
    if args == ["issue-ingress-v1"] {
        return tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()?
            .block_on(ingress::serve())
            .map_err(|_| anyhow::anyhow!("test webhook service stopped"));
    }
    #[cfg(target_os = "linux")]
    if args == ["issue-direct-v16"] {
        return direct::serve().map_err(|_| anyhow::anyhow!("direct worker stopped"));
    }
    #[cfg(target_os = "linux")]
    if args == ["issue-worker-v12"] {
        return worker::serve(std::io::stdin().lock(), std::io::stdout().lock())
            .map_err(|_| anyhow::anyhow!("worker stopped"));
    }
    if args == ["project-card-broker-v1"] || args == ["project-card-broker-v2"] {
        return project_read::read_broker(
            std::io::stdin().lock(),
            std::io::stdout().lock(),
            args == ["project-card-broker-v2"],
        )
            .map_err(|_| anyhow::anyhow!("Project broker read rejected"));
    }
    if args == ["project-card-replay-v1"] {
        let result = project_read::replay(std::io::stdin().lock())
            .map_err(|_| anyhow::anyhow!("Project inventory rejected"))?;
        println!("{result}");
        return Ok(());
    }
    ensure!(
        args.first().map(String::as_str) == Some("issue-decision-v1"),
        "command"
    );
    println!("{}", bridge::run(&args[1..])?);
    Ok(())
}
