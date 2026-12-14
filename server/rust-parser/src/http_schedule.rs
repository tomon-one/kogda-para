use crate::{
    ByGroup, Date, Days, Snapshot,
    api_home::{Encoding, Header, Home, PageGzip, State, V1, digest},
    api_schedule::{Context, Query},
};
use axum::{
    body::Body,
    http::{HeaderMap, StatusCode, header},
    response::Response,
};
use chrono::{DateTime, Duration, SecondsFormat, Utc};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    fs::File,
    io::{BufReader, Read},
    os::unix::fs::MetadataExt,
    path::Path,
    sync::{Arc, Mutex},
    time::SystemTime,
};

pub(crate) const SESSION_END: Date = Date::from_ymd_opt(2026, 12, 28).unwrap();
pub(crate) const BREAK_END: Date = Date::from_ymd_opt(2027, 1, 11).unwrap();

#[derive(Deserialize)]
struct Stored {
    generated: DateTime<Utc>,
    snapshot: Snapshot,
}

struct View {
    generated: DateTime<Utc>,
    context: Context,
    teachers: crate::api_schedule::teachers::Index,
    busy: Days<usize>,
    fullest: usize,
}

type FileVersion = (u64, u64, i64, i64);

#[derive(Default)]
pub(crate) struct Schedule(Mutex<Option<(FileVersion, Arc<View>)>>);

impl Schedule {
    fn load(&self, directory: &Path) -> Option<Arc<View>> {
        let mut cached = self.0.lock().ok()?;
        for name in ["snapshot.json", "snapshot.prev.json"] {
            let Ok(file) = File::open(directory.join(name)) else {
                continue;
            };
            let Ok(info) = file.metadata() else { continue };
            let key = (info.dev(), info.ino(), info.ctime(), info.ctime_nsec());
            if let Some((old, view)) = cached.as_ref()
                && *old == key
            {
                return Some(Arc::clone(view));
            }
            let Ok(data) = serde_json::from_reader::<_, Stored>(BufReader::new(file)) else {
                continue;
            };
            if data.snapshot.groups.is_empty() || data.snapshot.dates.is_empty() {
                continue;
            }
            let sheet_id = std::env::var("WHENSCLASS_SPREADSHEET_ID")
                .unwrap_or_else(|_| "1FiMov0r4UUDKT6A56NWMImpoUakDC2YDevgaOpJQ7Qc".into());
            let teachers = crate::api_schedule::teachers::Index::new(&data.snapshot);
            let mut context = Context::from_snapshot(
                data.snapshot,
                data.generated.to_rfc3339_opts(SecondsFormat::Secs, true),
                format!("https://docs.google.com/spreadsheets/d/{sheet_id}/edit"),
            );
            let (busy, fullest) = context.prepare();
            let view = Arc::new(View {
                generated: data.generated,
                context,
                teachers,
                busy,
                fullest,
            });
            *cached = Some((key, Arc::clone(&view)));
            return Some(view);
        }
        cached.as_ref().map(|(_, view)| Arc::clone(view))
    }

