use anyhow::{Context, Result, bail, ensure};
use regex::Regex;
use serde_json::{Value as V, json};
use sha2::{Digest, Sha256};
use std::{collections::HashSet, io::Read};
mod bridge;
mod policy;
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
    ensure!(args.first().map(String::as_str) == Some("issue-decision-v1"), "command");
    println!("{}", bridge::run(&args[1..])?);
    Ok(())
}
