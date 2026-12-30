use crate::{
    Date, Map, Set, Snapshot, api_schedule::teachers::Index, cell, groups::gid, input, re,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(untagged)]
pub(crate) enum Source {
    Sheet(String),
    Saved(Vec<Block>),
}

#[derive(Deserialize, Serialize)]
pub(crate) struct Block {
    date: Date,
    group: String,
    parts: Vec<Part>,
    #[serde(skip_deserializing)]
    events: Vec<Event>,
}

#[derive(Deserialize, Serialize)]
struct Part {
    text: String,
    place: String,
}

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Event {
    title: String,
    details: Vec<String>,
    time: String,
    place: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    links: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    audience: Vec<String>,
}

fn events(parts: &[Part]) -> Vec<Event> {
    let mut events = Vec::<Event>::new();
    let time = re!(
        r"^([01]?[0-9]|2[0-3])[:-]([0-5][0-9])(?:\s*[-–—]\s*(?:[01]?[0-9]|2[0-3])[:-][0-5][0-9])?(?:[,\s]+|$)"
    );
    for (i, part) in parts.iter().enumerate() {
        let mut lines = part
            .text
            .split([
                '\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}',
                '\u{2029}',
            ])
            .map(str::trim)
            .filter(|s| !s.is_empty());
        let mut place = part.place.trim();
        let clock = time.captures(place);
        // Время иногда стоит строкой ниже предмета, рядом с преподавателем.
        let below = place.is_empty()
            && parts.get(i + 1).is_some_and(|next| {
                time.is_match(next.place.trim())
                    && crate::cells::fio()
                        .find(next.text.trim().lines().next().unwrap_or_default())
                        .is_some_and(|m| m.start() == 0)
            });
        if events
            .last()
            .is_none_or(|e| (clock.is_some() || below) && !e.time.is_empty())
        {
            events.push(Event {
                title: lines.next().unwrap_or_default().into(),
                ..Event::default()
            });
        }
        let event = events.last_mut().unwrap();
        event.details.extend(lines.map(str::to_owned));
        if let Some(c) = clock {
            event.time = format!("{:0>2}:{}", &c[1], &c[2]);
            place = place[c.get(0).unwrap().end()..].trim();
        }
        if !place.is_empty() {
            if !event.place.is_empty() {
                event.place.push('\n');
            }
            event.place.push_str(place);
        }
    }
    events
}

fn sheet(text: &str) -> Result<Vec<Block>, String> {
    let rows = input::read_csv(text).map_err(|e| e.message)?;
    let date = re!(r"^([0-9]{2}\.[0-9]{2}\.[0-9]{4})(?:\s|$)");
    let (index, group_col) = rows
        .iter()
        .enumerate()
        .find_map(|(i, row)| {
            let col = row
                .iter()
                .position(|c| c.to_lowercase().contains("группа"))?;
            row.iter()
                .any(|c| date.is_match(c.trim()))
                .then_some((i, col))
        })
        .ok_or("нет шапки с группой и датами")?;
    let labels = rows.get(index + 1).map(Vec::as_slice).unwrap_or_default();
    let mut dates = Vec::new();
    let mut seen = Set::new();
    for (col, value) in rows[index].iter().enumerate().skip(group_col + 1) {
        if value.trim().is_empty() {
            continue;
        }
        let matched = date
            .captures(value.trim())
            .filter(|_| cell(labels, col + 1).to_lowercase().contains("аудитор"))
            .ok_or("неизвестная раскладка колонок даты")?;
        let day =
            Date::parse_from_str(&matched[1], "%d.%m.%Y").map_err(|_| "неверная дата экзамена")?;
        if !seen.insert(day) {
            return Err("повтор даты в шапке".into());
        }
        dates.push((col, day));
    }
    let mut group = "";
    let mut blocks: Map<(Date, &str), Vec<Part>> = Map::new();
    for row in rows.iter().skip(index + 2) {
        let name = cell(row, group_col).trim();
        if !name.is_empty() {
            if !re!(r"(?i)[А-ЯЁA-Z]+[-–]\d+").is_match(name) {
                return Err("неизвестное название группы".into());
            }
            group = name;
        }
        for &(col, day) in &dates {
            let text = cell(row, col).trim();
            let place = cell(row, col + 1).trim();
            if text.is_empty() && place.is_empty() {
                continue;
            }
            if group.is_empty() {
                return Err("запись без группы".into());
            }
            blocks.entry((day, group)).or_default().push(Part {
                text: text.into(),
                place: place.into(),
            });
        }
    }
    if blocks.is_empty() {
        return Err("нет записей".into());
    }
    Ok(blocks
        .into_iter()
        .map(|((date, group), parts)| Block {
            date,
            group: group.into(),
            parts,
            events: Vec::new(),
        })
        .collect())
}

