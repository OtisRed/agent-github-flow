//! One synchronous turn at a time. No paths, HTTP client, secrets or independent writer.
use super::*;
use std::io::Write;
const LIMIT: usize = 131_072;

struct Channel<R, W> {
    input: R,
    output: W,
    nonce: String,
    seq: u8,
}
impl<R: Read, W: Write> Channel<R, W> {
    fn receive(&mut self) -> Result<V> {
        let mut size = [0; 4];
        self.input.read_exact(&mut size)?;
        let n = u32::from_be_bytes(size) as usize;
        ensure!((1..=LIMIT).contains(&n) && self.seq < 14, "bounds");
        let mut buf = vec![0; n];
        self.input.read_exact(&mut buf)?;
        let mut frame: V = serde_json::from_slice(&buf)?;
        ensure!(list(&frame)?.len() == 3 && frame[1] == self.seq, "sequence");
        if self.seq == 0 {
            let key = s(&frame[0]);
            ensure!(
                key.len() == 32 && key.bytes().all(|b| b.is_ascii_hexdigit()) && key != self.nonce,
                "turn"
            );
            self.nonce = key.to_owned();
        }
        ensure!(frame[0] == self.nonce, "identity");
        Ok(frame[2].take())
    }
    fn send(&mut self, op: &str, value: V) -> Result<()> {
        let b = serde_json::to_vec(&json!([self.nonce, self.seq, op, value]))?;
        ensure!(b.len() <= 1024, "reply");
        self.output.write_all(&(b.len() as u32).to_be_bytes())?;
        self.output.write_all(&b)?;
        self.output.flush()?;
        self.seq += 1;
        Ok(())
    }
    fn ask(&mut self, op: &str, value: V) -> Result<V> {
        self.send(op, value)?;
        self.receive()
    }
    fn end(&mut self, op: &str) -> Result<()> {
        self.send(op, V::Null)
    }
    fn ack(&mut self, op: &str) -> Result<bool> {
        self.ask(op, V::Null)?.as_bool().context("receipt")
    }
    fn turn(&mut self) -> Result<()> {
        self.seq = 0;
        let start = self.receive()?;
        if start.is_object() {
            return self.reconcile(&start);
        }
        let [bg, settle, recover, pr, prior] = list(&start)?.as_slice() else {
            bail!("start")
        };
        ensure!(list(&start)?.iter().all(V::is_boolean), "flags");
        let method = if settle == true && recover == false {
            "background"
        } else {
            "read"
        };
        let mut snap = self.ask(method, V::Null)?;
        if recover == true {
            if snap != "observed" {
                return self.end("hold");
            }
            snap = self.ask("resolve", V::Null)?;
        }
        if snap == "missing" {
            return self.end(if prior == true || recover == true {
                "missing-existing"
            } else {
                "await-card"
            });
        }
        if snap == "archived-closed" {
            return self.end("close-archive");
        }
        if snap == "archived-open" {
            return self.archive();
        }
        if snap == "archive-conflict" {
            return self.end("hold");
        }
        let d = bridge::projected(&snap)?;
        if d["kind"] == "blocked" {
            return self.send("block", d);
        }
        let matched = snap[3] == d["status"];
        let settled = settle == true && recover == false && snap[2] == "CLOSED" && matched;
        if !self
            .ask("policy", d.clone())?
            .as_bool()
            .context("decision proof")?
        {
            return self.end("rescan");
        }
        if pr == true && !self.ack("handoff")? {
            return self.end("handoff-end");
        }
        if d["kind"] == "no-change" || settled {
            return self.end("settled");
        }
        let checkpoint = bg == true && recover == false && matched;
        self.project(matched, checkpoint)
    }
    // Only evidence requests and terminal decisions; never a write command.
    fn reconcile(&mut self, op: &V) -> Result<()> {
        let key = s(&op["id"]);
        let kind = s(&op["kind"]);
        let phase = s(&op["phase"]);
        let attempts = id(&op["attempt"])?;
        let generation = id(&op["generation"])?;
        let live = id(&op["live"])?;
        let manual = op["manual"].as_bool().context("mode")?;
        ensure!(
            digest_key(key) && live >= generation && attempts <= 3,
            "operation"
        );
        ensure!(
            matches!(phase, "prepared" | "sent") && digest_key(s(&op["effect"])),
            "phase"
        );
        let read = match kind {
            "status" => "observe-status",
            "handoff" => "observe-handoff",
            "archive" => "observe-archive",
            _ => bail!("effect"),
        };
        let first = self.ask(read, json!(key))?;
        let same = first.is_array() && self.ask("observe-again", json!(key))? == first;
        if same && first[0] == op["effect"] && digest_key(s(&first[1])) {
            return self.end(if generation == live {
                "observed"
            } else {
                "observed-newer"
            });
        }
        // A prepared intent cannot have crossed the durable dispatch boundary.
        // Replan only on positive proof of the unchanged precondition, or
        // discard a superseded *unsent* generation. Never resend here.
        if same && phase == "prepared" && digest_key(s(&first[1])) {
            if live > generation {
                return self.end("superseded");
            }
            if first[1] == op["before"] && op["replans"] == 0 {
                return self.end("replan");
            }
        }
        if manual || attempts == 3 {
            return self.end("review");
        }
        self.send("backoff", json!(if attempts == 1 { 120 } else { 300 }))
    }
    fn project(&mut self, matched: bool, checkpoint: bool) -> Result<()> {
        if !self.ack(if checkpoint { "checkpoint" } else { "verify" })? {
            return self.end("rescan");
        }
        if !matched {
            if !self.ack("reserve")? {
                return self.end("rescan");
            }
            if !self.ack("write")? || !self.ack("confirm")? {
                return self.end("uncertain");
            }
            if !self.ack("commit")? {
                return self.end("uncertain");
            }
        }
        self.end("complete")
    }
    fn archive(&mut self) -> Result<()> {
        if !self.ack("verify-archive")? || !self.ack("reserve-archive")? {
            return self.end("rescan");
        }
        if !self.ack("unarchive")? || !self.ack("confirm-archive")? {
            return self.end("uncertain");
        }
        self.end("archive-complete")
    }
}
fn digest_key(x: &str) -> bool {
    x.len() == 64 && x.bytes().all(|b| b.is_ascii_hexdigit())
}
pub(super) fn serve(input: impl Read, output: impl Write) -> Result<()> {
    let mut channel = Channel {
        input,
        output,
        seq: 0,
        nonce: String::new(),
    };
    loop {
        channel.turn()?
    }
}
#[cfg(test)]
#[path = "worker_tests.rs"]
mod tests;
