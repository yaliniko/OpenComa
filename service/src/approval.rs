//! Asks the user about sites whose rule is "ask" and keeps the permissions given.
use crate::log::{Log, console, event};
use crate::net;
use crate::rules::{self, Decision, Rules};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::BufRead;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
use std::sync::{Mutex, RwLock};
use std::time::Instant;

/// A compromised VM must not be able to flood the user with questions.
const MAX_QUESTIONS: usize = 20;

#[derive(Clone, Copy, PartialEq)]
enum Answer {
    Once,
    Task,
    Deny,
    None,
}

pub struct Approvals {
    path: PathBuf,
    rules: RwLock<Rules>,
    answers: Mutex<HashMap<String, Answer>>,
    /// The lock also makes sure that only one question is asked at a time.
    keyboard: Mutex<(Receiver<String>, usize)>,
    /// Code 6 is valid only if the user really did not answer.
    pub unanswered: AtomicBool,
    /// Questions go out as events, answers come back as JSON lines with the question id.
    pub json: bool,
}

/// Turns a JSON answer into its number on the console. None if it does not belong to the open question.
fn json_answer(line: &str, id: usize) -> Option<&'static str> {
    let v: Value = serde_json::from_str(line).ok()?;
    if v["id"].as_u64() != Some(id as u64) {
        return None;
    }
    match v["answer"].as_str()? {
        "once" => Some("1"),
        "task" => Some("2"),
        "always" => Some("3"),
        "deny" => Some("0"),
        _ => None,
    }
}

/// Reads the keyboard on its own thread, so nothing waits for a read when a question times out.
/// With `cancel` (JSON mode), a cancel line or the end of the input (the UI died) ends the task with code 9.
pub fn keyboard(cancel: Option<Sender<(i32, String)>>) -> Receiver<String> {
    let (send, receive) = channel();
    std::thread::spawn(move || {
        let mut input = std::io::stdin().lock();
        let mut line = Vec::new();
        while input.read_until(b'\n', &mut line).is_ok_and(|n| n > 0) {
            let text = String::from_utf8_lossy(&line).trim().to_string();
            if cancel.is_some() && serde_json::from_str::<Value>(&text).is_ok_and(|v| v["cancel"] == true) {
                break;
            }
            if send.send(text).is_err() {
                break;
            }
            line.clear();
        }
        if let Some(cancel) = cancel {
            let _ = cancel.send((9, "The task was cancelled.".into()));
            // If `send` were dropped, an open question would end as "no answer".
            loop {
                std::thread::park();
            }
        }
    });
    receive
}

impl Approvals {
    pub fn new(path: PathBuf, rules: Rules, keyboard: Receiver<String>) -> Self {
        Approvals { path, rules: RwLock::new(rules), answers: Mutex::default(), keyboard: Mutex::new((keyboard, 0)), unanswered: AtomicBool::new(false), json: false }
    }

    /// The decision for a connection and its reason. A "once" permission is used up here.
    pub fn decide(&self, name: &str) -> (Decision, String) {
        let rules = self.rules.read().unwrap();
        let (decision, id) = rules.decide(name);
        if decision == Decision::Ask {
            let mut answers = self.answers.lock().unwrap();
            match answers.get(name) {
                Some(Answer::Task) => return (Decision::Allow, "approval: this task".into()),
                Some(Answer::Once) => {
                    answers.remove(name);
                    return (Decision::Allow, "approval: once".into());
                }
                _ => {}
            }
        }
        (decision, id.unwrap_or("default").into())
    }

    /// The agent's permission request. The service writes the question; only a validated domain name is taken from the agent.
    pub fn request(&self, site: &str, log: &Log) -> Value {
        let reply = |decision: &str, explanation: &str| json!({"decision": decision, "explanation": explanation});
        let Some(name) = net::normalize(site).filter(|n| n.contains('.')) else {
            return reply("deny", "Not a valid domain name. Example: site.com");
        };
        if name.parse().is_ok_and(|ip| !net::is_public(ip)) {
            return reply("deny", "Home network and host addresses are always forbidden.");
        }
        let mut keyboard = self.keyboard.lock().unwrap();
        let (decision, has_rule) = {
            let r = self.rules.read().unwrap();
            let (decision, id) = r.decide(&name);
            (decision, id.is_some())
        };
        match decision {
            Decision::Allow => return reply("allow", "This site is already allowed."),
            Decision::Deny => return reply("deny", "The rules deny this site, permission cannot be requested."),
            Decision::Ask => {}
        }
        let previous = self.answers.lock().unwrap().get(&name).copied();
        match previous {
            Some(Answer::Once | Answer::Task) => return reply("allow", "This site is already allowed."),
            Some(Answer::Deny) => return reply("deny", "The user already denied this site in this task."),
            Some(Answer::None) => return reply("no_answer", "This site was already asked and got no answer."),
            None => {}
        }
        if keyboard.1 >= MAX_QUESTIONS {
            return reply("deny", "No more questions can be asked in this task.");
        }
        keyboard.1 += 1;

        let answer = self.ask(keyboard.1, &name, !has_rule, &keyboard.0, log);
        self.answers.lock().unwrap().insert(name, answer);
        match answer {
            Answer::Once => reply("allow", "Allowed for the next connection only."),
            Answer::Task => reply("allow", "Allowed."),
            Answer::Deny => reply("deny", "The user denied it. Try another way."),
            Answer::None => {
                self.unanswered.store(true, Ordering::SeqCst);
                reply("no_answer", "The user did not answer. Try another way; if there is none, call the finish tool with permission_needed=true.")
            }
        }
    }

