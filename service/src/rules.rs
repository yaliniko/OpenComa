//! rules.json: which sites are allowed, which are denied and which are asked to the user.
//! An unknown field is an error: a misspelled condition could turn a rule into "every site".
use crate::net;
use serde_json::{Map, Value, json};
use std::path::{Path, PathBuf};
use std::time::Duration;

#[derive(Clone, Copy, PartialEq, PartialOrd, Debug)]
pub enum Decision {
    // The order is the priority: when several rules match, the greatest one wins.
    Allow,
    Ask,
    Deny,
}

/// Package repositories that can be allowed without writing several rules.
const PACKAGES: [(&str, &[&str]); 3] = [
    ("apt", &["deb.debian.org", "security.debian.org"]),
    ("pip", &["pypi.org", "files.pythonhosted.org"]),
    ("npm", &["registry.npmjs.org"]),
];

const LIMITS: [&str; 4] = ["time_min", "steps", "cost_usd", "output_mb"];

#[derive(Debug)]
struct Rule {
    id: String,
    /// None: every site. Some: (the domain and its subdomains, only the domain itself).
    when: Option<(Vec<String>, Vec<String>)>,
    decision: Decision,
}

impl Rule {
    fn matches(&self, name: &str) -> bool {
        self.when.as_ref().is_none_or(|(domains, exact)| {
            exact.iter().any(|e| e == name) || domains.iter().any(|d| name.strip_suffix(d.as_str()).is_some_and(|rest| rest.is_empty() || rest.ends_with('.')))
        })
    }
}

#[derive(Debug)]
pub struct Rules {
    default: Decision,
    list: Vec<Rule>,
    pub limits: Value,
    pub approval_timeout: Duration,
}

fn object<'a>(v: &'a Value, place: &str, fields: &[&str]) -> Result<&'a Map<String, Value>, String> {
    let o = v.as_object().ok_or(format!("{place}: must be {{...}}"))?;
    match o.keys().find(|k| !fields.contains(&k.as_str())) {
        Some(k) => Err(format!("{place}: unknown field '{k}'")),
        None => Ok(o),
    }
}

fn parse_decision(v: &Value, place: &str) -> Result<Decision, String> {
    match v.as_str() {
        Some("allow") => Ok(Decision::Allow),
        Some("ask") => Ok(Decision::Ask),
        Some("deny") => Ok(Decision::Deny),
        _ => Err(format!("{place}: must be allow, ask or deny")),
    }
}

fn strings<'a>(v: &'a Value, place: &str) -> Result<Vec<&'a str>, String> {
    let list: Option<Vec<&str>> = v.as_array().and_then(|a| a.iter().map(Value::as_str).collect());
    list.filter(|l| !l.is_empty()).ok_or(format!("{place}: must be a non-empty list of strings"))
}

fn parse_when(v: &Value, place: &str) -> Result<(Vec<String>, Vec<String>), String> {
    let o = object(v, place, &["domain", "exact_domain", "package"])?;
    if o.is_empty() {
        return Err(format!("{place}: 'when' is empty; remove it to match every site"));
    }
    let names = |field: &str| -> Result<Vec<String>, String> {
        let Some(v) = o.get(field) else { return Ok(vec![]) };
        let place = format!("{place}.{field}");
        strings(v, &place)?.into_iter().map(|n| net::normalize(n).ok_or(format!("{place}: '{n}' is not a domain name (example: site.com)"))).collect()
    };
    let (domains, mut exact) = (names("domain")?, names("exact_domain")?);
    if let Some(v) = o.get("package") {
        for p in strings(v, &format!("{place}.package"))? {
            let (_, sites) = PACKAGES.iter().find(|(name, _)| *name == p).ok_or(format!("{place}.package: there is no '{p}' (apt, pip, npm)"))?;
            exact.extend(sites.iter().map(|s| s.to_string()));
        }
    }
    Ok((domains, exact))
}

impl Rules {
    pub fn parse(text: &str) -> Result<Self, String> {
        let v: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).map_err(|e| e.to_string())?;
        let o = object(&v, "file", &["version", "default", "limits", "rules", "approval"])?;
        if v["version"] != 1 {
            return Err("version: must be 1".into());
        }
        let mut list: Vec<Rule> = vec![];
        for (i, r) in v["rules"].as_array().ok_or("rules: must be a list")?.iter().enumerate() {
            let place = format!("rules[{i}]");
            let fields = object(r, &place, &["id", "action", "when", "decision"])?;
            let id = r["id"].as_str().filter(|s| !s.is_empty()).ok_or(format!("{place}: id is missing"))?;
            if list.iter().any(|r| r.id == id) {
                return Err(format!("{place}: the id '{id}' is used twice"));
            }
            if r["action"] != "net.connect" {
                return Err(format!("{place}: action can only be 'net.connect'"));
            }
            let when = fields.get("when").map(|v| parse_when(v, &place)).transpose()?;
            list.push(Rule { id: id.into(), when, decision: parse_decision(&r["decision"], &format!("{place}.decision"))? });
        }
        let limits = object(o.get("limits").unwrap_or(&Value::Null), "limits", &LIMITS)?;
        for name in LIMITS {
            limits.get(name).and_then(Value::as_f64).filter(|n| (0.0..=1e6).contains(n)).ok_or(format!("limits.{name}: missing or invalid number"))?;
        }
        object(o.get("approval").unwrap_or(&Value::Null), "approval", &["timeout_min", "no_answer"])?;
        if v["approval"]["no_answer"] != "deny" {
            return Err("approval.no_answer: can only be 'deny'".into());
        }
        let timeout_min = v["approval"]["timeout_min"].as_f64().filter(|n| (0.0..=1440.0).contains(n)).ok_or("approval.timeout_min: must be a number from 0 to 1440")?;
        Ok(Rules {
            default: parse_decision(&v["default"], "default")?,
            list,
            limits: v["limits"].clone(),
            approval_timeout: Duration::from_secs_f64(timeout_min * 60.0),
        })
    }

    /// Returns the decision and the id of the rule that made it. The id is None when no rule matches.
    pub fn decide(&self, name: &str) -> (Decision, Option<&str>) {
        let mut result = None;
        for r in self.list.iter().filter(|r| r.matches(name)) {
            if result.is_none_or(|(decision, _)| r.decision > decision) {
                result = Some((r.decision, r.id.as_str()));
            }
        }
        result.map_or((self.default, None), |(d, id)| (d, Some(id)))
    }
}

