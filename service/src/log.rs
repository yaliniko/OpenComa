//! Records written to the screen and the task folder. This is the only place that writes to stdout.
//!
//! With OPENCOMA_JSON=1, stdout carries only JSON events, one per line. The UI recognizes questions only from
//! these events; text written by the VM stays inside an event and cannot pass for a question.
use serde_json::{Value, json};
use std::collections::HashSet;
use std::fmt::Display;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::Path;
use std::sync::{LazyLock, Mutex};
use std::time::Instant;

pub fn is_json() -> bool {
    static JSON: LazyLock<bool> = LazyLock::new(|| std::env::var_os("OPENCOMA_JSON").is_some_and(|v| v == "1"));
    *JSON
}

/// Used instead of println!: does not panic when the reader is gone.
fn print(line: impl Display) {
    let _ = writeln!(io::stdout().lock(), "{line}");
}

/// Written only in JSON mode.
pub fn event(v: Value) {
    if is_json() {
        print(v);
    }
}

/// Shown only on the console.
pub fn console(text: impl Display) {
    if !is_json() {
        print(text);
    }
}

/// The last line: stdout stays locked so no other thread can write after it.
pub fn last_event(v: Value) {
    event(v);
    std::mem::forget(io::stdout().lock());
}

pub struct Log {
    main: Mutex<File>,
    net: Mutex<File>,
    started: Instant,
    shown: Mutex<HashSet<String>>,
}

/// Drops control characters so text from the VM cannot drive the terminal.
pub fn clean(text: &str) -> String {
    text.chars().filter(|c| matches!(c, '\n' | '\t') || !c.is_control()).collect()
}

pub fn shorten(text: &str, length: usize) -> String {
    let cleaned = clean(text);
    match cleaned.char_indices().nth(length) {
        Some((i, _)) => format!("{} ...", &cleaned[..i]),
        None => cleaned,
    }
}

impl Log {
    pub fn open(dir: &Path) -> io::Result<Self> {
        let file = |name| OpenOptions::new().create(true).append(true).open(dir.join(name)).map(Mutex::new);
        Ok(Log { main: file("log.txt")?, net: file("network.txt")?, started: Instant::now(), shown: Mutex::default() })
    }

    pub fn write(&self, line: &str) {
        event(json!({"event": "log", "text": line}));
        console(line);
        let _ = writeln!(self.main.lock().unwrap(), "[{:.1}s] {line}", self.started.elapsed().as_secs_f32());
    }

    /// Network decisions are very frequent, so only the refusals reach the screen, and each only once.
    pub fn net(&self, line: &str) {
        let mut shown = self.shown.lock().unwrap();
        if !line.starts_with("allow") && shown.len() < 200 && shown.insert(line.into()) {
            event(json!({"event": "net", "text": line}));
            console(format_args!("! network: {line}"));
        }
        drop(shown);
        let _ = writeln!(self.net.lock().unwrap(), "[{:.1}s] {line}", self.started.elapsed().as_secs_f32());
    }
}
