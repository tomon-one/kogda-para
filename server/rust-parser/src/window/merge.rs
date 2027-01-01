use super::lessons;
use crate::{ByGroup, Date, Days, Failure, Set, Snapshot, groups};

fn busy(snapshot: &Snapshot) -> Set<Date> {
    snapshot
        .schedule
        .values()
        .flat_map(|d| {
            d.iter()
                .filter_map(|(&day, ls)| (!ls.is_empty()).then_some(day))
        })
        .collect()
}

pub(super) fn adds_groups(first: &Snapshot, next: &Snapshot, day: Date) -> bool {
    next.schedule.iter().any(|(id, days)| {
        days.get(&day).is_some_and(|ls| !ls.is_empty()) && lessons(first, id, day).is_empty()
    })
}

fn merge_days<T>(first: &mut Days<T>, mut next: Days<T>, second: &Set<Date>) {
    first.retain(|d, _| !second.contains(d));
    next.retain(|d, _| second.contains(d));
    next.append(first);
    *first = next;
}

fn merge_groups<T>(first: &mut ByGroup<Days<T>>, mut next: ByGroup<Days<T>>, second: &Set<Date>) {
    for (id, days) in first.iter_mut() {
        merge_days(days, next.swap_remove(id).unwrap_or_default(), second);
    }
    for (id, mut days) in next {
        days.retain(|d, _| second.contains(d));
        first.insert(id, days);
    }
    first.retain(|_, days| !days.is_empty());
}

pub(super) fn merge(
    first: &mut Snapshot,
    mut next: Snapshot,
    subgroups: bool,
) -> Result<(), Failure> {
    let own: Set<_> = first.dates.iter().copied().collect();
    let theirs: Set<_> = next.dates.iter().copied().collect();
    let filled = busy(first);
    let additional = busy(&next);
    // Для пустого дня копируем и пары, и расписание звонков, и ссылку на исходный лист.
    let mut second: Set<_> = theirs
        .union(&additional)
        .copied()
        .filter(|d| !own.contains(d) || (!filled.contains(d) && additional.contains(d)))
        .collect();
    // У дня одна сетка звонков и одна ссылка. Дополнить его можно только
    // целым листом, на котором сохранились все уже заполненные пары.
    for &day in filled.intersection(&additional) {
        if adds_groups(first, &next, day) {
            if first.schedule.keys().any(|id| {
                let before = lessons(first, id, day);
                !before.is_empty() && before != lessons(&next, id, day)
            }) {
                return Err(
                    format!("{day} пары разных групп нельзя собрать из одного листа").into(),
                );
            }
            second.insert(day);
        }
    }
    let added = first.groups.len();
    let known: Set<_> = first.groups.iter().map(|g| g.id.clone()).collect();
    first
        .groups
        .extend(next.groups.into_iter().filter(|g| !known.contains(&g.id)));
    first.sheet_title.push_str(" + ");
    first.sheet_title.push_str(&next.sheet_title);
    first.dates = own.union(&theirs).copied().collect();
    merge_groups(&mut first.schedule, next.schedule, &second);
    merge_groups(&mut first.unread, next.unread, &second);
    merge_groups(&mut first.day_columns, next.day_columns, &second);
    merge_days(&mut first.places, next.places, &second);
    merge_days(&mut first.bells, next.bells, &second);
    next.sheet_columns.append(&mut first.sheet_columns);
    first.sheet_columns = next.sheet_columns;
    first.unread_why.extend(next.unread_why);
    let mut seen = Set::new();
    first.unread_why.retain(|s| seen.insert(s.clone()));
    first.unnamed.clear();
    first.day_rows.clear();
    for g in &first.groups {
        first.schedule.entry(g.id.clone()).or_default();
    }
    if !subgroups {
        return Ok(());
    }
    // Подгруппа впервые появилась в следующем листе. На предыдущих датах она училась со всей группой.
    for g in &first.groups[added..] {
        let Some(base) = groups::base(&g.name) else {
            continue;
        };
        let column = first
            .groups
            .iter()
            .find(|p| p.id == base)
            .unwrap_or(g)
            .column;
        for (day, ls) in first.schedule.get(&base).cloned().unwrap_or_default() {
            if theirs.contains(&day) {
                continue;
            }
            let col = first
                .day_columns
                .get(&base)
                .and_then(|d| d.get(&day))
                .copied()
                .unwrap_or(column);
            first
                .schedule
                .entry(g.id.clone())
                .or_default()
                .insert(day, ls);
            first
                .day_columns
                .entry(g.id.clone())
                .or_default()
                .insert(day, col);
        }
        for (day, known) in first.unread.get(&base).cloned().unwrap_or_default() {
            if !theirs.contains(&day) {
                first
                    .unread
                    .entry(g.id.clone())
                    .or_default()
                    .insert(day, known);
            }
        }
    }
    Ok(())
}

fn select<T: Clone>(source: &ByGroup<Days<T>>, dates: &Set<Date>) -> ByGroup<Days<T>> {
    source
        .iter()
        .filter_map(|(id, days)| {
            let selected: Days<_> = days
                .iter()
                .filter(|(d, _)| dates.contains(*d))
                .map(|(&day, v)| (day, v.clone()))
                .collect();
            (!selected.is_empty()).then(|| (id.clone(), selected))
        })
        .collect()
}

pub(super) fn retain(old: &Snapshot, title: String, gid: String) -> Option<Snapshot> {
    let dates: Set<_> = old
        .dates
        .iter()
        .copied()
        .filter(|d| old.places.get(d).and_then(|p| p.gid.as_ref()) == Some(&gid))
        .collect();
    if dates.is_empty() {
        return None;
    }
    let schedule = select(&old.schedule, &dates);
    let unread = select(&old.unread, &dates);
    let columns = old.sheet_columns.get(&gid).cloned().unwrap_or_default();
    let groups = old
        .groups
        .iter()
        .filter(|g| {
            columns.contains_key(&g.id)
                || schedule.contains_key(&g.id)
                || unread.contains_key(&g.id)
        })
        .cloned()
        .collect();
    Some(Snapshot {
        sheet_title: title,
        groups,
        schedule,
        places: old
            .places
            .iter()
            .filter(|(d, _)| dates.contains(*d))
            .map(|(&day, p)| (day, p.clone()))
            .collect(),
        bells: old
            .bells
            .iter()
            .filter(|(d, _)| dates.contains(*d))
            .map(|(&day, b)| (day, b.clone()))
            .collect(),
        day_columns: select(&old.day_columns, &dates),
        dates: dates.into_iter().collect(),
        sheet_columns: [(gid, columns)].into(),
        unread_why: if unread.is_empty() {
            vec![]
        } else {
            old.unread_why.clone()
        },
        unread,
        ..Default::default()
    })
}
