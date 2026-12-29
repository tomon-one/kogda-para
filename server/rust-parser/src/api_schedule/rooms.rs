use super::Context;
use crate::{Date, Days, Lesson, Map, Set, Snapshot, re};
use chrono::{Datelike, Duration};
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::HashMap;

const BUILDINGS: [&str; 3] = ["Главный корпус", "Вход 2", "Восход"];

pub(crate) fn location(raw: &str) -> Option<(&'static str, String)> {
    room(raw).map(|(index, name)| (BUILDINGS[index], name))
}

fn room(raw: &str) -> Option<(usize, String)> {
    let name = raw.trim();
    if re!(r"(?i)^\d{2,3}(?:/\d)?[А-ЯA-Z]?$").is_match(name) {
        let entrance = re!(r"(?i)^55(?:/\d)?[А-ЯA-Z]?$").is_match(name);
        return Some((usize::from(entrance), name.to_uppercase()));
    }
    let captures = re!(r"(?i)^Восход\s+(\d{3})$").captures(name)?;
    Some((2, format!("Восход {}", &captures[1])))
}

fn digits(room: &str) -> String {
    room.split('/')
        .next()
        .unwrap_or_default()
        .chars()
        .filter(char::is_ascii_digit)
        .collect()
}

pub(crate) fn buildings(snapshot: &Snapshot) -> Vec<Value> {
    let mut rooms: [Vec<String>; 3] = Default::default();
    let mut seen = HashMap::new();
    for days in snapshot.schedule.values() {
        for (day, lessons) in days {
            for lesson in lessons.iter().filter(|l| !l.online) {
                let Some(raw) = &lesson.room else {
                    continue;
                };
                let Some((index, name)) = room(raw) else {
                    continue;
                };
                // Один поток у нескольких групп считается одной встречей аудитории.
                let slot = (*day, lesson.number);
                let first = seen.entry((index, name.clone())).or_insert(Some(slot));
                if first.is_some_and(|s| s != slot) {
                    rooms[index].push(name);
                    *first = None;
                }
            }
        }
    }
    let mut buildings = vec![];
    for (name, mut list) in BUILDINGS.into_iter().zip(rooms) {
        if list.is_empty() {
            continue;
        }
        list.sort_by_cached_key(|r| (digits(r).parse::<u16>().unwrap_or_default(), r.clone()));
        let rooms: Vec<_> = list
            .into_iter()
            .map(|r| {
                let digits = digits(&r);
                let floor = if digits.len() == 3 { &digits[..1] } else { "" };
                json!({"room":r,"floor":floor})
            })
            .collect();
        buildings.push(json!({"name":name,"rooms":rooms}));
    }
    buildings
}

#[derive(Serialize)]
struct Entry<'a> {
    g: String,
    s: &'a str,
    t: &'a [String],
    #[serde(skip)]
    subject: String,
    #[serde(skip)]
    groups: Set<&'a str>,
}

fn add<'a>(entries: &mut Vec<Entry<'a>>, group: &'a str, lesson: &'a Lesson) {
    let subject = lesson
        .subject
        .trim_matches([' ', '.', ',', ';'])
        .to_lowercase();
    if let Some(entry) = entries
        .iter_mut()
        .find(|e| e.subject == subject && e.t == lesson.teachers)
    {
        if entry.groups.insert(group) {
            entry.g.push_str(", ");
            entry.g.push_str(group);
        }
    } else {
        entries.push(Entry {
            g: group.to_owned(),
            s: &lesson.subject,
            t: &lesson.teachers,
            subject,
            groups: Set::from([group]),
        });
    }
}

fn clash(entries: &[Entry<'_>]) -> bool {
    entries.iter().enumerate().any(|(i, a)| {
        entries[i + 1..].iter().any(|b| {
            if !a.groups.is_disjoint(&b.groups) {
                return false;
            }
            if a.t.is_empty() && b.t.is_empty() {
                return a.subject != b.subject;
            }
            a.t.iter().any(|t| !b.t.contains(t)) || b.t.iter().any(|t| !a.t.contains(t))
        })
    })
}

impl Context {
    pub(crate) fn rooms(
        &self,
        today: Date,
        mut day: Date,
        busy: &Days<usize>,
        fullest: usize,
        buildings: &[Value],
    ) -> Option<Value> {
        let shown = self.sheet(today, busy, fullest);
        if shown.binary_search(&day).is_err() {
            if day != today {
                return None;
            }
            day = *shown.iter().find(|d| **d > today)?;
        }
        let snapshot = &self.snapshot;
        let names: HashMap<_, _> = snapshot
            .groups
            .iter()
            .map(|g| (g.id.as_str(), g.name.as_str()))
            .collect();
        let ids: HashMap<_, _> = snapshot
            .groups
            .iter()
            .map(|g| (g.name.as_str(), g.id.as_str()))
            .collect();
        let unread = |id: &str| {
            snapshot
                .unread
                .get(id)
                .is_some_and(|d| d.contains_key(&day))
        };
        let mut missing = Vec::new();
        let mut occupied: Map<u8, Map<String, Vec<Entry<'_>>>> = Map::new();
        for (id, days) in &snapshot.schedule {
            let group = names.get(id.as_str()).copied().unwrap_or(id);
            if let Some(base) = re!(r"^(.+?)\s*/\s*\d+$")
                .captures(group)
                .and_then(|c| ids.get(&c[1]))
                && days.get(&day) == snapshot.schedule.get(*base).and_then(|d| d.get(&day))
                && unread(id) == unread(base)
            {
                continue;
            }
            if unread(id) {
                missing.push(group);
                continue;
            }
            for lesson in days
                .get(&day)
                .into_iter()
                .flatten()
                .filter(|l| !l.online && !l.cancelled)
            {
                if let Some((_, r)) = lesson.room.as_deref().and_then(room) {
                    add(
                        occupied
                            .entry(lesson.number)
                            .or_default()
                            .entry(r)
                            .or_default(),
                        group,
                        lesson,
                    );
                }
            }
        }
        // Для выбора аудитории важны и сами номера пар, даже когда время обычное.
        let bells = snapshot
            .bells
            .get(&day)
            .filter(|grid| !grid.is_empty())
            .unwrap_or_else(|| super::TIMETABLE.bells_on(day));
        let mut body = json!({"date":day,"bells":bells,"buildings":buildings});
        if !occupied.is_empty() {
            body["busy"] = json!(occupied);
            let mut clashes = vec![];
            for (n, rooms) in &occupied {
                for (r, entries) in rooms {
                    if clash(entries) {
                        clashes.push(json!({"n":n,"room":r,"lessons":entries}));
                    }
                }
            }
            if !clashes.is_empty() {
                body["clashes"] = json!(clashes);
            }
        }
        if !missing.is_empty() {
            missing.sort_unstable();
            body["unread"] = json!(missing);
        }
        let days: Vec<_> = shown.iter().filter(|d| **d >= today).take(7).collect();
        body["days"] = json!(days);
        let monday = today - Duration::days(today.weekday().num_days_from_monday().into());
        let late = snapshot
            .groups
            .iter()
            .filter(|g| {
                snapshot
                    .schedule
                    .get(&g.id)
                    .is_some_and(|d| d.range(monday..).any(|(_, ls)| !ls.is_empty()))
                    && self
                        .edge(&g.id, today, true, shown)
                        .is_some_and(|last| last < day)
            })
            .count();
        if late > 0 {
            body["unpublished"] = json!(late);
        }
        Some(body)
    }
}
