//! Read-only selection of one active card from a complete Projects inventory.
use crate::{id, list, s};
use anyhow::{Context, Result, bail, ensure};
use regex::Regex;
use serde::de::{self, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Deserializer};
use serde_json::{Map, Value as V, json};
use std::collections::HashSet;
use std::fmt;
use std::io::{BufRead, BufReader, Read, Write};
use std::sync::LazyLock;
use url::Url;

const LIMIT: u64 = 16_000_000;
const PAGE_LIMIT: usize = 1_000;
const ROW_LIMIT: usize = 100;
const ORIGIN: &str = "https://api.github.com";

static LINK: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r#"^<([^>]+)>;\s*rel="([^"]+)"\s*(,|$)"#).unwrap());

fn node(value: &V) -> Result<&str> {
    let value = s(value);
    ensure!(
        !value.is_empty()
            && value.chars().count() <= 256
            && value
                .chars()
                .all(|c| !c.is_whitespace() && c > '\u{1f}' && c != '\u{7f}'),
        "invalid node"
    );
    Ok(value)
}

fn component(value: &V, len: usize, repo: bool) -> Result<&str> {
    let value = s(value);
    ensure!(
        !value.is_empty()
            && value.len() <= len
            && !matches!(value, "." | "..")
            && value.bytes().all(|c| {
                c.is_ascii_alphanumeric() || c == b'-' || (repo && matches!(c, b'_' | b'.'))
            }),
        "invalid repository or project owner"
    );
    Ok(value)
}

fn next_cursor(link: &str, path: &str, number: i64) -> Result<Option<String>> {
    let mut remaining = link.trim();
    let mut cursor = None;
    while !remaining.is_empty() {
        let captures = LINK.captures(remaining).context("invalid Project link")?;
        if &captures[2] == "next" {
            let href = &captures[1];
            let relative = href
                .strip_prefix(ORIGIN)
                .filter(|p| p.starts_with('/'))
                .context("Project origin")?;
            let raw_path = relative
                .split(['?', '#'])
                .next()
                .context("missing Project path")?;
            let parsed = Url::parse(href).context("invalid Project URL")?;
            let canonical = raw_path.strip_prefix("/user/").is_some_and(|tail| {
                tail.split_once('/').is_some_and(|(owner, rest)| {
                    !owner.is_empty()
                        && owner.bytes().all(|b| b.is_ascii_digit())
                        && rest == format!("projectsV2/{number}/items")
                })
            });
            ensure!(
                cursor.is_none() && (raw_path == path || canonical) && parsed.fragment().is_none(),
                "invalid Project next link"
            );
            let mut values = parsed.query_pairs().filter(|(k, _)| k == "after");
            let (_, value) = values.next().context("missing Project cursor")?;
            ensure!(
                values.next().is_none() && !value.is_empty() && value.chars().count() <= 2048,
                "invalid Project cursor"
            );
            cursor = Some(value.into_owned());
        }
        remaining = remaining[captures[0].len()..].trim_start();
        ensure!(
            &captures[3] != "," || remaining.starts_with('<'),
            "invalid next Link value"
        );
    }
    Ok(cursor)
}

fn select_inventory(
    input: &V,
    mut fetch: impl FnMut(&V) -> Result<(V, String)>,
) -> Result<V> {
    let owner = component(&input["owner"], 39, false)?;
    let repository = component(&input["repository"], 100, true)?;
    let project_owner = component(&input["project_owner"], 39, false)?;
    let project_number = id(&input["project_number"])?;
    let issue_number = id(&input["issue_number"])?;
    let issue_node = node(&input["issue_node"])?;
    let path = format!("/users/{project_owner}/projectsV2/{project_number}/items");
    let repository_url = format!("{ORIGIN}/repos/{owner}/{repository}");
    let mut expected = V::Null;
    let mut cursors = HashSet::new();
    let mut matched = None;
    for _ in 0..PAGE_LIMIT {
        let (body, link) = fetch(&expected)?;
        let rows = list(&body)?;
        ensure!(rows.len() <= ROW_LIMIT, "Project page size");
        ensure!(
            rows.len() < ROW_LIMIT || !link.is_empty(),
            "missing Project links"
        );
        for row in rows {
            let row_node = node(&row["node_id"])?;
            let archived = row.get("archived_at").context("missing archive state")?;
            match s(&row["content_type"]) {
                "PullRequest" | "DraftIssue" => {}
                "Issue" => {
                    let content = &row["content"];
                    if node(&content["node_id"])? != issue_node {
                        continue;
                    }
                    ensure!(archived.is_null(), "Project card is archived");
                    ensure!(matched.is_none(), "ambiguous Project card");
                    ensure!(
                        id(&content["number"])? == issue_number
                            && s(&content["repository_url"]).eq_ignore_ascii_case(&repository_url),
                        "Project issue identity mismatch"
                    );
                    let numeric = id(&row["id"])?;
                    let project_url = row["project_url"].as_str().filter(|url| !url.is_empty() && url.len() <= 2048)
                        .context("invalid Project URL")?;
                    matched = Some(json!({
                        "kind": "active", "id": numeric, "node_id": row_node,
                        "project_url": project_url
                    }));
                }
                _ => bail!("invalid Project item type"),
            }
        }
        match next_cursor(&link, &path, project_number)? {
            Some(cursor) => {
                ensure!(cursors.insert(cursor.clone()), "repeated Project cursor");
                expected = V::String(cursor);
            }
            None => {
                return Ok(matched.unwrap_or_else(|| json!({"kind":"needs-archive-lookup"})));
            }
        }
    }
    bail!("incomplete Project inventory")
}

