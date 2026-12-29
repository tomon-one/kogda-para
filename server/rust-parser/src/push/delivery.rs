use super::{
    crypto::{self, Vapid},
    messages::Job,
    now,
};
use crate::{http::Config, push_store};
use reqwest::{Client, Url};
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tokio::sync::Semaphore;

const SERVICES: [&str; 4] = ["google", "mozilla", "apple", "microsoft"];

pub(crate) struct Sender {
    client: Client,
    signer: Mutex<Vapid>,
    slots: [Semaphore; 4],
    retries: Semaphore,
    stats: Mutex<[Stats; 4]>,
}

#[derive(Default)]
struct Stats {
    delivered: Option<Instant>,
    fails: HashMap<String, (usize, Instant)>,
    streak: usize,
    pending: bool,
    last: String,
}

enum Outcome {
    Delivered,
    Gone,
    Fail(String, Option<i64>),
    Unresolved,
}
impl Sender {
    pub(crate) fn new(key: p256::SecretKey) -> std::io::Result<Self> {
        let client = Client::builder()
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(10))
            .redirect(reqwest::redirect::Policy::none())
            .https_only(true)
            .no_gzip()
            .build()
            .map_err(std::io::Error::other)?;
        Ok(Self {
            client,
            signer: Mutex::new(Vapid::new(key)),
            slots: std::array::from_fn(|_| Semaphore::new(4)),
            retries: Semaphore::new(2000),
            stats: Mutex::new(Default::default()),
        })
    }

    pub(super) async fn check(&self, config: &Config) {
        let mut warnings = vec![];
        for (stats, name) in self.stats.lock().unwrap().iter_mut().zip(SERVICES) {
            if stats.pending && stats.streak >= 5 {
                let text = format!(
                    "Уведомления сайта через {name} не доходят: {} отказов подряд, последний — {}.",
                    stats.streak, stats.last
                );
                warnings.push((name, text));
            }
            stats.pending = false;
        }
        for (name, text) in warnings {
            crate::alerts::notify(&config.directory, &format!("push-{name}"), &text, false).await;
        }
    }

    async fn attempt(&self, job: &Job, url: &Url) -> Outcome {
        let clear = job.payload.to_string();
        let Some(data) = crypto::encrypt(&job.sub, clear.as_bytes()) else {
            return Outcome::Fail("ошибка шифрования".into(), None);
        };
        let auth = self.signer.lock().unwrap().header(
            &url.origin().ascii_serialization(),
            crate::service::utc().timestamp(),
        );
        let urgency = if job.payload["notification"]["tag"] == "lesson" {
            "high"
        } else {
            "normal"
        };
        let request = self
            .client
            .post(url.clone())
            .header("Authorization", auth)
            .header("Content-Encoding", "aes128gcm")
            .header("Content-Type", "application/octet-stream")
            .header("TTL", job.ttl)
            .header("Urgency", urgency)
            .body(data)
            .send()
            .await;
        let mut response = match request {
            Ok(response) => response,
            Err(error) if unresolved(&error) => return Outcome::Unresolved,
            Err(_) => return Outcome::Fail("нет ответа".into(), Some(30)),
        };
        let code = response.status().as_u16();
        let after = response
            .headers()
            .get("retry-after")
            .and_then(|v| v.to_str().ok()?.parse().ok());
        let mut bytes = vec![];
        while let Ok(Some(chunk)) = response.chunk().await {
            if bytes.len() + chunk.len() > 4096 {
                break;
            }
            bytes.extend_from_slice(&chunk);
        }
        let payload = serde_json::from_slice::<Value>(&bytes).ok();
        classify(code, after, payload.as_ref())
    }

    fn finish(&self, config: &Config, index: usize, sub: &Value, outcome: Outcome) {
        let endpoint = sub["endpoint"].as_str().unwrap();
        let saved = config.subscriptions.edit(&config.directory, |records| {
            if !push_store::matches_record(records, sub) {
                return ((), false);
            }
            let mut stats = self.stats.lock().unwrap();
            let stat = &mut stats[index];
            match outcome {
                Outcome::Delivered => {
                    stat.delivered = Some(Instant::now());
                    stat.streak = 0;
                    stat.fails.remove(endpoint);
                    let record = &mut records[endpoint];
                    if record["ok"].is_null() {
                        record["ok"] = json!(now().date());
                        return ((), true);
                    }
                    return ((), false);
                }
                Outcome::Gone => {}
                failure => {
                    stat.streak += 1;
                    let invalid =
                        matches!(failure, Outcome::Unresolved) && records[endpoint]["ok"].is_null();
                    stat.last = if let Outcome::Fail(reason, _) = failure {
                        reason
                    } else {
                        "нет такого адреса".into()
                    };
                    stat.pending = true;
                    let stamp = Instant::now();
                    let entry = stat.fails.entry(endpoint.to_owned()).or_insert((0, stamp));
                    entry.0 += 1;
                    // Общий сбой провайдера не должен удалить живые подписки.
                    if entry.0 < 5 || !(invalid || stat.delivered.is_some_and(|ok| ok > entry.1)) {
                        return ((), false);
                    }
                }
            }
            stat.fails.remove(endpoint);
            records.shift_remove(endpoint);
            ((), true)
        });
        if saved.is_err() {
            eprintln!("Не удалось сохранить результат Web Push");
        }
    }
}