pub(crate) fn parse(input: Source) -> Result<Vec<Block>, String> {
    let mut rows = match input {
        Source::Sheet(text) => sheet(&text)?,
        Source::Saved(rows) => rows,
    };
    for row in &mut rows {
        row.events = events(&row.parts);
    }
    Ok(rows)
}

fn url() -> &'static regex::Regex {
    re!(r#"(?i)https?://[^\s<>"«»]+"#)
}

fn links(event: &Event) -> Vec<String> {
    let mut links = Vec::new();
    for line in std::iter::once(&event.title)
        .chain(&event.details)
        .chain([&event.place])
    {
        for m in url().find_iter(line) {
            let link = m.as_str().trim_end_matches(['.', ',', ';', ')']).to_owned();
            if !links.contains(&link) {
                links.push(link);
            }
        }
    }
    links
}

pub(crate) fn payload(
    source: Option<String>,
    today: Date,
    snapshot: Option<&Snapshot>,
) -> Result<Value, String> {
    let mut rows = match source {
        Some(text) => parse(Source::Sheet(text))?,
        None => Vec::new(),
    };
    if rows.last().is_some_and(|r| r.date < today) {
        rows.clear();
    }
    let index = std::cell::LazyCell::new(|| snapshot.map(Index::new).unwrap_or_default());
    for row in &mut rows {
        let names: Set<_> = re!(r"\s+и\s+|[,;\n]")
            .split(&row.group)
            .map(str::trim)
            .filter(|n| !n.is_empty())
            .collect();
        let mut groups: Set<_> = names.iter().map(|n| format!("group:{}", gid(n))).collect();
        if let Some(snapshot) = snapshot {
            for g in &snapshot.groups {
                if names.contains(g.name.split('/').next().unwrap()) {
                    groups.insert(format!("group:{}", g.id));
                }
            }
        }
        for event in &mut row.events {
            event.links = links(event);
            if event.links.is_empty() {
                continue;
            }
            let mut audience = groups.clone();
            for name in event
                .details
                .iter()
                .flat_map(|line| line.split([',', ';']))
                .map(str::trim)
            {
                if re!(r"^[а-яёА-ЯЁ-]+(?:[ .]+[а-яёА-ЯЁ-]+){1,2}\.?$").is_match(name) {
                    audience.insert(format!("teacher:{}", gid(name)));
                    if let Some(full) = index.exam_teacher(name) {
                        audience.insert(format!("teacher:{full}"));
                    }
                }
            }
            event.audience = audience.into_iter().collect();
        }
    }
    Ok(json!({"v":1,"rows":rows}))
}

pub(crate) struct ExamLink {
    pub(crate) day: Date,
    pub(crate) title: String,
    pub(crate) time: String,
    pub(crate) audience: Vec<String>,
}