fn read_inventory(input: &V) -> Result<V> {
    let mut pages = list(&input["pages"])?.iter();
    let result = select_inventory(input, |after| {
        let page = pages.next().context("missing Project page")?;
        ensure!(page.get("after") == Some(after), "unexpected Project cursor");
        Ok((page["body"].clone(), page["link"].as_str().context("invalid Project link")?.to_owned()))
    })?;
    ensure!(pages.next().is_none(), "pages after end of Project inventory");
    Ok(result)
}

fn read_frame(input: &mut impl Read, limit: usize) -> Result<Vec<u8>> {
    let mut header = [0; 4];
    input.read_exact(&mut header)?;
    let len = u32::from_be_bytes(header) as usize;
    ensure!(len <= limit, "Project frame size");
    let mut data = vec![0; len];
    input.read_exact(&mut data)?;
    Ok(data)
}

fn send_control(out: &mut impl Write, value: V) -> Result<()> {
    let encoded = serde_json::to_vec(&value)?;
    ensure!(encoded.len() <= 8192, "Project control frame size");
    out.write_all(&(encoded.len() as u32).to_be_bytes())?;
    out.write_all(&encoded)?;
    out.flush()?;
    Ok(())
}

pub(super) fn read_broker(input: impl Read, mut output: impl Write, persistent: bool) -> Result<()> {
    let mut input = BufReader::new(input);
    if !persistent {
        return broker_turn(&mut input, &mut output);
    }
    while !input.fill_buf()?.is_empty() {
        broker_turn(&mut input, &mut output)?;
    }
    Ok(())
}

fn broker_turn(input: &mut impl Read, output: &mut impl Write) -> Result<()> {
    let request = read_frame(input, 8192)?;
    let StrictJson(request) = serde_json::from_slice(&request)?;
    let mut remaining = LIMIT as usize;
    let result = select_inventory(&request, |after| {
        send_control(output, json!({"after":after}))?;
        let link = String::from_utf8(read_frame(input, 131072)?)?;
        let raw = read_frame(input, 8_000_000.min(remaining))?;
        remaining -= raw.len();
        let StrictJson(body) = serde_json::from_slice(&raw)?;
        Ok((body, link))
    })?;
    send_control(output, json!({"result":result}))
}

// Projects responses must not let one JSON member shadow another.
struct StrictJson(V);

impl<'de> Deserialize<'de> for StrictJson {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct JsonVisitor;

        impl<'de> Visitor<'de> for JsonVisitor {
            type Value = StrictJson;

            fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str("JSON without duplicate keys")
            }

            fn visit_bool<E: de::Error>(self, value: bool) -> Result<Self::Value, E> {
                Ok(StrictJson(value.into()))
            }

            fn visit_i64<E: de::Error>(self, value: i64) -> Result<Self::Value, E> {
                Ok(StrictJson(value.into()))
            }

            fn visit_u64<E: de::Error>(self, value: u64) -> Result<Self::Value, E> {
                Ok(StrictJson(value.into()))
            }

            fn visit_f64<E: de::Error>(self, value: f64) -> Result<Self::Value, E> {
                Ok(StrictJson(
                    serde_json::Number::from_f64(value)
                        .map(V::Number)
                        .ok_or_else(|| E::custom("invalid number"))?,
                ))
            }

            fn visit_str<E: de::Error>(self, value: &str) -> Result<Self::Value, E> {
                Ok(StrictJson(value.into()))
            }

            fn visit_unit<E: de::Error>(self) -> Result<Self::Value, E> {
                Ok(StrictJson(V::Null))
            }

            fn visit_seq<A: SeqAccess<'de>>(self, mut input: A) -> Result<Self::Value, A::Error> {
                let mut values = Vec::new();
                while let Some(StrictJson(value)) = input.next_element()? {
                    values.push(value);
                }
                Ok(StrictJson(V::Array(values)))
            }

            fn visit_map<A: MapAccess<'de>>(self, mut input: A) -> Result<Self::Value, A::Error> {
                let mut object = Map::new();
                while let Some((key, StrictJson(value))) = input.next_entry()? {
                    if object.insert(key, value).is_some() {
                        return Err(de::Error::custom("duplicate JSON key"));
                    }
                }
                Ok(StrictJson(V::Object(object)))
            }
        }

        deserializer.deserialize_any(JsonVisitor)
    }
}

