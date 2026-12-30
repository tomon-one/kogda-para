use crate::rows::{bells, lessons, looks_date, number, teacher, time_re};
use crate::sections::{Choice, topic};
use crate::*;
use chrono::{Datelike, Duration, Weekday};

fn next_school(day: Date) -> Date {
    let next = day + Duration::days(1);
    if next.weekday() == Weekday::Sun {
        next + Duration::days(1)
    } else {
        next
    }
}
fn no_date((guess, place, s): (Date, usize, &str), then: Option<Date>) -> String {
    let after = then.map_or_else(
        || "лист кончился".into(),
        |d| format!("следующая дата — {d}"),
    );
    format!(
        "в строке {place} листа начинается новый день (1-я пара), а даты нет: {} — ждал {guess}, но {after}",
        quoted(s)
    )
}
fn replacements(snapshot: &mut Snapshot) {
    let mut teaches = Map::<String, Set<String>>::new();
    let replaced = |l: &Lesson| {
        l.note
            .as_deref()
            .and_then(|n| n.split("; ").find_map(|p| p.strip_prefix("вместо: ")))
            .map(topic)
    };
    for ls in snapshot
        .schedule
        .values()
        .flat_map(|by| by.values())
        .flatten()
    {
        if replaced(ls).is_none() {
            for name in &ls.teachers {
                teaches
                    .entry(name.clone())
                    .or_default()
                    .insert(topic(&ls.subject));
            }
        }
    }
    for ls in snapshot
        .schedule
        .values_mut()
        .flat_map(|by| by.values_mut())
        .flatten()
    {
        let Some(old) = replaced(ls) else {
            continue;
        };
        // При двух именах последнее явно назначено на замену. Сверка нужна
        // лишь для одиночного имени, которое могли оставить от прежней пары.
        if ls.teachers.len() > 1 {
            ls.teachers.drain(..ls.teachers.len() - 1);
        } else if let [name] = ls.teachers.as_slice()
            && teaches
                .get(name)
                .is_some_and(|s| s.contains(&old) && !s.contains(&topic(&ls.subject)))
        {
            ls.teachers.clear()
        }
    }
}
pub fn parse(req: Request, missing_evidence: &mut Set<Date>) -> Result<Snapshot, Failure> {
    parse_sheet(&req, missing_evidence)
}