/// Writes an "always" answer to the file. The file may have been edited during the task, so it is read again.
pub fn add_allow(path: &Path, name: &str) -> Result<Rules, String> {
    let text = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    Rules::parse(&text)?;
    let mut v: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).map_err(|e| e.to_string())?;
    v["rules"].as_array_mut().unwrap().push(json!({"id": format!("allow-{name}"), "action": "net.connect", "when": {"exact_domain": [name]}, "decision": "allow"}));
    let updated = serde_json::to_string_pretty(&v).unwrap() + "\n";
    let rules = Rules::parse(&updated)?;
    let temporary = PathBuf::from(format!("{}.new", path.display()));
    std::fs::write(&temporary, updated).and_then(|_| std::fs::rename(&temporary, path)).map_err(|e| e.to_string())?;
    Ok(rules)
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub fn file(default: &str, rules: &str) -> String {
        format!(r#"{{"version":1,"default":"{default}","limits":{{"time_min":1,"steps":1,"cost_usd":1,"output_mb":1}},"rules":[{rules}],"approval":{{"timeout_min":15,"no_answer":"deny"}}}}"#)
    }
    fn rule(id: &str, when: &str, decision: &str) -> String {
        format!(r#"{{"id":"{id}","action":"net.connect"{when},"decision":"{decision}"}}"#)
    }

    #[test]
    fn priority_and_matching() {
        let r = Rules::parse(&file("ask", &[rule("net", "", "allow"), rule("d", r#","when":{"domain":["Evil.com"]}"#, "deny"), rule("a", r#","when":{"domain":["a.evil.com","bank.com"]}"#, "ask")].join(","))).unwrap();
        assert_eq!(r.decide("site.com"), (Decision::Allow, Some("net")));
        assert_eq!(r.decide("bank.com"), (Decision::Ask, Some("a")));
        for name in ["evil.com", "www.evil.com", "a.evil.com"] {
            assert_eq!(r.decide(name), (Decision::Deny, Some("d")), "{name}");
        }
        assert_eq!(r.decide("notevil.com").0, Decision::Allow);
        assert_eq!(r.decide("evil.com.tr").0, Decision::Allow);
    }

    #[test]
    fn strict_mode_and_packages() {
        let r = Rules::parse(&file("ask", &[rule("p", r#","when":{"package":["apt","pip"]}"#, "allow"), rule("e", r#","when":{"exact_domain":["github.io"]}"#, "allow")].join(","))).unwrap();
        assert_eq!(r.decide("pypi.org"), (Decision::Allow, Some("p")));
        assert_eq!(r.decide("github.io").0, Decision::Allow);
        for name in ["registry.npmjs.org", "x.pypi.org", "attacker.github.io", "site.com"] {
            assert_eq!(r.decide(name), (Decision::Ask, None), "{name}");
        }
    }

    #[test]
    fn broken_file_is_rejected() {
        let r = |when: &str| file("ask", &rule("a", when, "allow"));
        for (text, error) in [
            ("{".into(), ""),
            (file("maybe", ""), "default"),
            (r(r#","when":{"domian":["a.com"]}"#), "domian"),
            (r(r#","when":{}"#), "empty"),
            (r(r#","when":{"domain":[]}"#), "domain"),
            (r(r#","when":{"domain":["https://a.com/"]}"#), "not a domain name"),
            (r(r#","when":{"domain":["*.a.com"]}"#), "not a domain name"),
            (r(r#","when":{"package":["cargo"]}"#), "cargo"),
            (r(r#","whe":{}"#), "'whe'"),
            (file("ask", &[rule("a", "", "allow"), rule("a", "", "deny")].join(",")), "twice"),
            (file("ask", "").replace("\"version\":1", "\"version\":2"), "version"),
            (file("ask", "").replace("\"no_answer\":\"deny\"", "\"no_answer\":\"allow\""), "no_answer"),
            (file("ask", "").replace("\"steps\":1", "\"stps\":1"), "stps"),
            (file("ask", "").replace("\"steps\":1", "\"steps\":-1"), "steps"),
        ] {
            let e = Rules::parse(&text).expect_err(&text);
            assert!(e.contains(error), "{text} → {e}");
        }
    }

    #[test]
    fn project_file_is_valid() {
        let r = Rules::parse(include_str!("../../rules.json")).unwrap();
        assert_eq!(r.decide("pypi.org").0, Decision::Allow);
    }
}
