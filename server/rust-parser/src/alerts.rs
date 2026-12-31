use crate::{
    Map,
    service::{read, save, utc},
};
use chrono::{DateTime, Utc};
use serde_json::json;
use std::{path::Path, sync::Mutex, time::Duration};

type Sent = Map<String, DateTime<Utc>>;
static WRITER: Mutex<()> = Mutex::new(());

fn file(kind: &str) -> &'static str {
    if kind.starts_with("canary-") {
        "canary-alerts.json"
    } else {
        "alerts.json"
    }
}

pub(crate) fn forget(dir: &Path, kind: &str) {
    let _guard = WRITER.lock().unwrap();
    let mut sent: Sent = read(dir, file(kind)).unwrap_or_default();
    if sent.remove(kind).is_some() {
        save(dir, file(kind), &sent)
    }
}

pub(crate) async fn notify(dir: &Path, kind: &str, text: &str, good: bool) -> bool {
    if cfg!(test) {
        return false;
    }
    let Some(topic) = std::env::var("WHENSCLASS_NTFY_TOPIC")
        .ok()
        .filter(|s| !s.is_empty())
    else {
        return false;
    };
    let now = utc();
    let sent: Sent = read(dir, file(kind)).unwrap_or_default();
    let window = match kind {
        "unread" | "crosscheck-sheet" | "retakes" => 86400,
        "canary-holiday" => 30 * 86400,
        "bells" | "emptied" | "crosscheck" | "crosscheck-quiet" => 0,
        _ => 21600,
    };
    if !good
        && sent
            .get(kind)
            .is_some_and(|last| (0..window).contains(&(now - *last).num_seconds()))
    {
        return false;
    }
    let quiet = matches!(
        kind,
        "bells" | "canary-holiday" | "crosscheck-sheet" | "crosscheck-quiet"
    );
    let (priority, tag) = if quiet {
        (2, "information_source")
    } else if good {
        (3, "white_check_mark")
    } else {
        (4, "rotating_light")
    };
    let url = std::env::var("WHENSCLASS_NTFY_URL").unwrap_or_else(|_| "https://ntfy.sh/".into());
    let Ok(client) = crate::fetch::client_builder()
        .https_only(true)
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()
    else {
        return false;
    };
    let body = json!({"topic":topic,"title":"Когда пара?","message":text,"priority":priority,"tags":[tag]});
    if !client
        .post(url)
        .header("Content-Type", "application/json")
        .body(body.to_string())
        .send()
        .await
        .is_ok_and(|r| r.status().is_success())
    {
        eprintln!("оповещение {kind} не доставлено");
        return false;
    }
    let _guard = WRITER.lock().unwrap();
    let mut sent: Sent = read(dir, file(kind)).unwrap_or_default();
    sent.insert(kind.into(), now);
    save(dir, file(kind), &sent);
    true
}
