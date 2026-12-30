use super::{Lines, now, subject};
use crate::Date;
use chrono::{Datelike, Duration, NaiveDateTime};
use serde_json::{Value, json};

pub(super) fn origin() -> String {
    format!(
        "https://{}",
        std::env::var("WHENSCLASS_DOMAIN").unwrap_or_else(|_| "kogda-para-nsk.ru".into())
    )
}

pub(super) struct Job {
    pub sub: Value,
    pub payload: Value,
    pub ttl: i64,
    pub deadline: Option<NaiveDateTime>,
}

impl Job {
    pub fn expired(&self, delay: i64) -> bool {
        self.deadline
            .is_some_and(|end| now() + Duration::seconds(delay) >= end)
    }
}

pub(super) fn day_label(day: Date) -> String {
    let short =
        ["пн", "вт", "ср", "чт", "пт", "сб", "вс"][day.weekday().num_days_from_monday() as usize];
    let month = [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ][day.month0() as usize];
    format!("{short}, {} {month}", day.day())
}

pub(super) fn message(
    sub: &Value,
    tag: &str,
    title: &str,
    body: &str,
    mut data: Value,
    query: &str,
    ttl: i64,
) -> Job {
    let site = if sub["site"] == "tested" {
        "tested/"
    } else {
        ""
    };
    data["t"] = json!(tag);
    if matches!(tag, "lesson" | "digest") {
        let (kind, id) = subject(sub);
        data["who"] = json!(format!("{kind}:{id}"));
    }
    let payload = json!({"web_push":8030,"notification":{"title":title,"body":body,
        "navigate":format!("{}/{site}{query}",origin()),"tag":tag,"data":data},"mutable":true});
    Job {
        sub: sub.clone(),
        payload,
        ttl,
        deadline: None,
    }
}

pub(super) fn hello(sub: &Value) -> Job {
    let mut kinds = vec![];
    if sub["changes"] == true {
        kinds.push("отмены и замены на сегодня и завтра")
    }
    if sub["remind"].as_i64().is_some_and(|v| v > 0) {
        kinds.push("напоминания о паре")
    }
    let only_digest = kinds.is_empty();
    if sub["digest"].as_i64().is_some_and(|v| v > 0) {
        kinds.push("сводка о завтрашнем дне")
    }
    let verb = if only_digest {
        "будет"
    } else {
        "будут"
    };
    message(
        sub,
        "hello",
        "Уведомления включены",
        &format!("Сюда {verb} приходить {}.", kinds.join(" и ")),
        json!({}),
        "",
        3600,
    )
}

pub(super) fn gone(sub: &Value) -> Job {
    let (kind, id) = subject(sub);
    let (title, what) = if kind == "teacher" {
        ("Вас больше нет в таблице", "себя")
    } else {
        ("Группы больше нет в таблице", "группу")
    };
    let who = format!("{kind}:{id}");
    let query = url::form_urlencoded::Serializer::new("?gone=1".to_string())
        .append_pair("who", &who)
        .finish();
    message(
        sub,
        "gone",
        title,
        &format!("Откройте сайт и выберите {what} заново: до этого уведомлений не будет."),
        json!({"who":who}),
        &query,
        7 * 86400,
    )
}

pub(super) fn extras_gone(sub: &Value, names: Vec<&str>) -> Job {
    let labels = names
        .iter()
        .map(|name| name.chars().take(64).collect::<String>())
        .collect::<Vec<_>>()
        .join(", ");
    let (title, body) = if names.len() == 1 {
        (
            format!("Группы {labels} сейчас нет в таблице"),
            "Если группу переименовали, выберите её заново в настройках.",
        )
    } else {
        (
            format!("Групп {labels} сейчас нет в таблице"),
            "Если группы переименовали, выберите их заново в настройках.",
        )
    };
    message(sub, "extras-gone", &title, body, json!({}), "", 7 * 86400)
}

pub(super) fn changes(sub: &Value, lines: &Lines, now: NaiveDateTime) -> Job {
    let (kind, id) = subject(sub);
    let mut days = vec![];
    let mut texts = vec![];
    for (day, line) in lines {
        days.push(*day);
        texts.push(
            line.split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
                .chars()
                .take(300)
                .collect::<String>(),
        );
    }
    let end = days
        .iter()
        .max()
        .and_then(|d| d.succ_opt())
        .and_then(|d| d.and_hms_opt(0, 0, 0))
        .unwrap_or(now);
    let ttl = (end - now).num_seconds().max(60);
    let (tag, title, query) = if texts
        .iter()
        .all(|text| text.starts_with("Ссылка на экзамен · "))
    {
        ("exam-link", "Ссылка на экзамен", "#exams")
    } else {
        ("changes", "Расписание изменилось", "")
    };
    loop {
        let job = message(
            sub,
            tag,
            title,
            &texts.join("\n"),
            json!({"days":days,"who":format!("{kind}:{id}")}),
            query,
            ttl,
        );
        if days.len() <= 1 || job.payload.to_string().len() <= 3000 {
            return job;
        }
        texts.pop();
        days.pop();
    }
}