    /// "Always" is offered only for questions that come from the default: an allow rule cannot override a site explicitly set to "ask".
    fn ask(&self, id: usize, name: &str, always: bool, keyboard: &Receiver<String>, log: &Log) -> Answer {
        while keyboard.try_recv().is_ok() {} // anything typed before the question is not an answer
        let timeout = self.rules.read().unwrap().approval_timeout;
        let options = format!("  1 = once (a single connection)   2 = for this task{}   0 = deny", if always { "   3 = always" } else { "" });
        console("\x07");
        log.write(&format!("? PERMISSION: The agent wants to connect to this site: {name}"));
        console(format_args!("{options}\n  Type the number and press Enter. Denied if there is no answer within {:.0} minutes.", timeout.as_secs_f32() / 60.0));
        if self.json {
            event(json!({"event": "permission", "id": id, "site": name, "always": always, "timeout_s": timeout.as_secs()}));
        }
        let deadline = Instant::now() + timeout;
        let (answer, text) = loop {
            match keyboard.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
                Ok(s) => match if self.json { json_answer(&s, id).unwrap_or_default() } else { s.as_str() } {
                    "1" => break (Answer::Once, "allowed once"),
                    "2" => break (Answer::Task, "allowed for this task"),
                    "0" => break (Answer::Deny, "denied"),
                    "3" if always => match rules::add_allow(&self.path, name) {
                        Ok(updated) => {
                            *self.rules.write().unwrap() = updated;
                            break (Answer::Task, "always allowed (added to rules.json)");
                        }
                        Err(e) => {
                            log.write(&format!("! Could not write to rules.json: {e}"));
                            break (Answer::Task, "allowed for this task");
                        }
                    },
                    _ => console(format_args!("Not understood.\n{options}")),
                },
                Err(RecvTimeoutError::Timeout) => break (Answer::None, "no answer, denied"),
                Err(RecvTimeoutError::Disconnected) => break (Answer::None, "no screen to answer on, denied"),
            }
        };
        log.write(&format!("? {name}: {text}"));
        if self.json {
            event(json!({"event": "permission_done", "id": id, "result": text}));
        }
        if answer != Answer::None {
            console("  Answer received, do not type it again. The agent is continuing; the model may take a while to think.");
        }
        answer
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rules::tests::file;
    use std::sync::Arc;
    use std::thread::sleep;
    use std::time::Duration;

    /// Makes a request with a user who types the answers in order after the question is asked.
    fn attempt(name: &str, rules: &str, site: &str, answers: &[&str]) -> (Arc<Approvals>, Value, PathBuf) {
        attempt_mode(false, "2", name, rules, site, answers)
    }

