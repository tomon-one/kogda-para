use crate::{Date, Days, Map, Set, cell, groups, input, re, sections};
use serde::{Deserialize, Serialize};

#[derive(Serialize)]
pub struct Pair {
    teacher: String,
    pub(crate) day: Date,
    pub(crate) number: u32,
    pub(crate) subject: String,
    room: String,
    pub(crate) group: String,
}

pub fn parse(text: &str) -> Result<Vec<Pair>, String> {
    let rows = input::read_csv(text).map_err(|error| error.message)?;
    let (head, teacher_col) = rows
        .iter()
        .enumerate()
        .find_map(|(i, row)| {
            row.windows(2)
                .position(|cells| cells[0].trim() == "Преподаватель" && cells[1].trim() == "Пара")
                .map(|col| (i, col))
        })
        .ok_or("лист преподавателей: нет заголовка")?;
    let mut dates = Vec::new();
    for (col, value) in rows[head].iter().enumerate() {
        if let Some(parts) = re!(r"^(\d{2})\.(\d{2})\.(\d{4})").captures(value.trim()) {
            let year = input::decimal(&parts[3]).ok_or("неверный год")? as i32;
            let day = Date::from_ymd_opt(
                year,
                input::decimal(&parts[2]).unwrap_or(0),
                input::decimal(&parts[1]).unwrap_or(0),
            )
            .filter(|_| year > 0)
            .ok_or("неверная дата")?;
            dates.push((col, day));
        }
    }
    if dates.is_empty() {
        return Err("в заголовке нет дат".into());
    }
    let clean = |s: &str| s.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut teacher = String::new();
    let mut pairs = Vec::new();
    for (i, row) in rows.iter().enumerate().skip(head + 1) {
        let name = clean(cell(row, teacher_col));
        if !name.is_empty() {
            teacher = name;
        }
        let number = cell(row, teacher_col + 1).trim();
        if teacher.is_empty() || number.is_empty() {
            continue;
        }
        if !number.is_ascii() {
            return Err("номер требует сверки".into());
        }
        if !number.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let number = input::decimal(number).ok_or("слишком большой номер")?;
        for &(col, day) in &dates {
            let subject = clean(cell(row, col));
            if !subject.is_empty() {
                pairs.push(Pair {
                    teacher: teacher.clone(),
                    day,
                    number,
                    subject,
                    room: clean(cell(row, col + 3)),
                    group: rows
                        .get(i + 1)
                        .map_or_else(String::new, |r| clean(cell(r, col))),
                });
            }
        }
    }
    Ok(pairs)
}

#[derive(Deserialize)]
pub(crate) struct Check {
    names: Map<String, String>,
    schedule: Map<String, Days<Vec<(u32, String)>>>,
    pairs: Vec<(Date, u32, String, String)>,
}

#[derive(Serialize)]
pub(crate) struct Mismatch {
    id: String,
    pub(crate) group: String,
    pub(crate) day: Date,
    pub(crate) matched: usize,
    pub(crate) total: usize,
}

pub(crate) fn check(snapshot: &crate::Snapshot, pairs: Vec<Pair>, today: Date) -> Vec<Mismatch> {
    let (busy, fullest) = snapshot.filling();
    let published = snapshot.published(Some(today), &busy, fullest);
    let days: Set<_> = pairs
        .iter()
        .map(|p| p.day)
        .filter(|day| *day >= today && published.binary_search(day).is_ok())
        .collect();
    if days.is_empty() {
        return Vec::new();
    }
    let check = Check {
        names: snapshot
            .groups
            .iter()
            .map(|g| (g.id.clone(), g.name.clone()))
            .collect(),
        schedule: snapshot
            .schedule
            .iter()
            .map(|(id, by_day)| {
                let selected = days
                    .iter()
                    .filter_map(|day| {
                        let lessons = by_day.get(day)?;
                        Some((
                            *day,
                            lessons
                                .iter()
                                .map(|l| (u32::from(l.number), l.subject.clone()))
                                .collect(),
                        ))
                    })
                    .collect();
                (id.clone(), selected)
            })
            .collect(),
        pairs: pairs
            .into_iter()
            .filter(|p| days.contains(&p.day))
            .map(|p| (p.day, p.number, p.subject, p.group))
            .collect(),
    };
    // Непрочитанные дни уже попали в отдельную тревогу.
    compare(check)
        .into_iter()
        .filter(|m| {
            !snapshot
                .unread
                .get(&m.id)
                .is_some_and(|days| days.contains_key(&m.day))
        })
        .collect()
}

pub(crate) fn compare(check: Check) -> Vec<Mismatch> {
    let mut by_day = Map::new();
    for (day, number, subject, group) in &check.pairs {
        for name in groups::names(group) {
            let id = groups::gid(&name);
            if let Some(group) = check.names.get(&id) {
                // Одна пара может быть записана у нескольких преподавателей.
                by_day
                    .entry((*day, group, id))
                    .or_insert_with(Set::new)
                    .insert((*number, subject));
            }
        }
    }
    let mut found = Vec::new();
    for ((day, group, id), theirs) in by_day {
        let total = theirs.len();
        if total < 2 {
            continue;
        }
        let ours = check
            .schedule
            .get(&id)
            .and_then(|d| d.get(&day))
            .map_or(&[][..], Vec::as_slice);
        let matched = theirs
            .into_iter()
            .filter(|(number, subject)| {
                ours.iter()
                    .any(|(n, title)| n == number && sections::same_subject(subject, title))
            })
            .count();
        if matched * 2 < total {
            found.push(Mismatch {
                id,
                group: group.clone(),
                day,
                matched,
                total,
            });
        }
    }
    found
}
