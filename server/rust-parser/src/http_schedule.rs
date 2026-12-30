mod status;

#[derive(Clone, Copy, PartialEq)]
pub(crate) enum Target {
    Group,
    Teacher,
    Home,
}

use crate::{
    ByGroup, Date, Days,
    api_home::{Encoding, Header, Home, PageGzip, V1, digest},
    api_schedule::{Context, Query, TIMETABLE},
    http::{FileCache, PreparedJson},
    storage::Stored,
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
    path::Path,
    sync::Arc,
    time::SystemTime,
};

pub(crate) struct View {
    generated: DateTime<Utc>,
    pub(crate) context: Context,
    pub(crate) teachers: crate::api_schedule::teachers::Index,
    group_list: std::sync::OnceLock<PreparedJson>,
    teacher_list: std::sync::OnceLock<PreparedJson>,
    busy: Days<usize>,
    fullest: usize,
    buildings: std::sync::OnceLock<Vec<Value>>,
}

#[derive(Default)]
pub(crate) struct Schedule {
    schedule: FileCache<View>,
    calendar: FileCache<Calendar>,
}

impl View {
    pub(crate) fn published(&self, today: Date) -> &[Date] {
        self.context.sheet(today, &self.busy, self.fullest)
    }

    pub(crate) fn rooms(&self, today: Date, day: Date) -> Option<Value> {
        self.context.rooms(
            today,
            day,
            &self.busy,
            self.fullest,
            self.buildings
                .get_or_init(|| crate::api_schedule::rooms::buildings(&self.context.snapshot)),
        )
    }

    pub(crate) fn answer(&self, directory: &Path, query: &Query, kind: &str) -> Value {
        if kind == "teacher" {
            self.teachers
                .answer(&self.context, query, &self.busy, self.fullest, || {
                    let seen: Value = read(directory, "teachers_seen.json")?;
                    let entry = seen.get(&query.group)?;
                    let last = entry.get("seen")?.as_str()?.parse::<Date>().ok()?;
                    if last < query.today - Duration::days(60) {
                        return None;
                    }
                    entry.get("name")?.as_str().map(str::to_owned)
                })
        } else {
            self.context.answer(query, &self.busy, self.fullest)
        }
    }
}

impl Schedule {
    pub(crate) fn load(&self, directory: &Path) -> Option<Arc<View>> {
        self.with_source(directory).0
    }

    // Статус относится к этому чтению, даже если следующий запрос уже увидит новый файл.
    pub(crate) fn with_source(&self, directory: &Path) -> (Option<Arc<View>>, bool) {
        if let Some(view) = self.primary(directory) {
            return (Some(view), false);
        }
        let backup = self
            .schedule
            .load(directory, &["snapshot.prev.json"], Self::parse);
        (backup.or_else(|| self.schedule.last()), true)
    }

    pub(crate) fn primary(&self, directory: &Path) -> Option<Arc<View>> {
        self.schedule
            .load(directory, &["snapshot.json"], Self::parse)
    }

