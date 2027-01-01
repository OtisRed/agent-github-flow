//! Test-profile native intake for durable issue-status events.
use anyhow::{Context, Result, ensure};
use http_body_util::{BodyExt, Empty, Limited};
use hyper::{
    Method, Request, Response, StatusCode,
    body::{Bytes, Incoming},
    header,
    server::conn::http1,
    service::service_fn,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use ring::hmac;
use serde_json::Value;
use std::{
    collections::HashMap,
    convert::Infallible,
    fs::OpenOptions,
    io::Read,
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    sync::Arc,
    time::Duration,
};
use tokio::{
    net::TcpListener,
    signal::unix::{SignalKind, signal},
    sync::Mutex,
    task::JoinSet,
    time::timeout,
};
use tokio_postgres::Client;

const MAX_BODY: usize = 256 * 1024;
const CONNECTIONS: usize = 32;
const PATH: &str = "/agent-github-flow/webhook";

struct Intake {
    secret: hmac::Key,
    registry: HashMap<i64, i64>,
    database: Mutex<Client>,
}

enum Route {
    Wake(i64, i64),
    Respond(StatusCode),
}

fn positive(value: &Value) -> Option<i64> {
    value.as_i64().filter(|x| *x > 0)
}

fn route(registry: &HashMap<i64, i64>, event: &str, body: &[u8]) -> Route {
    use StatusCode as S;
    match event {
        "ping" | "check_suite" => return Route::Respond(S::NO_CONTENT),
        "installation" | "installation_repositories" => {
            return Route::Respond(S::SERVICE_UNAVAILABLE);
        }
        "issues" | "issue_comment" => (),
        _ => return Route::Respond(S::BAD_REQUEST),
    }
    let Ok(data) = serde_json::from_slice::<Value>(body) else {
        return Route::Respond(S::BAD_REQUEST);
    };
    let (Some(repo), Some(installation)) = (
        positive(&data["repository"]["id"]),
        positive(&data["installation"]["id"]),
    ) else {
        return Route::Respond(S::BAD_REQUEST);
    };
    if !registry.values().any(|id| *id == installation) {
        return Route::Respond(S::FORBIDDEN);
    }
    if registry.get(&repo) != Some(&installation) {
        return Route::Respond(S::NO_CONTENT);
    }
    let action = data["action"].as_str().unwrap_or("");
    if event == "issues"
        && matches!(
            action,
            "assigned"
                | "unassigned"
                | "labeled"
                | "unlabeled"
                | "locked"
                | "unlocked"
                | "milestoned"
                | "demilestoned"
                | "pinned"
                | "unpinned"
                | "typed"
                | "untyped"
        )
    {
        return Route::Respond(S::NO_CONTENT);
    }
    let supported = match event {
        "issues" => matches!(
            action,
            "opened" | "closed" | "reopened" | "edited" | "deleted" | "transferred"
        ),
        _ => matches!(action, "created" | "edited" | "deleted"),
    };
    let Some(number) = positive(&data["issue"]["number"]) else {
        return Route::Respond(S::BAD_REQUEST);
    };
    if !supported {
        return Route::Respond(S::BAD_REQUEST);
    }
    if data["issue"].get("pull_request").is_some() {
        return Route::Respond(S::NO_CONTENT);
    }
    if event == "issue_comment" && positive(&data["comment"]["id"]).is_none() {
        return Route::Respond(S::BAD_REQUEST);
    }
    Route::Wake(repo, number)
}

fn single<'a>(headers: &'a header::HeaderMap, name: &str) -> Option<&'a str> {
    let list = headers.get_all(name);
    let mut fields = list.iter();
    let value = fields.next()?.to_str().ok()?;
    fields.next().is_none().then_some(value)
}

fn read_secret() -> Result<hmac::Key> {
    let path = std::env::var("AGF_TEST_WEBHOOK_KEY_PATH")?;
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    let metadata = file.metadata()?;
    // SAFETY: geteuid takes no arguments and returns a process property.
    ensure!(
        metadata.is_file()
            && metadata.mode() & 0o077 == 0
            && metadata.uid() == unsafe { libc::geteuid() },
        "expected private test key"
    );
    let mut secret = Vec::new();
    file.take(4097).read_to_end(&mut secret)?;
    let trimmed = secret.trim_ascii();
    ensure!((32..=4096).contains(&trimmed.len()), "invalid key length");
    Ok(hmac::Key::new(hmac::HMAC_SHA256, trimmed))
}

async fn connect_intake() -> Result<Client> {
    let client = crate::direct::postgres::connect_test_database().await?;
    client.batch_execute("SET application_name='agf-test-intake'").await?;
    Ok(client)
}
impl Intake {
    async fn wake(&self, repo: i64, issue: i64) -> Result<()> {
        let mut connection = self.database.lock().await;
        if connection.is_closed() {
            *connection = connect_intake().await?;
        }
        let tx = connection.transaction().await?;
        tx.query_one("SELECT agf_direct.enqueue_live($1,$2)", &[&repo, &issue])
            .await?;
        tx.commit().await?;
        Ok(())
    }

