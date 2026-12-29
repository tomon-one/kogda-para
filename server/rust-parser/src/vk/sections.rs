use super::{
    Reply, button, day_buttons, normalize,
    render::{field, items, message, span},
};
use crate::{Date, Set, api_schedule::rooms::location, http_schedule::View};
use chrono::{Duration, NaiveDateTime};
use serde_json::Value;

fn incomplete(data: &Value) -> bool {
    !items(&data["unread"]).is_empty() || data["unpublished"].as_u64().unwrap_or(0) > 0
}

fn room_card(data: &Value, day: Date, building: &str, room: &str, notice: Option<&str>) -> String {
    let mut blocks = vec![vec![format!(
        "Аудитория {room} · {building} · {}",
        day.format("%d.%m")
    )]];
    if data.is_null() {
        blocks.push(vec!["Расписание на этот день ещё не опубликовано.".into()]);
        return message(blocks, notice);
    }
    if incomplete(data) {
        blocks.push(vec![
            "У части групп расписание неполное. Занятость может быть неполной.".into(),
        ]);
    }
    let mut lines = vec![];
    if let Some(busy) = data["busy"].as_object() {
        for (number, rooms) in busy {
            let time = span(&data["bells"][number]);
            for entry in items(&rooms[room]) {
                let fields = [time.as_str(), field(entry, "s"), field(entry, "g")]
                    .into_iter()
                    .chain(items(&entry["t"]).iter().filter_map(Value::as_str))
                    .filter(|s| !s.is_empty())
                    .collect::<Vec<_>>();
                lines.push(format!("{number}) {}", fields.join(" · ")));
            }
        }
    }
    if lines.is_empty() {
        let known = items(&data["buildings"])
            .iter()
            .any(|b| items(&b["rooms"]).iter().any(|r| r["room"] == room));
        lines.push(
            if known {
                "Занятия в этой аудитории на день не указаны."
            } else {
                "Аудитория в расписании не найдена."
            }
            .into(),
        );
    }
    blocks.push(lines);
    message(blocks, notice)
}

fn overview(data: &Value, day: Date, slot: &str, notice: Option<&str>) -> String {
    let date = day.format("%d.%m");
    let time = span(&data["bells"][slot]);
    if time.is_empty() {
        return format!("Этой пары нет в расписании звонков на {date}.");
    }
    let mut blocks = vec![vec![format!("Аудитории · {date} · {slot}-я пара · {time}")]];
    let partial = incomplete(data);
    if partial {
        blocks.push(vec![
            "У части групп расписание неполное. Свободные аудитории не подтверждены.".into(),
        ]);
    }
    let busy = &data["busy"][slot];
    let mut listed = Set::new();
    let buildings = items(&data["buildings"]);
    for b in buildings {
        let mut lines = vec![field(b, "name").to_owned()];
        let mut free = vec![];
        let mut occupied = vec![];
        for item in items(&b["rooms"]) {
            let room = field(item, "room");
            listed.insert(room);
            if busy.get(room).is_some() {
                occupied.push(room);
            } else {
                free.push(room);
            }
        }
        let list = |v: Vec<&str>| {
            if v.is_empty() {
                "—".to_owned()
            } else {
                v.join(", ")
            }
        };
        if !partial {
            lines.push(format!("Свободные аудитории: {}", list(free)));
        }
        lines.push(format!("Заняты: {}", list(occupied)));
        blocks.push(lines);
    }
    let others: Vec<_> = busy
        .as_object()
        .into_iter()
        .flat_map(|m| m.keys())
        .map(String::as_str)
        .filter(|r| !listed.contains(r))
        .collect();
    if !others.is_empty() {
        blocks.push(vec![format!(
            "Другие занятые аудитории: {}",
            others.join(", ")
        )]);
    } else if buildings.is_empty() {
        blocks.push(vec!["На эту пару данных об аудиториях нет.".into()]);
    }
    message(blocks, notice)
}