pub(crate) fn new_links(old: &Value, new: &Value, today: Date) -> Vec<ExamLink> {
    #[derive(Deserialize)]
    struct Linked {
        date: Date,
        group: String,
        events: Vec<Event>,
    }
    let (Ok(old), Ok(new)) = (
        Vec::<Block>::deserialize(&old["rows"]),
        Vec::<Linked>::deserialize(&new["rows"]),
    ) else {
        return Vec::new();
    };
    let title = |e: &Event| url().replace_all(&e.title, "").trim().to_owned();
    let mut known = Set::new();
    for row in old.into_iter().filter(|r| r.date >= today) {
        // В прежнем формате адрес оставался только в исходных ячейках.
        for event in events(&row.parts) {
            for link in links(&event) {
                known.insert((row.date, row.group.clone(), title(&event), link));
            }
        }
    }
    let mut added = Vec::new();
    for row in new.into_iter().filter(|r| r.date >= today) {
        for event in row.events {
            let name = title(&event);
            if event
                .links
                .into_iter()
                .any(|link| !known.contains(&(row.date, row.group.clone(), name.clone(), link)))
            {
                added.push(ExamLink {
                    day: row.date,
                    title: name,
                    time: event.time,
                    audience: event.audience,
                });
            }
        }
    }
    added
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ranges_and_times_below_subjects_keep_exam_links_separate() {
        let date = "2027-01-11".parse().unwrap();
        for pair in [
            "А-101,\"Физика\nРомб Р.Р.\",9:05-10:35 403\n,\"Биология\nСпектр С.С.\",11:20–12:50 https://example.invalid/b",
            "А-101,Физика,\n,Ромб Р.Р.,9-05 403\n,Биология,\n,Спектр С.С.,11:20 https://example.invalid/b",
            "А-101,Физика,9:05 403\n,Ромб Р.Р.,\n,\"Биология\nСпектр С.С.\",11:20 https://example.invalid/b",
        ] {
            let csv = format!("Группа,11.01.2027,\n,Предмет,Аудитория\n{pair}");
            let data = payload(Some(csv), date, None).unwrap();
            let events = data["rows"][0]["events"].as_array().unwrap();
            assert_eq!(events.len(), 2);
            assert_eq!(events[0]["time"], "09:05");
            assert_eq!(events[0]["place"], "403");
            assert_eq!(events[0]["details"], json!(["Ромб Р.Р."]));
            assert!(events[0].get("links").is_none());
            assert_eq!(events[1]["title"], "Биология");
            assert_eq!(events[1]["time"], "11:20");
            assert_eq!(events[1]["links"], json!(["https://example.invalid/b"]));
            assert_eq!(
                events[1]["audience"],
                json!(["group:a-101", "teacher:spektr-s-s"])
            );
        }
    }

    #[test]
    fn full_name_under_a_timed_subject_belongs_to_that_subject() {
        let csv = "Группа,11.01.2027,\n,Предмет,Аудитория\nА-101,Физика,9:05\n,Ромб Р.Р.,\n,\"Биология\nСпектр Сергей Сергеевич\",11:20";
        let rows = parse(Source::Sheet(csv.into())).unwrap();
        let events = &rows[0].events;
        assert_eq!(events[0].details, ["Ромб Р.Р."]);
        assert_eq!(events[1].title, "Биология");
        assert_eq!(events[1].details, ["Спектр Сергей Сергеевич"]);
    }

    #[test]
    fn legacy_parts_and_delayed_clock_match_the_sheet() {
        let text = "Группа,21.12.2026,\n,Предмет,Аудитория\nА-123,Физика,\n,Лектор,\"9-05, дистанционно\"\n,Химия,10:20";
        let rows = parse(Source::Sheet(text.into())).unwrap();
        assert_eq!(rows[0].events.len(), 2);
        let first = &rows[0].events[0];
        assert_eq!(first.details, ["Лектор"]);
        assert_eq!(first.time, "09:05");
        assert_eq!(first.place, "дистанционно");
        let mut saved = serde_json::to_value(&rows).unwrap();
        saved[0].as_object_mut().unwrap().remove("events");
        let restored = parse(serde_json::from_value(saved).unwrap()).unwrap();
        assert_eq!(
            serde_json::to_value(rows).unwrap(),
            serde_json::to_value(restored).unwrap()
        );
    }
    #[test]
    fn bad_header_or_group_never_yields_a_partial_schedule() {
        for text in [
            "Группа,21.12.2026,,21.12.2026,\n,,аудитория,,аудитория\nА-1,А,,Б,",
            "Группа,31.02.2026,\n,,аудитория\nА-1,А,",
            "Группа,21.12.2026,\n,,аудитория\n,Физика,",
            "Группа,21.12.2026,\n,,аудитория\nА-1,А,\nИтого,Б,",
        ] {
            assert!(sheet(text).is_err());
        }
    }
}
