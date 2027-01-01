use super::{changed, lessons, near};
use crate::{Date, Failure, Group, Lesson, Map, Set, Snapshot, quoted, re};
use std::collections::{HashMap, HashSet};

type Trace<'a> = (String, &'a [String]);

pub(super) fn trace(l: &Lesson) -> Trace<'_> {
    (
        l.subject
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase(),
        &l.teachers,
    )
}

fn slots<'a>(s: &'a Snapshot, id: &str, day: Date) -> Map<u8, &'a Lesson> {
    lessons(s, id, day).iter().map(|l| (l.number, l)).collect()
}

fn names_as_subjects(snapshot: &Snapshot) -> Result<(), Failure> {
    let mut names = Map::<Date, Vec<&str>>::new();
    for days in snapshot.schedule.values() {
        for (&day, ls) in days {
            for l in ls {
                if re!(r"^[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+(?:[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+|[А-ЯЁ]\.\s*[А-ЯЁ]\.?)$").is_match(&l.subject) {
                    names.entry(day).or_default().push(&l.subject);
                }
            }
        }
    }
    for (day, items) in names {
        if items.len() >= 3 {
            return Err(format!(
                "{day} у {} пар вместо названия ФИО ({}…) — похоже на сдвиг ячеек на строку",
                items.len(),
                quoted(items[0])
            )
            .into());
        }
    }
    Ok(())
}

// Общая лекция даёт равный счёт. Она не подтверждает сдвиг и не прерывает серию.
fn series(
    order: &[&Group],
    day: Date,
    prior: bool,
    mut warn: Option<&mut Set<usize>>,
    score: impl Fn(usize, usize) -> i32,
) -> Result<(), Failure> {
    let (threshold, how) = if prior {
        (3, "против прежней версии")
    } else {
        (6, "по истории групп")
    };
    for k in [-4isize, -3, -2, -1, 1, 2, 3, 4] {
        let mut votes = 0;
        let mut start = 0;
        for (i, g) in order.iter().enumerate() {
            let Some(j) = i.checked_add_signed(k).filter(|j| *j < order.len()) else {
                continue;
            };
            let diff = score(i, j);
            if diff < 0 {
                votes = 0;
            }
            if diff <= 0 {
                continue;
            }
            if votes == 0 {
                start = i;
            }
            votes += 1;
            // Для уведомлений достаточно двух совпадений, но нужен весь список колонок.
            if let Some(columns) = warn.as_deref_mut() {
                if votes >= 2 {
                    columns.insert(order[start].column);
                    columns.insert(g.column);
                }
                continue;
            }
            if votes >= threshold {
                let start = &order[start].name;
                let side = if k > 0 { "правее" } else { "левее" };
                let step = k.abs();
                let word = if step == 1 {
                    "колонку"
                } else {
                    "колонки"
                };
                let message = format!(
                    "{day} похоже на сдвиг колонок: у {votes} групп подряд, начиная с {start}, пары соседа на {step} {word} {side} ({how})"
                );
                return Err(if prior {
                    changed(message)
                } else {
                    message.into()
                });
            }
        }
    }
    Ok(())
}

pub(super) fn telling(l: &Lesson) -> bool {
    !l.teachers.is_empty()
        || l.room.as_deref().is_some_and(|r| !r.is_empty())
        || l.url.as_deref().is_some_and(|r| !r.is_empty())
}

fn previous(
    current: &Snapshot,
    old: &Snapshot,
    order: &[&Group],
    common: &[Date],
    mut warn: Option<&mut Set<usize>>,
) -> Result<(), Failure> {
    for &day in common {
        let before: Vec<_> = order.iter().map(|g| slots(old, &g.id, day)).collect();
        let today: Vec<_> = order
            .iter()
            .map(|g| {
                let mut rows = slots(current, &g.id, day);
                rows.retain(|_, l| telling(l));
                rows
            })
            .collect();
        series(order, day, true, warn.as_deref_mut(), |i, j| {
            today[i]
                .iter()
                .map(|(n, l)| {
                    i32::from(before[j].get(n) == Some(l)) - i32::from(before[i].get(n) == Some(l))
                })
                .sum()
        })?;
    }
    Ok(())
}

fn same_except_number(a: &Lesson, b: &Lesson) -> bool {
    a.subject == b.subject
        && a.teachers == b.teachers
        && a.room == b.room
        && a.kind == b.kind
        && a.online == b.online
        && a.url == b.url
        && a.note == b.note
        && a.cancelled == b.cancelled
}

