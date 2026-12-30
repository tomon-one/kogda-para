mod changes;
mod crypto;
mod delivery;
mod messages;
mod reminders;
mod worker;

use crate::{
    Date, Map, Set,
    api_schedule::Query,
    http::{Config, error},
    http_schedule::View,
    push_store::{self, Subscription},
};
use axum::{
    body::Bytes,
    extract::State,
    http::StatusCode,
    response::{IntoResponse, Response},
};
use chrono::{Duration, NaiveDateTime};
pub(crate) use delivery::Sender;
use serde::Deserialize;
use serde_json::Value;
use std::{path::Path, sync::Arc};
pub(crate) use worker::run;

type Subject = (String, String);
type Lines = Vec<(Date, String)>;
type Bells = Map<u8, [String; 2]>;

fn now() -> NaiveDateTime {
    crate::service::utc().naive_utc() + Duration::hours(7)
}

fn subject(sub: &Value) -> Subject {
    (
        sub["kind"].as_str().unwrap_or_default().into(),
        sub["id"].as_str().unwrap_or_default().into(),
    )
}

#[derive(Default, Deserialize)]
#[serde(default)]
struct Payload {
    kind: String,
    gn: String,
    days: Vec<Day>,
    bells: Bells,
}
#[derive(Deserialize)]
struct Day {
    d: Date,
    #[serde(default)]
    l: Vec<Lesson>,
    #[serde(default)]
    bl: Bells,
    #[serde(default)]
    un: String,
    #[serde(default)]
    ug: Set<String>,
}
#[derive(Default, Clone, Deserialize)]
#[serde(default)]
struct Lesson {
    n: u8,
    s: String,
    sn: String,
    gr: String,
    t: Vec<String>,
    r: String,
    u: String,
    k: String,
    c: String,
    x: u8,
    o: u8,
}
impl Lesson {
    fn online(&self) -> bool {
        self.o != 0 || (!self.u.is_empty() && self.r.is_empty())
    }
    fn room(&self) -> String {
        let r = self.r.trim();
        if !r.is_empty()
            && r.chars().count() <= 8
            && r.chars()
                .all(|c| c.is_ascii_digit() || "/-.абвгАБВГ".contains(c))
        {
            format!("каб. {r}")
        } else {
            r.into()
        }
    }
    fn webinar(&self) -> bool {
        if self.u.contains('\\') {
            return false;
        }
        let Ok(url) = url::Url::parse(self.u.trim()) else {
            return false;
        };
        let Some(host) = url.host_str() else {
            return false;
        };
        let host = host.trim_end_matches('.');
        url.scheme() == "https"
            && ["mts-link.ru", "webinar.ru", "zoom.us"]
                .into_iter()
                .any(|key| host == key || host.strip_suffix(key).is_some_and(|s| s.ends_with('.')))
    }
}

fn lookup(view: &View, dir: &Path, key: &Subject, today: Date) -> Value {
    let query = Query {
        group: key.1.clone(),
        today,
        start: today,
        days: 2,
        marks: true,
        calendar: Default::default(),
        wire: None,
        home: None,
    };
    view.answer(dir, &query, &key.0)
}

pub(crate) async fn subscribe(State(config): State<Arc<Config>>, body: Bytes) -> Response {
    if config.public_key.is_none() {
        return error(StatusCode::NOT_FOUND, "уведомления сайта не настроены");
    }
    let data: Value = serde_json::from_slice(&body).unwrap_or_default();
    let sub = match push_store::parse(&data) {
        Ok(sub) => sub,
        Err(e) => return error(StatusCode::UNPROCESSABLE_ENTITY, e),
    };
    let state = config.clone();
    let group = sub["kind"] == "group";
    let saved = tokio::task::spawn_blocking(move || {
        let dir = &state.directory;
        let view = state.schedule.load(dir)?;
        let today = now().date();
        let key = subject(&sub);
        let known = if group {
            view.context.snapshot.groups.iter().any(|g| g.id == key.1)
        } else {
            !lookup(&view, dir, &key, today).is_null()
        };
        Some(state.subscriptions.subscribe(dir, sub, today, known))
    })
    .await;
    match saved {
        Ok(None) => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "расписание ещё не загружено",
        ),
        Ok(Some(Ok(Subscription::Unknown))) => error(
            StatusCode::NOT_FOUND,
            if group {
                "группа не найдена"
            } else {
                "преподаватель не найден"
            },
        ),
        Ok(Some(Ok(Subscription::Full))) => {
            error(StatusCode::SERVICE_UNAVAILABLE, "подписок слишком много")
        }
        Ok(Some(Ok(Subscription::Superseded))) => {
            error(StatusCode::CONFLICT, "подписка уже обновлена")
        }
        Ok(Some(Ok(result))) => {
            if let Subscription::New(record) = result {
                delivery::dispatch(&config, messages::hello(&record));
            }
            StatusCode::NO_CONTENT.into_response()
        }
        _ => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "хранилище подписок недоступно",
        ),
    }
}