    fn parse(file: File) -> Option<View> {
        let data: Stored = serde_json::from_reader(BufReader::new(file)).ok()?;
        if data.snapshot.groups.is_empty() || data.snapshot.dates.is_empty() {
            return None;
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
        Some(View {
            generated: data.generated,
            context,
            teachers,
            group_list: Default::default(),
            teacher_list: Default::default(),
            busy,
            fullest,
            buildings: Default::default(),
        })
    }

    fn read_calendar(&self, dir: &Path) -> Option<Arc<Calendar>> {
        self.calendar.load(dir, &["calendar.json"], |file| {
            serde_json::from_reader(BufReader::new(file)).ok()
        })
    }

    fn calendar(&self, dir: &Path) -> Arc<Calendar> {
        self.read_calendar(dir).unwrap_or_default()
    }

    // В чате нет отдельного индикатора сбоя. Сохраняем последнюю прочитанную версию.
    pub(crate) fn group_states(&self, dir: &Path, id: &str) -> Days<String> {
        self.read_calendar(dir)
            .or_else(|| self.calendar.last())
            .unwrap_or_default()
            .states(id)
    }

    pub(crate) fn image(
        &self,
        directory: &Path,
        group: String,
        file: &str,
        headers: &HeaderMap,
        cache: &mut crate::day_image::Cache,
    ) -> Response {
        use super::http::error;
        let Some(view) = self.load(directory) else {
            return error(
                StatusCode::SERVICE_UNAVAILABLE,
                "расписание ещё не загружено",
            );
        };
        let missing = || error(StatusCode::NOT_FOUND, "этого дня нет в таблице");
        let Some(raw) = file.strip_suffix(".png") else {
            return missing();
        };
        let Some(day) = ["%Y-%m-%d", "%Y%m%d", "%G-W%V-%u"]
            .iter()
            .find_map(|fmt| Date::parse_from_str(raw, fmt).ok())
        else {
            return missing();
        };
        let today = (DateTime::<Utc>::from(SystemTime::now()) + Duration::hours(7)).date_naive();
        let query = Query {
            calendar: self.calendar(directory).states(&group),
            group,
            today,
            start: day,
            days: 1,
            marks: true,
            wire: None,
            home: None,
        };
        let payload = view.context.answer(&query, &view.busy, view.fullest);
        if payload.is_null() {
            return error(StatusCode::NOT_FOUND, "группа не найдена");
        }
        let body = &payload["days"][0];
        if !body["l"].is_array() || body["un"] == "missing" {
            return missing();
        }
        cache.response(&payload, day, conditional(headers).as_deref())
    }

    pub(crate) fn response(
        &self,
        config: &super::http::Config,
        group: String,
        params: HashMap<String, String>,
        headers: HeaderMap,
        target: Target,
    ) -> Response {
        use super::http::error;
        let now = DateTime::<Utc>::from(SystemTime::now());
        let today = (now + Duration::hours(7)).date_naive();
        let home = target == Target::Home;
        let kind = match target {
            Target::Home => params.get("kind").map_or("group", String::as_str),
            Target::Group => "group",
            Target::Teacher => "teacher",
        };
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
        let (Some(view), backup) = self.with_source(&config.directory) else {
            return error(
                StatusCode::SERVICE_UNAVAILABLE,
                "расписание ещё не загружено",
            );
        };
        let calendar = self.calendar(&config.directory);
        let query = Query {
            calendar: if kind == "group" {
                calendar.states(&group)
            } else {
                Days::new()
            },
            group,
            today,
            start,
            days,
            marks: home || params.get("marks").is_some_and(|s| s == "1"),
            wire: None,
            home: None,
        };
        let conditional = conditional(&headers);
        let (coding, identity_allowed) = encoding(&headers);
        let respond = |head: Header<'_>, body: &[u8]| Ok(http_response(head, body, home));
        let schedule = || view.answer(&config.directory, &query, kind);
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
            let (live, _) = status::live(config, &calendar, true, backup);
            let home = Home {
                schedule: None,
                state: live,
                notice: notice(&config.directory, now).unwrap_or(Value::Null),
                revision,
                encoding: coding,
                if_none_match: conditional,
            };
            let meta = view.context.home_meta(&home.state, today);
            home.render(
                schedule(),
                &meta,
                start,
                days,
                &mut PageGzip::new(),
                respond,
            )
        } else {
            let schedule = schedule();
            if target == Target::Teacher && schedule.is_null() {
                return error(StatusCode::NOT_FOUND, "преподаватель не найден");
            }
            let Some(coding) = coding else {
                return crate::http::not_acceptable();
            };
            V1 {
                gzip: matches!(coding, Encoding::Gzip),
                if_none_match: conditional,
            }
            .render(&schedule, identity_allowed, respond)
        };
        result.unwrap_or_else(|_| {
            error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "не удалось собрать расписание",
            )
        })
    }
}

#[derive(Default, Deserialize)]
#[serde(default)]
pub(crate) struct Calendar {
    updated: Option<String>,
    groups: ByGroup<Days<String>>,
}

impl Calendar {
    pub(crate) fn states(&self, group: &str) -> Days<String> {
        let mut states = self.groups.get(group).cloned().unwrap_or_default();
        let last = TIMETABLE.session_end;
        let mut holiday = last.succ_opt().unwrap();
        while holiday <= TIMETABLE.break_end {
            states.insert(holiday, "holidays".into());
            holiday = holiday.succ_opt().unwrap();
        }
        if states.get(&last).is_some_and(|state| state == "holidays") {
            states.remove(&last);
        }
        let first = TIMETABLE.session_start;
        if states.get(&first).is_some_and(|state| state == "session") {
            let before = first.pred_opt().unwrap();
            if states.get(&before).is_some_and(|state| state == "session") {
                states.remove(&before);
            }
            states.insert(last, "session".into());
        }
        states
    }
}