    pub(crate) fn response(
        &self,
        config: &super::http::Config,
        group: String,
        params: HashMap<String, String>,
        headers: HeaderMap,
        home: bool,
    ) -> Response {
        use super::http::error;
        let now = DateTime::<Utc>::from(SystemTime::now());
        let today = (now + Duration::hours(7)).date_naive();
        let kind = params.get("kind").map_or("group", String::as_str);
        let days = match params.get("days") {
            Some(raw) => raw
                .parse::<u8>()
                .ok()
                .filter(|days| !home || days.to_string() == *raw),
            None => Some(if home { 1 } else { config.default_days }),
        };
        let Some(days) = days.filter(|n| (1..=14).contains(n)) else {
            return error(
                StatusCode::UNPROCESSABLE_ENTITY,
                if home {
                    "допустимы kind group или teacher и days от 1 до 14"
                } else {
                    "days — число от 1 до 14"
                },
            );
        };
        let start = match params.get("from") {
            None => today,
            Some(raw) => match raw.parse::<Date>() {
                Ok(date) => date,
                Err(_) => {
                    return error(
                        StatusCode::UNPROCESSABLE_ENTITY,
                        "from — дата в формате YYYY-MM-DD",
                    );
                }
            },
        };
        if (start - today).num_days().abs() > 366 {
            return error(
                StatusCode::UNPROCESSABLE_ENTITY,
                "from дальше 366 дней от сегодня",
            );
        }
        if home && !matches!(kind, "group" | "teacher") {
            return error(
                StatusCode::UNPROCESSABLE_ENTITY,
                "допустимы kind group или teacher и days от 1 до 14",
            );
        }
        let Some(view) = self.load(&config.directory) else {
            return error(
                StatusCode::SERVICE_UNAVAILABLE,
                "расписание ещё не загружено",
            );
        };
        let mut calendar: Calendar = read(&config.directory, "calendar.json").unwrap_or_default();
        let mut states = calendar.groups.shift_remove(&group).unwrap_or_default();
        let mut holiday = SESSION_END.succ_opt().unwrap();
        while holiday <= BREAK_END {
            states.insert(holiday, "holidays".into());
            holiday = holiday.succ_opt().unwrap();
        }
        if states
            .get(&SESSION_END)
            .is_some_and(|state| state == "holidays")
        {
            states.remove(&SESSION_END);
        }
        let dec22 = Date::from_ymd_opt(2026, 12, 22).unwrap();
        if states.get(&dec22).is_some_and(|state| state == "session") {
            let dec21 = dec22.pred_opt().unwrap();
            if states.get(&dec21).is_some_and(|state| state == "session") {
                states.remove(&dec21);
            }
            states.insert(SESSION_END, "session".into());
        }
        let query = Query {
            group,
            today,
            start,
            days,
            marks: home || params.get("marks").is_some_and(|s| s == "1"),
            calendar: states,
            wire: None,
            home: None,
        };
        let conditional = header_text(&headers, header::IF_NONE_MATCH);
        let accept = header_text(&headers, header::ACCEPT_ENCODING).unwrap_or_default();
        let respond = |head: Header<'_>, body: &[u8]| Ok(http_response(head, body, home));
        let result = if home {
            let revision = digest(
                &serde_json::to_vec(&json!([
                    view.generated.to_rfc3339_opts(SecondsFormat::Micros, false),
                    today,
                    calendar.updated,
                    kind,
                    query.group,
                    view.context.bells
                ]))
                .unwrap(),
            );
            if params.get("rev").is_some_and(|value| *value != revision) {
                return error(
                    StatusCode::CONFLICT,
                    "снимок изменился, начните с первой страницы",
                );
            }
            let failing: Option<Value> = read(&config.directory, "failing.json");
            let since = failing
                .as_ref()
                .and_then(|state| state["since"].as_str())
                .and_then(|value| value.parse::<DateTime<Utc>>().ok())
                .map(|value| value.to_rfc3339_opts(SecondsFormat::Secs, true));
            let refresh: Option<Refresh> = read(&config.directory, "refresh-status.json");
            let (status, checked, since) = match refresh {
                Some(value) => (value.status, value.checked, value.since),
                None => (
                    if since.is_some() { "stale" } else { "ok" }.to_owned(),
                    None,
                    since,
                ),
            };
            let editing = status != "ok"
                && config
                    .directory
                    .join("college-editing")
                    .metadata()
                    .ok()
                    .and_then(|meta| meta.modified().ok())
                    .and_then(|modified| modified.elapsed().ok())
                    .is_some_and(|age| age.as_secs() <= 12 * 3600);
            let live = State {
                status,
                failing_since: since,
                checked,
                calendar: calendar.updated,
                min_build: config.min_build,
                editing,
            };
            let home = Home {
                schedule: None,
                state: live,
                notice: notice(&config.directory, now).unwrap_or(Value::Null),
                revision,
                encoding: encoding(accept),
                if_none_match: conditional.map(str::to_owned),
            };
            let meta = view.context.home_meta(&home.state, today);
            let schedule = if kind == "teacher" {
                view.teachers
                    .answer(&view.context, &query, &view.busy, view.fullest, || {
                        let seen: Value = read(&config.directory, "teachers_seen.json")?;
                        let entry = seen.get(&query.group)?;
                        let last = entry.get("seen")?.as_str()?.parse::<Date>().ok()?;
                        if last < today - Duration::days(60) {
                            return None;
                        }
                        entry.get("name")?.as_str().map(str::to_owned)
                    })
            } else {
                view.context.answer(&query, &view.busy, view.fullest)
            };
            home.render(schedule, &meta, start, days, &mut PageGzip::new(), respond)
        } else {
            let schedule = view.context.answer(&query, &view.busy, view.fullest);
            V1 {
                gzip: matches!(encoding(accept), Some(Encoding::Gzip)),
                if_none_match: conditional.map(str::to_owned),
            }
            .render(&schedule, respond)
        };
        result.unwrap_or_else(|_| {
            error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "не удалось собрать расписание",
            )
        })
    }
}