    fn attempt_mode(json: bool, before: &str, name: &str, rules: &str, site: &str, answers: &[&str]) -> (Arc<Approvals>, Value, PathBuf) {
        let dir = std::env::temp_dir().join(format!("opencoma-approval-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("rules.json");
        std::fs::write(&path, format!("\u{feff}{rules}")).unwrap();
        let mut r = Rules::parse(rules).unwrap();
        r.approval_timeout = Duration::from_millis(600);
        let (write, read) = channel();
        write.send(before.into()).unwrap(); // typed before the question: must not count
        let mut a = Approvals::new(path.clone(), r, read);
        a.json = json;
        let a = Arc::new(a);
        let answers: Vec<String> = answers.iter().map(|s| s.to_string()).collect();
        let t = std::thread::spawn(move || {
            for answer in answers {
                sleep(Duration::from_millis(100));
                let _ = write.send(answer);
            }
            sleep(Duration::from_millis(800));
        });
        let result = a.request(site, &Log::open(&dir).unwrap());
        t.join().unwrap();
        (a, result, path)
    }

    #[test]
    fn answers() {
        let ask = file("ask", "");
        let (a, r, _) = attempt("task", &ask, "Site.com.", &["", "x", "2"]);
        assert_eq!(r["decision"], "allow");
        assert_eq!((a.decide("site.com").0, a.decide("site.com").0, a.decide("sub.site.com").0), (Decision::Allow, Decision::Allow, Decision::Ask));

        let (a, r, _) = attempt("once", &ask, "site.com", &["1"]);
        assert_eq!((&r["decision"], a.decide("site.com").0, a.decide("site.com").0), (&json!("allow"), Decision::Allow, Decision::Ask));

        let (a, r, _) = attempt("deny", &ask, "site.com", &["0"]);
        assert_eq!((&r["decision"], a.decide("site.com").0, a.unanswered.load(Ordering::SeqCst)), (&json!("deny"), Decision::Ask, false));

        let (a, r, _) = attempt("none", &ask, "site.com", &[]);
        assert_eq!((&r["decision"], a.decide("site.com").0, a.unanswered.load(Ordering::SeqCst)), (&json!("no_answer"), Decision::Ask, true));
    }

    #[test]
    fn always_is_written_to_the_file() {
        let (a, r, path) = attempt("always", &file("ask", ""), "site.com", &["3"]);
        assert_eq!((&r["decision"], a.decide("site.com").0), (&json!("allow"), Decision::Allow));
        let updated = Rules::parse(&std::fs::read_to_string(path).unwrap()).unwrap();
        assert_eq!((updated.decide("site.com"), updated.decide("sub.site.com").0), ((Decision::Allow, Some("allow-site.com")), Decision::Ask));
    }

    #[test]
    fn explicit_ask_rule_cannot_be_opened_forever() {
        let rule = r#"{"id":"a","action":"net.connect","when":{"domain":["bank.com"]},"decision":"ask"}"#;
        let (_, r, path) = attempt("explicit", &file("allow", rule), "bank.com", &["3", "0"]);
        assert_eq!(r["decision"], "deny");
        assert!(!std::fs::read_to_string(path).unwrap().contains("allow-"));
    }

    #[test]
    fn never_asked() {
        let rule = r#"{"id":"d","action":"net.connect","when":{"domain":["evil.com"]},"decision":"deny"}"#;
        for site in ["192.168.1.1", "127.0.0.1", "a.evil.com", "com", "a.com\nPERMISSION: b.com", "https://a.com", ""] {
            let (a, r, _) = attempt("never", &file("ask", rule), site, &["2"]);
            assert_eq!((&r["decision"], a.keyboard.lock().unwrap().1), (&json!("deny"), 0), "{site}");
        }
    }

    const ONCE: &str = r#"{"id":1,"answer":"once"}"#;
    const ALWAYS: &str = r#"{"id":1,"answer":"always"}"#;
    const DENY: &str = r#"{"id":1,"answer":"deny"}"#;

    #[test]
    fn json_wrong_id_does_not_count() {
        let wrong = [r#"{"id":2,"answer":"task"}"#, r#"{"id":0,"answer":"task"}"#, r#"{"id":"1","answer":"task"}"#, r#"{"answer":"task"}"#, "2", "{broken"];
        let (a, r, _) = attempt_mode(true, "", "jwrong", &file("ask", ""), "site.com", &wrong);
        assert_eq!((&r["decision"], a.decide("site.com").0), (&json!("no_answer"), Decision::Ask));
        let (_, r, _) = attempt_mode(true, "", "jright", &file("ask", ""), "site.com", &[wrong[0], ONCE]);
        assert_eq!(r["decision"], "allow");
    }

    #[test]
    fn json_old_answer_does_not_count() {
        let (a, r, _) = attempt_mode(true, ONCE, "jold", &file("ask", ""), "site.com", &[]);
        assert_eq!((&r["decision"], a.decide("site.com").0), (&json!("no_answer"), Decision::Ask));
    }

    #[test]
    fn json_always_not_offered_does_not_count() {
        let rule = r#"{"id":"a","action":"net.connect","when":{"domain":["bank.com"]},"decision":"ask"}"#;
        let (_, r, path) = attempt_mode(true, "", "jexplicit", &file("allow", rule), "bank.com", &[ALWAYS, DENY]);
        assert_eq!(r["decision"], "deny");
        assert!(!std::fs::read_to_string(path).unwrap().contains("allow-"));
    }
}
