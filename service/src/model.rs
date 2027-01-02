//! The model API call and the limits. The VM only sends messages and tools.
use crate::log::{Log, shorten};
use serde_json::{Value, json};
use std::collections::VecDeque;
use std::time::{Duration, Instant};

pub struct Settings {
    pub url: String,
    pub model: String,
    pub input_usd_per_1m: f64,
    pub output_usd_per_1m: f64,
    pub max_response_tokens: u64,
    pub requests_per_min: usize,
    pub time: Duration,
    pub steps: u64,
    pub cost_usd: f64,
    pub output_bytes: u64,
    pub retry_waits: Vec<Duration>,
}

impl Settings {
    pub fn parse(v: &Value, limits: &Value) -> Result<Self, String> {
        let text = |name: &str| v[name].as_str().ok_or(format!("settings.json: '{name}' is missing"));
        let number = |v: &Value, name: &str| v[name].as_f64().filter(|n| *n >= 0.0).ok_or(format!("the '{name}' setting is missing or invalid"));
        let url = format!("{}/chat/completions", text("base_url")?.trim_end_matches('/'));
        // Plain http is only for a test server on this computer.
        if !url.starts_with("https://") && !url.starts_with("http://localhost:") {
            return Err("settings.json: 'base_url' must be https".into());
        }
        Ok(Settings {
            url,
            model: text("model")?.into(),
            input_usd_per_1m: number(v, "input_usd_per_1m")?,
            output_usd_per_1m: number(v, "output_usd_per_1m")?,
            max_response_tokens: number(v, "max_response_tokens")? as u64,
            requests_per_min: (number(v, "requests_per_min")? as usize).max(1),
            time: Duration::from_secs_f64(number(limits, "time_min")? * 60.0),
            steps: number(limits, "steps")? as u64,
            cost_usd: number(limits, "cost_usd")?,
            output_bytes: number(limits, "output_mb")? as u64 * 1024 * 1024,
            retry_waits: [5, 15, 30].map(Duration::from_secs).into(),
        })
    }
}

pub struct Model {
    settings: Settings,
    key: String,
    http: ureq::Agent,
    deadline: Instant,
    requests: VecDeque<Instant>,
    pub steps: u64,
    pub cost: f64,
    pub limit_reached: bool,
}

impl Model {
    pub fn new(settings: Settings, key: String) -> Self {
        // Redirects are not followed: the key cannot be carried to another address.
        let http = ureq::Agent::config_builder().max_redirects(0).max_redirects_will_error(false).http_status_as_error(false).proxy(None).build().into();
        let deadline = Instant::now() + settings.time;
        Model { settings, key, http, deadline, requests: VecDeque::new(), steps: 0, cost: 0.0, limit_reached: false }
    }

    fn price(&self, input: u64, output: u64) -> f64 {
        (input as f64 * self.settings.input_usd_per_1m + output as f64 * self.settings.output_usd_per_1m) / 1e6
    }

    fn limit(&mut self, name: &str, log: &Log) -> Value {
        self.limit_reached = true;
        log.write(&format!("! The {name} limit was reached."));
        json!({"ok": false, "code": 7, "error": format!("The {name} limit was reached")})
    }

    /// Waits if there is enough time left, otherwise returns false.
    fn wait(&self, time: Duration) -> bool {
        let enough = Instant::now() + time < self.deadline;
        if enough {
            std::thread::sleep(time);
        }
        enough
    }

    pub fn call(&mut self, message: &Value, log: &Log) -> Value {
        let (Some(messages), Some(tools)) = (message["messages"].as_array(), message["tools"].as_array()) else {
            return json!({"ok": false, "code": 5, "error": "messages and tools must be arrays"});
        };
        let body = json!({"model": self.settings.model, "messages": messages, "tools": tools, "max_tokens": self.settings.max_response_tokens, "stream": false}).to_string();

        // Work out the worst case before the call so the limit is not exceeded (3 bytes ~ 1 token, a generous margin).
        let estimate = body.len() as u64 / 3;
        if self.steps >= self.settings.steps {
            return self.limit("step", log);
        }
        if self.cost + self.price(estimate, self.settings.max_response_tokens) > self.settings.cost_usd {
            return self.limit("cost", log);
        }
        self.steps += 1;

        let mut attempt = 0;
        loop {
            if self.requests.len() >= self.settings.requests_per_min {
                let oldest = self.requests.pop_front().unwrap();
                if !self.wait(Duration::from_secs(60).saturating_sub(oldest.elapsed())) {
                    return self.limit("time", log);
                }
            }
            self.requests.push_back(Instant::now());

            let remaining = self.deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return self.limit("time", log);
            }
            let result = self
                .http
                .post(&self.settings.url)
                .header("Authorization", format!("Bearer {}", self.key))
                .header("Content-Type", "application/json")
                .config()
                .timeout_global(Some(remaining))
                .build()
                .send(body.as_bytes())
                .and_then(|mut r| Ok((r.status().as_u16(), r.body_mut().with_config().limit(8 << 20).read_to_string()?)));
            let error = match result {
                Ok((200, text)) => return self.response(&text, estimate),
                Ok((status, text)) => {
                    log.write(&format!("! Model API error {status}: {}", shorten(&text, 300)));
                    let error = format!("Model API error {status}");
                    if !matches!(status, 408 | 429 | 500..) {
                        return json!({"ok": false, "code": 5, "error": error});
                    }
                    error
                }
                Err(_) if Instant::now() >= self.deadline => return self.limit("time", log),
                Err(e) => {
                    log.write(&format!("! Could not reach the model API: {e}"));
                    "Could not reach the model API".into()
                }
            };
            let Some(time) = self.settings.retry_waits.get(attempt).copied() else {
                return json!({"ok": false, "code": 5, "error": error});
            };
            attempt += 1;
            if !self.wait(time) {
                return self.limit("time", log);
            }
        }
    }

    fn response(&mut self, text: &str, estimate: u64) -> Value {
        let r: Value = serde_json::from_str(text).unwrap_or_default();
        let usage = &r["usage"];
        self.cost += self.price(usage["prompt_tokens"].as_u64().unwrap_or(estimate), usage["completion_tokens"].as_u64().unwrap_or(self.settings.max_response_tokens));
        let choice = &r["choices"][0];
        if !choice["message"].is_object() {
            return json!({"ok": false, "code": 5, "error": "Could not understand the model's response"});
        }
        json!({"ok": true, "content": choice["message"]["content"], "tool_calls": choice["message"]["tool_calls"], "finish_reason": choice["finish_reason"]})
    }
}