    async fn handle(&self, request: Request<Incoming>) -> StatusCode {
        use StatusCode as S;
        if request.uri().path() != PATH
            || request.uri().query().is_some()
            || request.method() != Method::POST
        {
            return S::NOT_FOUND;
        }
        let headers = request.headers();
        let Some(length) = single(headers, "content-length")
            .filter(|v| v.len() <= 10 && v.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|v| v.parse::<usize>().ok())
        else {
            return S::BAD_REQUEST;
        };
        let (Some(signature), Some(event)) = (
            single(headers, "x-hub-signature-256"),
            single(headers, "x-github-event"),
        ) else {
            return S::BAD_REQUEST;
        };
        if headers.contains_key(header::TRANSFER_ENCODING) {
            return S::BAD_REQUEST;
        }
        if !(1..=MAX_BODY).contains(&length) {
            return S::PAYLOAD_TOO_LARGE;
        }
        let Some(tag) = signature.strip_prefix("sha256=").filter(|tag| {
            tag.len() == 64
                && tag
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        }) else {
            return S::BAD_REQUEST;
        };
        let Ok(tag) = hex::decode(tag) else {
            return S::BAD_REQUEST;
        };
        let event = event.to_owned();
        let Ok(Ok(body)) = timeout(
            Duration::from_secs(8),
            Limited::new(request.into_body(), MAX_BODY).collect(),
        )
        .await
        else {
            return S::BAD_REQUEST;
        };
        let body = body.to_bytes();
        if body.len() != length {
            return S::BAD_REQUEST;
        }
        if hmac::verify(&self.secret, &body, &tag).is_err() {
            return S::UNAUTHORIZED;
        }
        match route(&self.registry, &event, &body) {
            Route::Respond(status) => status,
            Route::Wake(repo, issue) => {
                if self.wake(repo, issue).await.is_err() {
                    return S::SERVICE_UNAVAILABLE;
                }
                println!("wake");
                S::ACCEPTED
            }
        }
    }
}

pub async fn serve() -> Result<()> {
    let entries: Vec<(i64, i64)> =
        serde_json::from_str(&std::env::var("AGF_TEST_WEBHOOK_REGISTRY")?)?;
    let registry: HashMap<_, _> = entries
        .iter()
        .map(|(installation, repo)| (*repo, *installation))
        .collect();
    ensure!(
        !registry.is_empty()
            && registry.len() == entries.len()
            && entries
                .iter()
                .all(|(installation, repo)| *installation > 0 && *repo > 0),
        "invalid registry"
    );
    let port = std::env::var("AGF_TEST_WEBHOOK_PORT")?.parse::<u16>()?;
    ensure!(port > 0, "invalid webhook port");
    let intake = Arc::new(Intake {
        secret: read_secret()?,
        registry,
        database: Mutex::new(connect_intake().await?),
    });
    let listener = TcpListener::bind(("127.0.0.1", port))
        .await
        .context("bind webhook")?;
    let mut stop = signal(SignalKind::terminate())?;
    let mut connections = JoinSet::new();
    println!("ready");
    loop {
        tokio::select! {
            biased;
            _ = stop.recv() => break,
            Some(_) = connections.join_next(), if !connections.is_empty() => (),
            incoming = listener.accept(), if connections.len()<CONNECTIONS => {
                let (stream,_)=incoming?;
                let intake=intake.clone();
                connections.spawn(async move {
                    let service=service_fn(move |request| {
                        let intake=intake.clone();
                        async move {
                            let mut response=Response::new(Empty::<Bytes>::new());
                            *response.status_mut()=intake.handle(request).await;
                            Ok::<_,Infallible>(response)
                        }
                    });
                    let _=http1::Builder::new().timer(TokioTimer::new())
                        .header_read_timeout(Duration::from_secs(8)).keep_alive(false)
                        .serve_connection(TokioIo::new(stream),service).await;
                });
            },
        }
    }
    drop(listener);
    while connections.join_next().await.is_some() {}
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn rejects_foreign_and_pull_request_events_before_queue() {
        let registry = HashMap::from([(20, 100)]);
        let mut event = json!({"action":"opened","installation":{"id":100},"repository":{"id":20},"issue":{"number":7}});
        assert!(matches!(
            route(&registry, "issues", &event.to_string().into_bytes()),
            Route::Wake(20, 7)
        ));
        event["issue"]["pull_request"] = json!({});
        assert!(matches!(
            route(&registry, "issues", &event.to_string().into_bytes()),
            Route::Respond(StatusCode::NO_CONTENT)
        ));
        event["installation"]["id"] = json!(101);
        assert!(matches!(
            route(&registry, "issues", &event.to_string().into_bytes()),
            Route::Respond(StatusCode::FORBIDDEN)
        ));
    }
}