pub(super) fn replay(input: impl Read) -> Result<V> {
    let mut bytes = Vec::new();
    input.take(LIMIT + 1).read_to_end(&mut bytes)?;
    ensure!(bytes.len() as u64 <= LIMIT, "Project input limit");
    let StrictJson(input) =
        serde_json::from_slice(&bytes).map_err(|_| anyhow::anyhow!("invalid Project input"))?;
    read_inventory(&input)
}

#[cfg(test)]
mod tests {
    use super::*;
    const NEXT: &str = "<https://api.github.com/user/7/projectsV2/3/items?after=abc>; rel=\"next\"";

    fn item(issue: &str) -> V {
        json!({"id":11,"node_id":"card","archived_at":null,"content_type":"Issue",
               "project_url":"https://api.github.com/user/7/projectsV2/3",
               "content":{"node_id":issue,"number":20,"repository_url":"https://api.github.com/repos/owner/repo"}})
    }

    fn inventory(pages: V) -> V {
        json!({"owner":"Owner","repository":"Repo","project_owner":"Owner","project_number":3,
               "issue_number":20,"issue_node":"issue","pages":pages})
    }

    #[test]
    fn selects_only_the_requested_active_card_from_complete_pages() {
        let case = inventory(json!([
            {"after": null, "body": [item("other")], "link": NEXT},
            {"after": "abc", "body": [item("issue")], "link": ""}
        ]));
        let result = replay(case.to_string().as_bytes()).unwrap();
        assert_eq!(
            result,
            json!({"kind":"active","id":11,"node_id":"card",
            "project_url":"https://api.github.com/user/7/projectsV2/3"})
        );
    }

    #[test]
    fn requires_archive_lookup_after_a_complete_miss() {
        let case = inventory(json!([{"after":null,"body":[item("other")],"link":""}]));
        assert_eq!(
            read_inventory(&case).unwrap(),
            json!({"kind":"needs-archive-lookup"})
        );
    }

    #[test]
    fn rejects_duplicates_and_archived_or_foreign_matches() {
        let archive = {
            let mut value = item("issue");
            value["archived_at"] = json!("2027-01-01T10:00:00Z");
            value
        };
        let foreign = {
            let mut value = item("issue");
            value["content"]["repository_url"] = json!("https://api.github.com/repos/else/repo");
            value
        };
        for body in [
            json!([item("issue"), item("issue")]),
            json!([archive]),
            json!([foreign]),
        ] {
            let case = inventory(json!([{"after":null,"body":body,"link":""}]));
            assert!(read_inventory(&case).is_err());
        }
    }

    #[test]
    fn rejects_unexpected_origins_projects_repeated_cursors_and_partial_lists() {
        let invalid = [
            NEXT.replace("api.github.com/", "api.github.com.example.test/"),
            NEXT.replace("/3/items", "/4/items"),
            NEXT.replace("/3/items", "/4/../3/items"),
            NEXT.replace("/3/items", "/4/%2e%2e/3/items"),
            NEXT.replace("after=abc", "after=abc&after=other"),
        ];
        for link in invalid {
            assert!(next_cursor(&link, "/users/Owner/projectsV2/3/items", 3).is_err());
        }
        for pages in [
            json!([{"after":null,"body":[item("issue")],"link":NEXT}]),
            json!([{"after":null,"body":[],"link":NEXT},{"after":"wrong","body":[],"link":""}]),
            json!([{"after":null,"body":[],"link":NEXT},{"after":"abc","body":[],"link":NEXT},
                   {"after":"abc","body":[],"link":""}]),
            json!([{"after":null,"body":[],"link":""},{"after":null,"body":[],"link":""}]),
        ] {
            assert!(read_inventory(&inventory(pages)).is_err());
        }
    }

    #[test]
    fn rejects_duplicate_nested_keys_in_raw_response() {
        let case = inventory(json!([{"after":null,"body":[item("issue")],"link":""}]));
        let raw = case
            .to_string()
            .replace(r#""number":20"#, r#""number":99,"number":20"#);
        assert!(replay(raw.as_bytes()).is_err());
    }

    #[test]
    fn rejects_entire_inventory_when_any_issue_identity_is_malformed() {
        let mut bad = item("other");
        bad["content"]["node_id"] = V::Null;
        let case = inventory(json!([{"after":null,"body":[item("issue"),bad],"link":""}]));
        assert!(read_inventory(&case).is_err());
    }
}