// getaddrinfo в Linux отличает отсутствующее имя от временной ошибки резолвера.
// Текст ошибки и сам адрес подписки в журнал не передаём.
fn unresolved(error: &reqwest::Error) -> bool {
    use std::error::Error;
    let mut next = error.source();
    while let Some(cause) = next {
        if let Some(io) = cause.downcast_ref::<std::io::Error>()
            && io.to_string().ends_with("Name or service not known")
        {
            return true;
        }
        next = cause.source();
    }
    false
}

fn classify(code: u16, after: Option<i64>, payload: Option<&Value>) -> Outcome {
    if (200..300).contains(&code) {
        return Outcome::Delivered;
    }
    if matches!(code, 404 | 410)
        || payload.is_some_and(|v| {
            ["message", "reason"]
                .iter()
                .any(|k| v[*k] == "VapidPkHashMismatch")
        })
    {
        return Outcome::Gone;
    }
    let wait = matches!(code, 429 | 500 | 502 | 503 | 504)
        .then(|| after.filter(|n| *n > 0).unwrap_or(30).min(120));
    Outcome::Fail(code.to_string(), wait)
}

pub(super) fn dispatch(config: &Arc<Config>, mut job: Job) {
    if config.sender.is_none() {
        return;
    }
    let Some(url) = job.sub["endpoint"]
        .as_str()
        .and_then(|endpoint| push_store::allowed(endpoint).ok())
    else {
        return;
    };
    let index = match url.host_str().unwrap_or_default() {
        "fcm.googleapis.com" => 0,
        "updates.push.services.mozilla.com" => 1,
        s if s.ends_with(".apple.com") => 2,
        _ => 3,
    };
    let config = config.clone();
    tokio::spawn(async move {
        let sender = config.sender.as_ref().unwrap();
        let mut retry = false;
        loop {
            let Ok(slot) = sender.slots[index].acquire().await else {
                return;
            };
            let state = config.clone();
            let record = job.sub.clone();
            let current = tokio::task::spawn_blocking(move || {
                state.subscriptions.current(&state.directory, &record)
            })
            .await;
            if !matches!(current, Ok(true)) || job.expired(0) {
                return;
            }
            let result = sender.attempt(&job, &url).await;
            let delay = match result {
                Outcome::Unresolved => Some(30),
                Outcome::Fail(_, after) => after,
                _ => None,
            };
            if !retry
                && let Some(wait) = delay
                && !job.expired(wait)
                && let Ok(_permit) = sender.retries.try_acquire()
            {
                drop(slot);
                tokio::time::sleep(Duration::from_secs(wait as u64)).await;
                retry = true;
                job.ttl = (job.ttl - wait).max(60);
                continue;
            }
            let state = config.clone();
            let saved = tokio::task::spawn_blocking(move || {
                state
                    .sender
                    .as_ref()
                    .unwrap()
                    .finish(&state, index, &job.sub, result)
            })
            .await;
            if saved.is_err() {
                eprintln!("Не удалось обработать результат Web Push");
            }
            return;
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn transient_and_dead_subscriptions() {
        assert!(matches!(classify(202, None, None), Outcome::Delivered));
        assert!(matches!(
            classify(403, None, Some(&json!({"reason":"VapidPkHashMismatch"}))),
            Outcome::Gone
        ));
        assert!(matches!(classify(410, None, None), Outcome::Gone));
        assert!(matches!(
            classify(429, Some(500), None),
            Outcome::Fail(_, Some(120))
        ));
        assert!(matches!(
            classify(503, None, None),
            Outcome::Fail(_, Some(30))
        ));
        assert!(matches!(classify(401, None, None), Outcome::Fail(_, None)));
    }

    #[test]
    fn only_a_dead_subscription_is_dropped() {
        let dir = tempfile::tempdir().unwrap();
        let config = Config::for_push_test(dir.path().into());
        let sender = Sender::new(p256::SecretKey::random(
            &mut p256::elliptic_curve::rand_core::OsRng,
        ))
        .unwrap();
        let known = json!({"endpoint":"https://web.push.apple.com/a","ok":true});
        let other = json!({"endpoint":"https://web.push.apple.com/b"});
        let invented = json!({"endpoint":"https://web.push.apple.com/c"});
        crate::service::write_json(
            dir.path(),
            "push.json",
            &json!({"subs":[known,other,invented]}),
        )
        .unwrap();
        for _ in 0..5 {
            sender.finish(&config, 2, &known, Outcome::Unresolved);
            sender.finish(&config, 2, &invented, Outcome::Unresolved);
        }
        let current = |sub: &Value| config.subscriptions.current(dir.path(), sub);
        assert!(current(&known));
        assert!(!current(&invented));
        sender.finish(&config, 2, &other, Outcome::Delivered);
        assert!(current(&other));
        sender.finish(&config, 2, &known, Outcome::Fail("500".into(), None));
        assert!(!current(&known));
        sender.finish(&config, 2, &other, Outcome::Gone);
        assert!(!current(&other));
    }
}