fn vertical(
    current: &Snapshot,
    old: &Snapshot,
    common: &[Date],
    mut record: impl FnMut(&Group, &[Date]),
) -> Result<Vec<String>, Failure> {
    let mut same_day: Map<(Date, i16), Vec<&str>> = Map::new();
    let mut shifted = Vec::new();
    let mut columns = Set::new();
    for id in current.schedule.keys() {
        let group = current.groups.iter().find(|g| g.id == *id);
        let name = group.map_or(id.as_str(), |g| g.name.as_str());
        let mut days: Map<i16, Vec<Date>> = Map::new();
        for &day in common {
            let new = slots(current, id, day);
            if new.len() < 2 {
                continue;
            }
            let prior = slots(old, id, day);
            if new == prior {
                continue;
            }
            for step in [-2i16, -1, 1, 2] {
                let hits = new
                    .iter()
                    .filter(|(n, l)| {
                        u8::try_from(i16::from(**n) + step)
                            .ok()
                            .and_then(|m| prior.get(&m))
                            .is_some_and(|other| same_except_number(l, other))
                    })
                    .count();
                if hits >= 2 && hits + 1 >= new.len() {
                    days.entry(step).or_default().push(day);
                }
            }
        }
        for (step, dates) in days {
            for &day in &dates {
                same_day.entry((day, step)).or_default().push(name);
            }
            if dates.len() < 3 {
                continue;
            }
            if let Some(g) = group {
                record(g, &dates);
            }
            if group.is_none_or(|g| columns.insert(g.column)) {
                let word = if step.abs() == 1 {
                    "номер"
                } else {
                    "номера"
                };
                let way = if step > 0 { "вверх" } else { "вниз" };
                shifted.push(format!("у группы {name} пары съехали на {} {word} {way} на {} днях с {} — похоже на сдвиг ячеек по вертикали",step.abs(),dates.len(),dates[0]));
            }
            break;
        }
    }
    for ((day, step), names) in same_day {
        if names.len() >= 10 {
            let word = if step.abs() == 1 {
                "номер"
            } else {
                "номера"
            };
            return Err(changed(format!(
                "{day} у {} групп, начиная с {}, пары съехали на {} {word} — похоже на сдвиг ячеек по вертикали",
                names.len(),
                names[0],
                step.abs()
            )));
        }
    }
    if shifted.len() >= 2 {
        return Err(changed(shifted[..2].join("; ")));
    }
    Ok(shifted)
}

pub(crate) fn suspects(current: &Snapshot, old: &Snapshot, today: Date) -> Set<String> {
    let mut columns = Map::new();
    for g in &current.groups {
        columns.entry(g.column).or_insert(g);
    }
    let order: Vec<_> = columns.into_values().collect();
    let common: Vec<_> = current
        .dates
        .iter()
        .copied()
        .filter(|d| old.dates.contains(d))
        .collect();
    let soon = |d: &Date| *d == today || Some(*d) == today.succ_opt();
    let days: Vec<_> = common.iter().copied().filter(soon).collect();
    let mut found = Set::new();
    let _ = previous(current, old, &order, &days, Some(&mut found));
    let _ = vertical(current, old, &common, |g, dates| {
        if dates.iter().any(soon) {
            found.insert(g.column);
        }
    });
    current
        .groups
        .iter()
        .filter(|g| found.contains(&g.column))
        .map(|g| g.id.clone())
        .collect()
}

pub(super) fn check(
    current: &Snapshot,
    previous_sheet: Option<&Snapshot>,
    first: Option<&Snapshot>,
    accepting: bool,
) -> Result<Vec<String>, Failure> {
    names_as_subjects(current)?;
    let mut columns = Map::new();
    for g in &current.groups {
        columns.entry(g.column).or_insert(g);
    }
    let order: Vec<_> = columns.into_values().collect();
    let mut warnings = vec![];
    if let Some(old) = previous_sheet.filter(|_| !accepting) {
        let common: Vec<_> = current
            .dates
            .iter()
            .copied()
            .filter(|day| old.dates.contains(day))
            .collect();
        previous(current, old, &order, &common, None)?;
        warnings.extend(vertical(current, old, &common, |_, _| {})?);
    }
    let mut history: HashMap<&str, HashSet<Trace<'_>>> = HashMap::new();
    for source in [previous_sheet, first]
        .into_iter()
        .flatten()
        .filter(|s| near(s, current))
    {
        for (id, days) in &source.schedule {
            history
                .entry(id)
                .or_default()
                .extend(days.values().flatten().map(trace));
        }
    }
    for id in current.schedule.keys() {
        history.entry(id).or_default();
    }
    for &day in &current.dates {
        let traces: HashMap<_, Vec<_>> = current
            .schedule
            .keys()
            .map(|id| {
                (
                    id.as_str(),
                    lessons(current, id, day).iter().map(trace).collect(),
                )
            })
            .collect();
        series(&order, day, false, None, |i, j| {
            let (own, other) = (order[i].id.as_str(), order[j].id.as_str());
            traces[own]
                .iter()
                .map(|l| {
                    i32::from(history[other].contains(l)) - i32::from(history[own].contains(l))
                })
                .sum()
        })?;
        let mut compared = 0;
        let mut strangers = vec![];
        let mut rows: Map<u8, (usize, usize)> = Map::new();
        for id in current.schedule.keys() {
            let known = &history[id.as_str()];
            if known.len() < 10 {
                continue;
            }
            let new = &traces[id.as_str()];
            for (l, t) in lessons(current, id, day).iter().zip(new) {
                let row = rows.entry(l.number).or_default();
                row.0 += 1;
                row.1 += usize::from(!known.contains(t));
            }
            if new.len() >= 3 {
                compared += 1;
                if !new.iter().any(|t| known.contains(t)) {
                    strangers.push(id.as_str());
                }
            }
        }
        for (number, (seen, unknown)) in rows {
            if seen >= 20 && unknown * 100 > seen * 35 {
                warnings.push(format!(
                    "{number}-я пара {day}: у {unknown} групп из {seen} незнакомый предмет"
                ));
            }
        }
        if compared >= 20 && strangers.len() * 4 > compared {
            warnings.push(format!(
                "{day}: у {} групп из {compared} ни одного знакомого предмета ({})",
                strangers.len(),
                strangers[..3].join(", ")
            ));
        }
        for (id, ls) in traces {
            history.entry(id).or_default().extend(ls);
        }
    }
    Ok(warnings)
}
