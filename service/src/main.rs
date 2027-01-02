//! Runs one task: hands it to the agent, controls model and internet requests, moves the files.
//! Usage: service <vm-guid> <settings.json> <rules.json> <api-key.txt> <agent.py> <task folder>
//! To only check a rules file: service <rules.json>
//! OPENCOMA_JSON=1: output and questions are JSON lines for the UI (see log.rs, approval.rs).
mod approval;
mod files;
mod hv;
mod key;
mod log;
mod model;
mod net;
mod rules;

use log::{Log, clean, console, event, is_json, last_event, shorten};
use serde_json::{Value, json};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Sender, channel};
use std::sync::{Arc, Mutex};

const PORT: u32 = 5001; // must match start.py and agent.py in the VM
const MAX_LINE: u64 = 4 << 20;
const MAX_CONNECTIONS: usize = 128;

struct Task {
    text: String,
    agent: String,
    dir: PathBuf,
    output_bytes: u64,
    model: Mutex<model::Model>,
    log: Log,
    approvals: approval::Approvals,
    done: Sender<(i32, String)>,
}

impl Task {
    fn handle(&self, vm: &TcpStream) -> io::Result<()> {
        let invalid = |m: &str| io::Error::new(io::ErrorKind::InvalidData, m.to_string());
        let mut reader = BufReader::new(vm);
        let mut line = Vec::new();
        (&mut reader).take(MAX_LINE).read_until(b'\n', &mut line)?;
        if line.last() != Some(&b'\n') {
            return Err(invalid("the message is incomplete or too large"));
        }
        let message: Value = serde_json::from_slice(&line)?;
        let mut writer = vm;
        let reply = match message["type"].as_str().unwrap_or_default() {
            "net" => return net::handle(reader, vm, &self.approvals, &self.log),
            "input" => return files::send(&self.dir.join("input"), vm),
            "get_task" => json!({"task": self.text, "agent": self.agent}),
            "log" => {
                self.log.write(&shorten(message["text"].as_str().unwrap_or_default(), 2000));
                json!({"received": true})
            }
            "model" => {
                let mut model = self.model.lock().unwrap();
                let reply = model.call(&message, &self.log);
                event(json!({"event": "status", "steps": model.steps, "cost": model.cost}));
                reply
            }
            "permission" => self.approvals.request(message["site"].as_str().unwrap_or_default(), &self.log),
            "output" => {
                let skipped = files::receive(&self.dir.join("output"), &message["files"], &mut reader, self.output_bytes)?;
                json!({"received": true, "skipped": skipped})
            }
            "done" => {
                let code = message["code"].as_i64().filter(|c| [0, 5, 6, 8].contains(c)).ok_or_else(|| invalid("invalid code"))?;
                let code = if code == 6 && !self.approvals.unanswered.load(Ordering::SeqCst) { 5 } else { code };
                writeln!(writer, "{}", json!({"received": true}))?;
                let _ = self.done.send((code as i32, clean(message["result"].as_str().unwrap_or_default())));
                return Ok(());
            }
            _ => return Err(invalid("unknown message type")),
        };
        writeln!(writer, "{reply}")
    }
}

fn run() -> Result<i32, String> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let read = |path: &str| std::fs::read_to_string(path).map(|t| t.trim_start_matches('\u{feff}').to_string()).map_err(|e| format!("{path}: {e}"));
    let read_rules = |path: &str| rules::Rules::parse(&read(path)?).map_err(|e| format!("{path} is invalid: {e}"));
    if let [rules] = args.as_slice() {
        read_rules(rules)?;
        return Ok(0);
    }
    let [vm, settings, rules_path, key, agent, dir] = args.as_slice() else {
        return Err("Usage: service <vm-guid> <settings.json> <rules.json> <api-key.txt> <agent.py> <task folder>".into());
    };
    let vm = hv::guid(vm).ok_or("The VM id is invalid")?;
    let rules = read_rules(rules_path)?;
    let settings = model::Settings::parse(&serde_json::from_str(&read(settings)?).map_err(|e| format!("settings.json: {e}"))?, &rules.limits)?;
    let dir = PathBuf::from(dir);
    let (time, output_bytes) = (settings.time, settings.output_bytes);
    let key = key::read(key).map_err(|e| e.to_string())?;
    let (done, wait) = channel();
    let mut approvals = approval::Approvals::new(rules_path.into(), rules, approval::keyboard(is_json().then(|| done.clone())));
    approvals.json = is_json();
    let task = Arc::new(Task {
        text: read(&dir.join("task.txt").to_string_lossy())?,
        agent: read(agent)?,
        log: Log::open(&dir).map_err(|e| e.to_string())?,
        model: Mutex::new(model::Model::new(settings, key)),
        approvals,
        dir: dir.clone(),
        output_bytes,
        done,
    });
    let listener = hv::Listener::open(vm, PORT).map_err(|e| format!("Could not listen for the VM: {e}"))?;
    event(json!({"event": "ready"}));
    console("Listening.");

    let shared = task.clone();
    std::thread::spawn(move || {
        let open = Arc::new(AtomicUsize::new(0));
        loop {
            let connection = match listener.accept() {
                Ok(c) => c,
                Err(e) => {
                    shared.log.write(&format!("! Could not accept a connection: {e}"));
                    std::thread::sleep(std::time::Duration::from_secs(1));
                    continue;
                }
            };
            if open.fetch_add(1, Ordering::SeqCst) >= MAX_CONNECTIONS {
                open.fetch_sub(1, Ordering::SeqCst);
                continue; // the connection is closed here
            }
            let (task, open) = (shared.clone(), open.clone());
            std::thread::spawn(move || {
                if let Err(e) = task.handle(&connection) {
                    // The other side closing the connection is normal, an invalid message is not.
                    if e.kind() == io::ErrorKind::InvalidData {
                        task.log.write(&format!("! Message rejected: {e}"));
                    }
                }
                drop(connection);
                open.fetch_sub(1, Ordering::SeqCst);
            });
        }
    });

    let (code, result) = wait.recv_timeout(time).unwrap_or_else(|_| {
        task.log.write("! The time limit was reached.");
        (7, "The time limit was reached.".into())
    });
    // A model call may still be running when the time is up; do not wait for the lock.
    let (code, steps, cost) = match task.model.try_lock() {
        Ok(m) => (if m.limit_reached && code != 9 { 7 } else { code }, Some(m.steps), Some(m.cost)),
        Err(_) => (code, None, None),
    };
    let usage = match (steps, cost) {
        (Some(s), Some(c)) => format!("steps: {s} | cost: ${c:.4}"),
        _ => "steps and cost unknown (a call was still running)".into(),
    };
    let summary = format!("{result}\n\nExit code: {code} | {usage}");
    std::fs::write(dir.join("result.txt"), &summary).map_err(|e| e.to_string())?;
    console(format_args!("\n--- Result ---\n{summary}"));
    last_event(json!({"event": "done", "code": code, "result": result, "steps": steps, "cost": cost}));
    Ok(code)
}

fn main() {
    std::process::exit(run().unwrap_or_else(|e| {
        if is_json() {
            last_event(json!({"event": "error", "text": e}));
        } else {
            eprintln!("ERROR: {e}");
        }
        1
    }))
}