#[derive(Deserialize)]
struct Refresh {
    status: String,
    checked: Option<String>,
    since: Option<String>,
}

#[derive(Default, Deserialize)]
#[serde(default)]
struct Calendar {
    updated: Option<String>,
    groups: ByGroup<Days<String>>,
}

fn read<T: serde::de::DeserializeOwned>(dir: &Path, file: &str) -> Option<T> {
    serde_json::from_reader(BufReader::new(File::open(dir.join(file)).ok()?)).ok()
}

fn notice(dir: &Path, now: DateTime<Utc>) -> Option<Value> {
    let mut buffer = Vec::new();
    File::open(dir.join("notice.json"))
        .ok()?
        .take(2049)
        .read_to_end(&mut buffer)
        .ok()?;
    if buffer.len() > 2048 {
        return None;
    }
    let notice: Value = serde_json::from_slice(&buffer).ok()?;
    let text = notice["text"].as_str()?.trim();
    let raw = notice["until"].as_str()?;
    let until = raw
        .parse::<DateTime<Utc>>()
        .or_else(|_| {
            DateTime::parse_from_str(raw, "%Y%m%dT%H%M%S%.f%#z").map(|dt| dt.with_timezone(&Utc))
        })
        .ok()?;
    if !(1..=240).contains(&text.chars().count()) || until <= now {
        return None;
    }
    Some(json!({"text": text, "until": until.to_rfc3339()}))
}

fn header_text(headers: &HeaderMap, name: header::HeaderName) -> Option<&str> {
    headers.get(name)?.to_str().ok()
}

fn encoding(accept: &str) -> Option<Encoding> {
    let mut qualities = HashMap::new();
    for token in accept.split(',') {
        let (name, parameter) = token.trim().split_once(';').unwrap_or((token, ""));
        let quality = parameter
            .trim()
            .split_once('=')
            .filter(|(parameter, _)| parameter.eq_ignore_ascii_case("q"))
            .map_or(1.0, |(_, q)| q.trim().parse::<f32>().unwrap_or(0.0));
        qualities.insert(
            name.trim().to_ascii_lowercase(),
            if (0.0..=1.0).contains(&quality) {
                quality
            } else {
                0.0
            },
        );
    }
    let wildcard = qualities.get("*").copied();
    if qualities.get("gzip").copied().or(wildcard).unwrap_or(0.0) > 0.0 {
        Some(Encoding::Gzip)
    } else if qualities
        .get("identity")
        .copied()
        .unwrap_or(if wildcard == Some(0.0) { 0.0 } else { 1.0 })
        > 0.0
    {
        Some(Encoding::Identity)
    } else {
        None
    }
}

fn http_response(head: Header<'_>, body: &[u8], home: bool) -> Response {
    let mut response = Response::builder().status(head.status);
    if head.status != 304 && head.status != 406 {
        response = response.header(
            header::CONTENT_TYPE,
            if home {
                "application/json"
            } else {
                "application/json; charset=utf-8"
            },
        );
    }
    if head.status == 200 || home && head.status != 404 {
        response = response.header(header::CACHE_CONTROL, "public, no-cache");
    }
    if home && head.status != 404 || matches!(head.encoding, Some(Encoding::Gzip)) {
        response = response.header(header::VARY, "Accept-Encoding");
    }
    if let Some(tag) = head.etag {
        response = response.header(header::ETAG, tag);
    }
    if let Some(encoding) = head.encoding {
        response = response.header(
            header::CONTENT_ENCODING,
            match encoding {
                Encoding::Gzip => "gzip",
                Encoding::Identity => "identity",
            },
        );
    }
    response.body(Body::from(body.to_vec())).unwrap()
}
