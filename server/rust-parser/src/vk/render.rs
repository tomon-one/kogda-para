use crate::{Date, re};
use chrono::{Datelike, Duration, NaiveDateTime, Weekday};
use serde_json::Value;

pub(super) fn field<'a>(item: &'a Value, key: &str) -> &'a str {
    item[key].as_str().unwrap_or_default()
}

pub(super) fn items(value: &Value) -> &[Value] {
    value.as_array().map(Vec::as_slice).unwrap_or_default()
}

pub(super) fn span(value: &Value) -> String {
    items(value)
        .iter()
        .filter_map(Value::as_str)
        .collect::<Vec<_>>()
        .join("–")
}

pub(super) fn truncate(text: &str, limit: usize) -> String {
    if text.chars().nth(limit).is_some() {
        let prefix: String = text.chars().take(limit - 1).collect();
        format!("{}…", prefix.trim_end())
    } else {
        text.to_owned()
    }
}

pub(super) fn message(blocks: Vec<Vec<String>>, notice: Option<&str>) -> String {
    let mut lines = vec![];
    if let Some(text) = notice {
        lines.push(format!("Важно: {text}"));
    }
    for block in blocks {
        if !lines.is_empty() {
            lines.push(String::new());
        }
        lines.extend(block);
    }
    lines.push(String::new());
    let source = "Источник: kogda-para-nsk.ru";
    let mut length: usize =
        lines.iter().map(|s| s.chars().count() + 1).sum::<usize>() + source.chars().count();
    // При нехватке места первыми убираем ссылки и пары в конце, сохраняя заголовки.
    let mut cut = false;
    if length > 4096 {
        for i in (0..lines.len()).rev() {
            if re!(r"^(?:\d+\)\s|https?://)").is_match(&lines[i]) {
                length -= lines.remove(i).chars().count() + 1;
                cut = true;
                if length + 2 <= 4096 {
                    break;
                }
            }
        }
    }
    if cut {
        lines.push("…".into());
    }
    lines.push(source.into());
    truncate(&lines.join("\n"), 4096)
}

fn weekday(day: Date) -> &'static str {
    ["пн", "вт", "ср", "чт", "пт", "сб", "вс"][day.weekday().num_days_from_monday() as usize]
}

fn unread(lines: &mut Vec<String>, entry: &Value, teacher: bool) {
    match field(entry, "un") {
        "kept" => lines.push("Не прочитан, показано прежнее".into()),
        "missing" if teacher && !items(&entry["l"]).is_empty() => {
            lines.push("День прочитан частично".into());
            let kept = items(&entry["uk"]);
            if !kept.is_empty() {
                lines.push(format!("Прежние пары: {}", names(kept)));
            }
        }
        "missing" => lines.push("Не прочитан".into()),
        _ => {}
    }
}

fn names(values: &[Value]) -> String {
    values
        .iter()
        .filter_map(Value::as_str)
        .collect::<Vec<_>>()
        .join(", ")
}

fn lesson(row: &Value, bells: &Value, lines: &mut Vec<String>) {
    let number = &row["n"];
    let mut line = format!("{number}) ");
    let time = span(&bells[number.to_string()]);
    if !time.is_empty() {
        line.push_str(&time);
        line.push(' ');
    }
    line.push_str(field(row, "s"));
    if let Some(kind) = row["k"].as_str().filter(|s| !s.is_empty()) {
        line.push_str(&format!(" ({kind})"));
    }
    let mut parts = vec![line];
    let room = field(row, "r");
    if row["o"] == 1 {
        parts.push("онлайн".into());
        if !room.is_empty() {
            parts.push(room.into());
        }
    } else if !room.is_empty() {
        parts.push(format!("каб. {room}"));
    }
    let teachers = names(items(&row["t"]));
    if !teachers.is_empty() {
        parts.push(teachers);
    }
    if let Some(group) = row["gr"].as_str() {
        parts.push(group.into());
    }
    if row["x"] == 1 {
        parts.push("отменена".into());
    }
    if let Some(comment) = row["c"].as_str() {
        parts.push(comment.into());
    }
    lines.push(parts.join(" · "));
    if let Some(url) = row["u"].as_str() {
        lines.push(url.into());
    }
}

