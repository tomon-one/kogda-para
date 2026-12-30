use super::{Calendar, Schedule, TIMETABLE, View, notice, read};
use crate::{
    Date, Days, Set, Snapshot,
    api_home::State,
    http::{Config, PreparedJson, answer, error, json_body},
};
use axum::{
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::{DateTime, Datelike, Duration, SecondsFormat, Utc};
use serde::Deserialize;
use serde_json::{Value, json};
use std::time::SystemTime;

#[derive(Deserialize)]
struct Refresh {
    status: String,
    checked: Option<String>,
    since: Option<String>,
    error: Option<String>,
}

// Отдельный список до первой публикации расписания. Неполный снимок здесь недопустим.
#[derive(Deserialize)]
struct DirectoryOnly {
    generated: DateTime<Utc>,
    snapshot: GroupList,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GroupList {
    groups: Vec<GroupEntry>,
}

#[derive(Deserialize, serde::Serialize)]
struct GroupEntry {
    id: String,
    name: String,
}

pub(super) fn live(
    config: &Config,
    calendar: &Calendar,
    loaded: bool,
    backup: bool,
) -> (State, Option<String>) {
    let dir = &config.directory;
    let refresh: Option<Refresh> = read(dir, "refresh-status.json");
    let mut refresh = refresh.unwrap_or_else(|| {
        let failure = read::<Value>(dir, "failing.json").unwrap_or_default();
        let disk_error = dir.join("refresh-status.failed").exists();
        let since = failure["since"]
            .as_str()
            .and_then(|s| s.parse::<DateTime<Utc>>().ok())
            .map(|t| t.to_rfc3339_opts(SecondsFormat::Secs, true));
        Refresh {
            status: if !loaded {
                "empty"
            } else if since.is_some() || disk_error {
                "stale"
            } else {
                "ok"
            }
            .into(),
            checked: None,
            since,
            error: failure["error"]
                .as_str()
                .map(str::to_owned)
                .or_else(|| disk_error.then(|| "Не удалось записать состояние обновления.".into())),
        }
    });
    if loaded && backup {
        refresh.status = "stale".into();
        refresh.error.get_or_insert_with(|| {
            "Основной снимок недоступен. Показана сохранённая копия.".into()
        });
    } else if refresh.status == "ok"
        && refresh
            .since
            .as_deref()
            .and_then(|s| s.parse::<DateTime<Utc>>().ok())
            .is_some_and(|t| DateTime::<Utc>::from(SystemTime::now()) - t >= Duration::minutes(30))
    {
        refresh.status = "stale".into();
    }
    if refresh.status == "stale" && refresh.error.is_none() {
        // До первого обновления после замены службы причина есть только в failing.json.
        refresh.error =
            read::<Value>(dir, "failing.json").and_then(|v| v["error"].as_str().map(str::to_owned));
    }
    let editing = refresh.status != "ok"
        && dir
            .join("college-editing")
            .metadata()
            .ok()
            .and_then(|meta| meta.modified().ok())
            .and_then(|modified| modified.elapsed().ok())
            .is_some_and(|age| age.as_secs() <= 12 * 3600);
    (
        State {
            status: refresh.status,
            failing_since: refresh.since,
            checked: refresh.checked,
            calendar: calendar.updated.clone(),
            min_build: config.min_build,
            editing,
        },
        refresh.error,
    )
}

fn unread_summary(snapshot: &Snapshot, today: Date, quiet: &Set<String>) -> Option<String> {
    let mut affected: Days<Set<&str>> = Days::new();
    for (id, days) in &snapshot.unread {
        if quiet.contains(id) {
            continue;
        }
        let name = snapshot
            .groups
            .iter()
            .find(|g| &g.id == id)
            .map_or(id.as_str(), |g| g.name.as_str());
        for day in days.range(today..).map(|(d, _)| d) {
            affected.entry(*day).or_default().insert(name);
        }
    }
    if affected.is_empty() {
        return None;
    }
    let mut parts = Vec::new();
    for (day, groups) in affected.iter().take(3) {
        let names = groups
            .iter()
            .copied()
            .take(5)
            .collect::<Vec<_>>()
            .join(", ");
        let mut text = format!("{}: {names}", day.format("%d.%m"));
        if groups.len() > 5 {
            text.push_str(&format!(" и ещё {}", groups.len() - 5));
        }
        parts.push(text);
    }
    if affected.len() > 3 {
        parts.push(format!("ещё дат: {}", affected.len() - 3));
    }
    Some(parts.join("; "))
}

fn health(
    view: Option<&View>,
    state: &State,
    error: Option<&str>,
    today: Date,
    quiet: &Set<String>,
) -> Value {
    let status = &state.status;
    let fail = |reason: String| json!({"ok":false, "status":status, "reason":reason});
    let Some(view) = view else {
        return fail("расписание ещё не загружено".into());
    };
    if status != "ok" {
        return fail(format!("не обновляется: {}", error.unwrap_or(status)));
    }
    let snapshot = &view.context.snapshot;
    if let Some(summary) = unread_summary(snapshot, today, quiet) {
        return json!({"ok":false, "status":"stale", "reason":format!("не прочитаны дни: {summary}")});
    }
    let mut body = json!({"ok":true, "status":status});
    if let (Some(first), Some(last)) = (snapshot.dates.first(), snapshot.dates.last()) {
        if TIMETABLE.winter_break(today) && !(*first..=*last).contains(&today) {
            body["note"] = json!(format!("каникулы по {} включительно", TIMETABLE.break_end));
            return body;
        }
        if TIMETABLE.possible_break(today, *last) {
            body["note"] = json!(format!(
                "лист кончился {last}, нового нет — похоже, каникулы"
            ));
            return body;
        }
        if today.weekday() != chrono::Weekday::Sun && !(*first..=*last).contains(&today) {
            return fail(format!("лист покрывает {first}—{last}, а сегодня {today}"));
        }
    }
    let busy = view.busy.get(&today).copied().unwrap_or_default();
    if snapshot.dates.binary_search(&today).is_ok() && busy * 2 < view.fullest {
        return fail(format!(
            "сегодня пары вписаны у {busy} групп из {} — лист на сегодня не дописан или праздник",
            snapshot.groups.len()
        ));
    }
    if let Some(summary) = unread_summary(snapshot, today, &Set::new()) {
        body["note"] = json!(format!("не прочитаны дни известных групп: {summary}"));
    }
    body
}

#[test]
fn winter_break_allows_the_next_sheet_but_not_refresh_failures() {
    let dir = tempfile::tempdir().unwrap();
    let snapshot = json!({
        "generated":"2026-12-29T00:00:00Z",
        "snapshot":{"dates":["2027-01-11","2027-01-16"],"schedule":{},
            "groups":[{"id":"a","name":"А","column":2}]}
    });
    crate::service::write_json(dir.path(), "snapshot.json", &snapshot).unwrap();
    let view = Schedule::default().load(dir.path()).unwrap();
    let check = |date: &str, status: &str| {
        let state =
            serde_json::from_value(json!({"status":status,"min_build":0,"editing":false})).unwrap();
        health(
            Some(&view),
            &state,
            None,
            date.parse().unwrap(),
            &Set::new(),
        )["ok"]
            == true
    };
    assert!(!check("2026-12-28", "ok"));
    assert!(check("2026-12-29", "ok"));
    assert!(!check("2026-12-29", "stale"));
    assert!(check("2027-01-10", "ok"));
    assert!(check("2027-01-11", "ok"));
    assert!(!check("2027-01-18", "ok"));
}

impl View {
    fn meta(&self, live: &State, error: Option<String>, today: Date) -> Value {
        let context = &self.context;
        let snapshot = &context.snapshot;
        let compact = context.home_meta(live, today);
        let mut body = json!({
            "v":1, "gen":compact["gen"], "src":snapshot.sheet_title,
            "groups":snapshot.groups.len(), "status":compact["status"], "src_url":compact["src_url"],
        });
        let shown = self.published(today);
        if let (Some(first), Some(last)) = (shown.first(), shown.last()) {
            body["cov"] = json!([first, last]);
        }
        for field in ["checked", "calendar", "min", "since"] {
            if let Some(value) = compact.get(field) {
                body[field] = value.clone();
            }
        }
        if live.status != "ok" {
            if let Some(message) = error.filter(|s| !s.is_empty()) {
                body["err"] = json!(message);
            }
        } else if let Some(summary) = unread_summary(snapshot, today, &Set::new()) {
            body["err"] = json!(format!("не прочитаны дни: {summary}"));
        }
        if let Some(refresh) = compact.get("refresh") {
            body["refresh"] = refresh.clone();
        }
        if !snapshot.unread.is_empty() {
            let days: Set<_> = snapshot.unread.values().flat_map(|d| d.keys()).collect();
            body["unread"] = json!(days);
        }
        body
    }
}

impl Schedule {
    pub(crate) fn report(
        &self,
        config: &Config,
        path: &str,
        date: Option<&str>,
        headers: &HeaderMap,
    ) -> Response {
        let now = DateTime::<Utc>::from(SystemTime::now());
        let today = (now + Duration::hours(7)).date_naive();
        let (view, backup) = self.with_source(&config.directory);
        if path == "/healthz" {
            let (state, reason) = live(config, &Calendar::default(), view.is_some(), backup);
            let body = health(
                view.as_deref(),
                &state,
                reason.as_deref(),
                today,
                &config.quiet_groups,
            );
            let status = if body["ok"] == true {
                StatusCode::OK
            } else {
                StatusCode::SERVICE_UNAVAILABLE
            };
            return json_body(status, serde_json::to_vec(&body).unwrap());
        }
        let Some(view) = view else {
            if path == "/groups"
                && let Some(data) = read::<DirectoryOnly>(&config.directory, "snapshot.json")
                && !data.snapshot.groups.is_empty()
            {
                let stamp = data.generated.to_rfc3339_opts(SecondsFormat::Secs, true);
                return answer(
                    headers,
                    &json!({"v":1,"gen":stamp,"groups":data.snapshot.groups}),
                    true,
                );
            }
            return error(
                StatusCode::SERVICE_UNAVAILABLE,
                "расписание ещё не загружено",
            );
        };
        match path {
            "/meta" => {
                let (state, reason) = live(config, &self.calendar(&config.directory), true, backup);
                let mut body = view.meta(&state, reason, today);
                if let Some(notice) = notice(&config.directory, now) {
                    body["notice"] = notice;
                }
                answer(headers, &body, false)
            }
            "/groups" => view
                .group_list
                .get_or_init(|| {
                    let groups: Vec<_> = view
                        .context
                        .snapshot
                        .groups
                        .iter()
                        .map(|g| json!({"id":g.id,"name":g.name}))
                        .collect();
                    PreparedJson::new(&json!({"v":1,"gen":view.context.generated,"groups":groups}))
                })
                .response(headers, true),
            "/teachers" => view
                .teacher_list
                .get_or_init(|| PreparedJson::new(&view.teachers.list(&view.context.generated)))
                .response(headers, true),
            "/rooms" => {
                let day = match date {
                    None | Some("") => today,
                    Some(raw) => match Date::parse_from_str(raw, "%Y-%m-%d")
                        .or_else(|_| Date::parse_from_str(raw, "%Y%m%d"))
                    {
                        Ok(day) => day,
                        Err(_) => return error(StatusCode::BAD_REQUEST, "date — вида 2026-10-16"),
                    },
                };
                match view.rooms(today, day) {
                    Some(body) => answer(headers, &body, true),
                    None => error(StatusCode::NOT_FOUND, "этого дня в таблице нет"),
                }
            }
            _ => error(StatusCode::NOT_FOUND, "нет такого раздела"),
        }
    }
}