#[test]
fn winter_session_and_break_boundaries() {
    let day = |s: &str| s.parse::<Date>().unwrap();
    let calendar: Calendar = serde_json::from_value(json!({"groups":{"a":{
        "2026-12-21":"session","2026-12-22":"session","2026-12-28":"holidays"
    },"c":{"2027-01-11":"practice"}}}))
    .unwrap();
    let states = calendar.states("a");
    assert!(!states.contains_key(&day("2026-12-21")));
    assert_eq!(states[&day("2026-12-22")], "session");
    assert_eq!(states[&day("2026-12-28")], "session");
    assert_eq!(states[&day("2026-12-29")], "holidays");
    assert_eq!(states[&day("2027-01-10")], "holidays");
    assert!(!states.contains_key(&day("2027-01-11")));
    assert!(!states.contains_key(&day("2027-01-12")));
    assert_eq!(calendar.states("c")[&day("2027-01-11")], "practice");
    assert!(!calendar.states("b").contains_key(&day("2026-12-28")));
}

fn read<T: serde::de::DeserializeOwned>(dir: &Path, file: &str) -> Option<T> {
    serde_json::from_reader(BufReader::new(File::open(dir.join(file)).ok()?)).ok()
}

pub(crate) fn notice(dir: &Path, now: DateTime<Utc>) -> Option<Value> {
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
    let until = DateTime::from_timestamp_micros(until.timestamp_micros())?;
    if !(1..=240).contains(&text.chars().count()) || until <= now {
        return None;
    }
    // У datetime.isoformat() дробной части либо нет, либо в ней ровно шесть цифр.
    let precision = if until.timestamp_subsec_micros() == 0 {
        SecondsFormat::Secs
    } else {
        SecondsFormat::Micros
    };
    let mut result = json!({"text": text, "until": until.to_rfc3339_opts(precision,false)});
    for (field, limit) in [("id", 64), ("md", 480)] {
        if let Some(value) = notice[field].as_str().map(str::trim)
            && (1..=limit).contains(&value.chars().count())
        {
            result[field] = json!(value);
        }
    }
    Some(result)
}

pub(crate) fn conditional(headers: &HeaderMap) -> Option<String> {
    let mut fields = headers
        .get_all(header::IF_NONE_MATCH)
        .iter()
        .filter_map(|v| v.to_str().ok());
    let mut condition = fields.next()?.to_owned();
    for field in fields {
        condition.push(',');
        condition.push_str(field);
    }
    Some(condition)
}

pub(crate) fn encoding(headers: &HeaderMap) -> (Option<Encoding>, bool) {
    let (mut gzip, mut plain, mut wildcard) = (None, None, None);
    for token in headers
        .get_all(header::ACCEPT_ENCODING)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|s| s.split(','))
    {
        let (name, parameter) = token.trim().split_once(';').unwrap_or((token, ""));
        let quality = parameter
            .trim()
            .split_once('=')
            .filter(|(parameter, _)| parameter.eq_ignore_ascii_case("q"))
            .map_or(1.0, |(_, q)| q.trim().parse::<f32>().unwrap_or(0.0));
        let q = if (0.0..=1.0).contains(&quality) {
            quality
        } else {
            0.0
        };
        match name.trim() {
            "*" => wildcard = Some(q),
            name if name.eq_ignore_ascii_case("gzip") => gzip = Some(q),
            name if name.eq_ignore_ascii_case("identity") => plain = Some(q),
            _ => (),
        }
    }
    let identity = plain.map_or(wildcard != Some(0.0), |q| q > 0.0);
    let gzip = gzip.or(wildcard).unwrap_or(0.0);
    let coding = if gzip > 0.0 && gzip >= plain.unwrap_or(0.0) {
        Some(Encoding::Gzip)
    } else {
        identity.then_some(Encoding::Identity)
    };
    (coding, identity)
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
    if matches!(head.status, 200 | 304) || home && head.status != 404 {
        response = response.header(header::CACHE_CONTROL, "public, no-cache");
    }
    if head.status != 404 {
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