pub fn parse_sheet(req: &Request, missing_evidence: &mut Set<Date>) -> Result<Snapshot, Failure> {
    let limits = &req.limits;
    let raw = input::read_csv(&req.text)?;
    let mut snap = Snapshot {
        sheet_title: req.sheet_title.clone(),
        ..Default::default()
    };
    for (i, row) in raw.iter().enumerate() {
        if let Ok(Some(d)) = input::date(cell(row, 0)) {
            snap.first_rows.entry(d).or_insert(i + 1);
            snap.places.entry(d).or_insert_with(|| Place {
                gid: req.gid.clone(),
                row: i + 1,
            });
        }
    }
    let (mut rows, mut lines) = input::collapse(raw, limits.min_groups);
    draft::trim(&mut rows, &mut lines, limits.min_groups)?;
    let layout = groups::layout(&rows, &lines, limits.min_groups)?;
    let spill = rows::spill(&rows, &lines, &layout.groups, &layout.skip)?;
    let mut unnamed = layout.unnamed;
    snap.groups = layout.groups;
    for g in &snap.groups {
        snap.schedule.entry(g.id.clone()).or_default();
    }
    let mut current = None;
    let mut order = vec![];
    let mut first = Days::new();
    let mut row_dates = Map::new();
    let mut all_numbers = Days::<Vec<u8>>::new();
    let mut times = Days::<Map<u8, Vec<&str>>>::new();
    let mut far = Days::new();
    let mut dateless = None;
    let mut missing = vec![];
    let mut sunday_end = 0;
    let mut doubt = Days::<Choice>::new();
    let mut section = Choice::default();
    let mut moved = None;
    for (i, row) in rows.iter().enumerate() {
        if let Some(s) = layout.changes.get(&i) {
            moved = Some(&s.moved);
            section = if s.moved.is_empty() {
                Choice::default()
            } else {
                sections::choice(s, &rows[s.names_row], &snap.groups)
            };
        }
        if i < sunday_end || layout.skip.contains(&i) {
            continue;
        }
        let line = lines[i];
        let raw_date = cell(row, 0);
        let date = input::date(raw_date).map_err(|why| format!("{why} в строке {line} листа"))?;
        if date.is_none() && looks_date(raw_date) {
            return Err(format!(
                "дата в строке {line} листа не разобралась: {}",
                quoted(raw_date)
            )
            .into());
        }
        if let Some(day) = date {
            if day.weekday() == Weekday::Sun {
                sunday_end = (i + 1..rows.len())
                    .find(|&j| looks_date(cell(&rows[j], 0)))
                    .unwrap_or(rows.len());
                if rows[i..sunday_end]
                    .iter()
                    .all(|r| r.iter().skip(2).all(|s| s.trim().is_empty()))
                {
                    continue;
                }
                return Err(format!(
                    "дата {} в строке {line} листа — воскресенье",
                    day.format("%d.%m.%Y")
                )
                .into());
            }
            if req
                .around
                .is_some_and(|a| (day - a).num_days() > limits.max_days_ahead)
            {
                far.entry(day).or_insert(line);
            }
            if let Some(pending) = dateless.take() {
                let (d, _, _) = pending;
                if day != next_school(d) {
                    return Err(no_date(pending, current).into());
                }
                missing.push(pending);
            }
            if Some(day) != current {
                if let Some(old) = first.insert(day, line) {
                    return Err(format!(
                        "дата {} в строке {line} листа уже была в строке {old} листа",
                        day.format("%d.%m.%Y")
                    )
                    .into());
                }
                snap.day_rows.insert(day, line);
                order.push((day, line));
            }
            current = Some(day);
        }
        if let Some(d) = current {
            row_dates.insert(i, d);
        }
        let marker = cell(row, 1).trim();
        let Some(n) = number(marker) else {
            if !marker.is_empty() {
                if !time_re().is_match(marker) {
                    return Err(format!(
                        "в колонке номеров пар в строке {line} листа стоит {}",
                        quoted(marker)
                    )
                    .into());
                }
                if let Some(d) = current
                    && let Some(&last) = all_numbers.get(&d).and_then(|v| v.last())
                {
                    times
                        .entry(d)
                        .or_default()
                        .entry(last)
                        .or_default()
                        .push(marker);
                }
            }
            continue;
        };
        let Some(mut day) = current else {
            return Err(format!("пара в строке {line} листа раньше первой даты").into());
        };
        if n == 1 && all_numbers.get(&day).is_some_and(|v| !v.is_empty()) {
            if date.is_some() {
                return Err(format!("дата {} в строке {line} листа повторена: этот день уже начат в строке {} листа",day.format("%d.%m.%Y"),first[&day]).into());
            }
            if let Some(pending) = dateless {
                return Err(no_date(pending, current).into());
            }
            day = next_school(day);
            current = Some(day);
            dateless = Some((day, line, raw_date.trim()));
            first.insert(day, line);
            order.push((day, line));
            row_dates.insert(i, day);
        }
        let numbers = all_numbers.entry(day).or_default();
        numbers.push(n);
        if n as usize != numbers.len() {
            return Err(
                format!("номера пар {day} идут {numbers:?}: ждал {}", numbers.len()).into(),
            );
        }
        let t = teacher(&rows, i, &layout.skip).map_or(&[][..], |j| rows[j].as_slice());
        for g in &snap.groups {
            if moved.is_some_and(|cols| cols.contains(&g.column)) {
                let d = doubt.entry(day).or_insert_with(|| section.clone());
                d.main
                    .entry(g.id.clone())
                    .or_default()
                    .extend(lessons(row, t, g.column, n));
                if let Some(&col) = d.columns.get(&g.id) {
                    d.section
                        .entry(g.id.clone())
                        .or_default()
                        .extend(lessons(row, t, col, n));
                }
            } else {
                let ls = lessons(row, t, g.column, n);
                if !ls.is_empty() {
                    snap.schedule[&g.id].entry(day).or_default().extend(ls);
                }
            }
        }
        if let Some(d) = doubt.get_mut(&day) {
            for (id, (_, col)) in &d.new {
                d.subgroups
                    .entry(id.clone())
                    .or_default()
                    .extend(lessons(row, t, *col, n));
            }
        }
        for (c, count) in &mut unnamed {
            if !cell(row, *c).trim().is_empty() {
                *count += 1
            }
        }
    }
    if let Some(pending) = dateless {
        return Err(no_date(pending, None).into());
    }
    let mut marked = Set::new();
    for (i, c, col) in spill {
        let d = *row_dates.get(&i).ok_or_else(|| {
            format!(
                "текст в пустой колонке блока раньше первой даты: строке {} листа, колонка {}",
                lines[i],
                letters(col)
            )
        })?;
        if !marked.insert((c, d)) {
            continue;
        }
        let mut names = vec![];
        for g in snap.groups.iter().filter(|g| g.column == c) {
            names.push(g.name.as_str());
            snap.schedule[&g.id].remove(&d);
            snap.unread
                .entry(g.id.clone())
                .or_default()
                .insert(d, false);
        }
        snap.unread_why.push(format!(
            "{} {}: текст в пустой колонке блока, строке {} листа, колонка {}",
            names.join(", "),
            d.format("%d.%m"),
            lines[i],
            letters(col)
        ));
    }
    sections::settle(
        &mut snap,
        doubt,
        req.previous.as_ref(),
        limits.settle_min_lessons,
        |day| {
            if let Some(pairs) = req.teacher_pairs.get(&day) {
                pairs.as_slice()
            } else {
                if req.request_teacher_pairs {
                    missing_evidence.insert(day);
                }
                &[]
            }
        },
    );
    for (d, line, s) in missing {
        for g in &snap.groups {
            if let Some(by) = snap.schedule.get_mut(&g.id) {
                by.remove(&d);
            }
            snap.unread
                .entry(g.id.clone())
                .or_default()
                .insert(d, false);
        }
        snap.unread_why.push(format!("все группы {}: в строке {line} листа начинается день без даты ({}), дата — по соседним дням",d.format("%d.%m"),quoted(s)));
    }
    for ls in snap.schedule.values_mut().flat_map(|by| by.values_mut()) {
        ls.sort_by_key(|l| l.number)
    }
    replacements(&mut snap);
    for (&d, line) in &far {
        if snap
            .schedule
            .values()
            .any(|by| by.get(&d).is_some_and(|ls| !ls.is_empty()))
        {
            return Err(format!(
                "дата {d} в строке {line} листа дальше {} дней от {}, а в ней уже пары",
                limits.max_days_ahead,
                req.around.unwrap()
            )
            .into());
        }
    }
    snap.dates = first
        .keys()
        .filter(|d| !far.contains_key(d))
        .copied()
        .collect();
    let small = |message| Failure {
        kind: "SheetTooSmall",
        message,
        starts: snap.dates.first().copied(),
    };
    if snap.dates.len() < limits.min_dates {
        return Err(small(format!(
            "нашёл всего {} дней, ожидал не меньше {}",
            snap.dates.len(),
            limits.min_dates
        )));
    }
    for p in order.windows(2) {
        if p[1].0 <= p[0].0 {
            return Err(format!(
                "даты в листе идут не по возрастанию: {} в строке {} листа стоит после {}",
                p[1].0.format("%d.%m.%Y"),
                p[1].1,
                p[0].0.format("%d.%m.%Y")
            )
            .into());
        }
    }
    for p in order.windows(2) {
        if (p[1].0 - p[0].0).num_days() > limits.max_gap_days {
            return Err(format!(
                "между {} и {} больше {} дней",
                p[0].0, p[1].0, limits.max_gap_days
            )
            .into());
        }
    }
    let total: usize = snap
        .schedule
        .values()
        .flat_map(|by| by.values())
        .map(Vec::len)
        .sum();
    if total < limits.min_lessons {
        return Err(small(format!(
            "нашёл всего {total} пар, ожидал не меньше {}",
            limits.min_lessons
        )));
    }
    for d in &snap.dates {
        if let Some(grid) = all_numbers.get(d).and_then(|ns| bells(ns, times.get(d))) {
            snap.bells.insert(*d, grid);
        }
    }
    snap.unnamed = unnamed.into_iter().filter(|(_, n)| *n > 0).collect();
    for (&day, &row) in &snap.day_rows {
        snap.places.insert(
            day,
            Place {
                gid: req.gid.clone(),
                row,
            },
        );
    }
    if let Some(gid) = req.gid.clone().filter(|s| !s.is_empty()) {
        snap.sheet_columns.insert(
            gid,
            snap.groups
                .iter()
                .map(|g| (g.id.clone(), g.column))
                .collect(),
        );
    }
    Ok(snap)
}