pub(super) fn rooms(
    data: &View,
    now: NaiveDateTime,
    kind: &str,
    view: &str,
    subject: &str,
    notice: Option<&str>,
) -> Reply {
    let today = now.date();
    let mut day = today + Duration::days(i64::from(view == "tomorrow"));
    let mut slot = "";
    if kind == "rooms" && view == "rooms" {
        let (date, n) = subject.split_once('/').unwrap_or((subject, ""));
        day = date.parse().unwrap_or(today);
        slot = n;
    }
    let days = data.published(today);
    let card = kind == "room" && !subject.is_empty();
    // Старая кнопка всегда указывает на конкретный день и номер пары.
    if !card
        && kind != "rooms"
        && let Some(&next) = days.iter().find(|d| **d >= day)
    {
        day = next;
    }
    let body = if days.binary_search(&day).is_ok() {
        data.rooms(today, day)
    } else {
        None
    };
    if card {
        let Some((building, room)) = location(subject) else {
            return Reply::plain("Напишите «аудитория 305» или «аудитория Восход 222».");
        };
        let text = room_card(
            body.as_ref().unwrap_or(&Value::Null),
            day,
            building,
            &room,
            notice,
        );
        return Reply::buttons(text, "room", &room);
    }
    let mut rows = vec![day_buttons("rooms", "-")];
    let text = if let Some(body) = body
        && let Some(bells) = body["bells"].as_object()
        && !bells.is_empty()
    {
        let mut numbers: Vec<_> = bells.keys().map(String::as_str).collect();
        numbers.sort_by_key(|s| s.parse::<u8>().unwrap_or_default());
        let minute = now.format("%H:%M").to_string();
        let current = if slot.is_empty() {
            numbers
                .iter()
                .copied()
                .find(|&n| {
                    day == today && bells[n][1].as_str().is_some_and(|s| s > minute.as_str())
                })
                .unwrap_or(numbers[0])
        } else {
            slot
        };
        for chunk in numbers.chunks(3) {
            rows.push(
                chunk
                    .iter()
                    .map(|n| {
                        button(
                            "rooms",
                            &format!("{n}-я пара"),
                            "rooms",
                            &format!("{day}/{n}"),
                        )
                    })
                    .collect(),
            );
        }
        overview(&body, day, current, notice)
    } else {
        "Расписание аудиторий на этот день ещё не опубликовано.".into()
    };
    Reply::with_rows(text, rows)
}

fn slot_time(slot: &Value, today: Date) -> Option<String> {
    let start = field(slot, "from").parse::<Date>().ok()?;
    let end = field(slot, "to").parse::<Date>().ok()?;
    if end < today {
        return None;
    }
    let mut text = start.format("%d.%m").to_string();
    if end != start {
        text.push_str(&format!("–{}", end.format("%d.%m")));
    }
    let time = field(slot, "time");
    if !time.is_empty() {
        text.push_str(&format!(" · {time}"));
    }
    Some(text)
}

pub(super) fn retakes(
    data: Option<&Value>,
    today: Date,
    notice: Option<&str>,
    query: &str,
    teacher: Option<&Value>,
) -> String {
    let Some(data) = data else {
        return "График пересдач ещё не загружен.".into();
    };
    let page = if query.len() <= 5 && query.bytes().all(|c| c.is_ascii_digit()) {
        query.parse::<usize>().ok()
    } else {
        None
    };
    let key = if page.is_some() {
        String::new()
    } else {
        normalize(query)
    };
    let teacher_name = teacher.map(|t| normalize(field(t, "gn")));
    let selected = |name: &str, id: &Value| match teacher {
        Some(t) if !id.is_null() => *id == t["g"],
        Some(_) => teacher_name.as_deref() == Some(name),
        None => name.contains(&key),
    };
    let entries = items(&data["rows"]);
    let mut rows = vec![];
    let mut targets = Set::new();
    let expired = !entries.is_empty()
        && entries.iter().all(|row| {
            let slots = items(&row["slots"]);
            !slots.is_empty()
                && slots
                    .iter()
                    .all(|s| field(s, "to").parse::<Date>().is_ok_and(|d| d < today))
        });
    if !expired {
        for redirect in items(&data["redirects"]) {
            let to = field(redirect, "to");
            for (i, name) in items(&redirect["teachers"]).iter().enumerate() {
                if let Some(name) = name.as_str()
                    && selected(&normalize(name), &redirect["teacher_ids"][i])
                {
                    targets.insert(normalize(to));
                    rows.push(vec![format!("{name} · Долги принимает {to}")]);
                }
            }
        }
    }
    for entry in entries {
        let name = field(entry, "teacher");
        let normalized = normalize(name);
        if !selected(&normalized, &entry["teacher_id"]) && !targets.contains(&normalized) {
            continue;
        }
        let slots = items(&entry["slots"]);
        let mut lines = vec![name.to_owned()];
        if slots.is_empty() {
            lines.extend(["dates", "time"].map(|k| field(entry, k).to_owned()));
        } else {
            lines.extend(slots.iter().filter_map(|s| slot_time(s, today)));
            if lines.len() == 1 {
                continue;
            }
        }
        lines.push(field(entry, "room").to_owned());
        lines.retain(|line| !line.is_empty());
        rows.push(lines);
    }
    let mut blocks = vec![vec!["Пересдачи".into()]];
    let search = teacher.is_some() || !key.is_empty();
    if rows.is_empty() {
        blocks.push(vec![
            if search {
                "По этому запросу пересдачи не найдены."
            } else {
                "Ближайшие пересдачи не указаны."
            }
            .into(),
        ]);
    } else if search {
        blocks.extend(rows);
    } else {
        let pages = rows.len().div_ceil(6);
        let page = page.unwrap_or(1).clamp(1, pages);
        blocks.extend(rows.into_iter().skip((page - 1) * 6).take(6));
        if pages > 1 {
            let next = page % pages + 1;
            blocks.push(vec![format!(
                "Страница {page} из {pages}. Напишите «пересдачи {next}» для перехода."
            )]);
        }
    }
    if !search {
        blocks.push(vec![
            "Поиск по фамилии: напишите «пересдачи Фамилия».".into(),
        ]);
    }
    message(blocks, notice)
}