fn exams(data: &Value, now: NaiveDateTime, teacher: bool, blocks: &mut Vec<Vec<String>>) {
    blocks.push(vec!["Ближайшие экзамены".into()]);
    let mut first_unread = None;
    let minute = now.format("%H:%M").to_string();
    for entry in items(&data["days"]) {
        let Ok(day) = field(entry, "d").parse::<Date>() else {
            continue;
        };
        if entry.get("un").is_some() {
            first_unread.get_or_insert(day);
        }
        if !teacher && entry["un"] == "missing" {
            continue;
        }
        let bells = entry.get("bl").unwrap_or(&data["bells"]);
        let mut rows: Vec<_> = items(&entry["l"])
            .iter()
            .filter(|row| {
                let times = &bells[row["n"].to_string()];
                row["x"] != 1
                    && ["s", "k"]
                        .iter()
                        .any(|key| re!(r"(?i)(?:^|[\s(])экзамен\)?\s*$").is_match(field(row, key)))
                    && !(day == now.date()
                        && times[1].as_str().is_some_and(|end| end <= minute.as_str()))
            })
            .collect();
        if rows.is_empty() {
            continue;
        }
        rows.sort_by_key(|row| row["n"].as_u64());
        let mut lines = vec![format!("{}, {}", weekday(day), day.format("%d.%m"))];
        unread(&mut lines, entry, teacher);
        for row in rows {
            lesson(row, bells, &mut lines);
        }
        blocks.push(lines);
    }
    if blocks.len() == 2 {
        blocks.push(vec!["Ближайшие экзамены не указаны.".into()]);
    }
    if let Some(day) = first_unread {
        blocks.insert(
            2,
            vec![format!(
                "Расписание может быть неполным: {} не прочитано",
                day.format("%d.%m")
            )],
        );
    }
}

pub(super) fn schedule(
    data: &Value,
    now: NaiveDateTime,
    view: &str,
    notice: Option<&str>,
) -> String {
    let mut blocks = vec![vec![field(data, "gn").into()]];
    let teacher = data["kind"] == "teacher";
    if view == "exams" {
        exams(data, now, teacher, &mut blocks);
        return message(blocks, notice);
    }
    for (offset, key, title) in [(0, "today", "Сегодня"), (1, "tomorrow", "Завтра")] {
        if view != "both" && view != key {
            continue;
        }
        let day = now.date() + Duration::days(offset);
        let date = day.to_string();
        let entry = items(&data["days"]).iter().find(|d| d["d"] == date);
        let mut lines = vec![format!(
            "{title}, {} {}.{}",
            weekday(day),
            day.day(),
            day.month()
        )];
        if day.weekday() == Weekday::Sun
            && entry
                .is_none_or(|d| items(&d["l"]).is_empty() && d["st"].is_null() && d["un"].is_null())
        {
            lines.push("Выходной".into());
        } else if let Some(entry) = entry {
            match field(entry, "st") {
                "practice" => lines.push("Практика".into()),
                "session" => lines.push("Сессия".into()),
                "holidays" => lines.push("Каникулы".into()),
                _ => {}
            }
            unread(&mut lines, entry, teacher);
            if teacher || entry["un"] != "missing" {
                for row in items(&entry["l"]) {
                    lesson(row, entry.get("bl").unwrap_or(&data["bells"]), &mut lines);
                }
            }
            if lines.len() == 1 {
                lines.push("Пар нет".into());
            }
        } else {
            lines.push("Расписание ещё не опубликовано".into());
        }
        blocks.push(lines);
    }
    message(blocks, notice)
}
