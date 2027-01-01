use super::{
    changed, lessons,
    shift::{telling, trace},
};
use crate::{
    Date, Days, Failure, Group, Lesson, Map, Set, Snapshot, TeacherPair, groups, sections,
};
use std::collections::HashSet;

enum Owner {
    Source,
    Target,
    Unknown,
}

// В листе преподавателей у потока иногда указана только первая группа.
// Для одной группы нужны совпадения хотя бы по двум номерам пар, для другой — ни одного.
fn owner(pairs: &[TeacherPair], moved: &[Lesson], from: &Group, to: &Group) -> Owner {
    let (mut source, mut target) = (Set::new(), Set::new());
    for pair in pairs {
        if !moved.iter().any(|l| {
            !l.cancelled
                && u64::from(l.number) == pair.number
                && sections::same_subject(&pair.subject, &l.subject)
        }) {
            continue;
        }
        for name in groups::names(&pair.group) {
            let id = groups::gid(&name);
            if id == from.id {
                source.insert(pair.number);
            }
            if id == to.id {
                target.insert(pair.number);
            }
        }
    }
    match (source.len(), target.len()) {
        (2.., 0) => Owner::Source,
        (0, 2..) => Owner::Target,
        _ => Owner::Unknown,
    }
}

fn copied(old: &Snapshot, new: &Snapshot, day: Date, source: &Group, target: &Group) -> bool {
    let moved = lessons(new, &target.id, day);
    let was = lessons(old, &target.id, day);
    if moved.len() < 2
        || !old.schedule.contains_key(&target.id)
        || moved != lessons(old, &source.id, day)
    {
        return false;
    }
    moved
        .iter()
        .filter(|l| !l.cancelled && telling(l) && !was.contains(l))
        .map(|l| l.number)
        .collect::<Set<_>>()
        .len()
        >= 2
}

// У новой недели ещё нет эталона. Ищем два разных предмета с преподавателями,
// которые раньше встречались у соседа и ни разу у самой группы.
fn foreign_subjects(s: &Snapshot, day: Date, source: &Group, target: &Group) -> usize {
    let rows = lessons(s, &target.id, day);
    if rows.len() < 2 {
        return 0;
    }
    // У подгрупп один учебный план. Одинаковые зачёты в разные дни закономерны.
    if let Some(base) = groups::base(&source.name)
        && groups::base(&target.name).as_ref() == Some(&base)
    {
        return 0;
    }
    let moved: Vec<_> = rows.iter().filter(|l| !l.cancelled).collect();
    if moved.len() < 2
        || moved.iter().any(|l| l.teachers.is_empty())
        || moved.iter().all(|l| l.number == moved[0].number)
    {
        return 0;
    }
    let history = |g: &Group| {
        s.schedule
            .get(&g.id)
            .into_iter()
            .flat_map(|days| days.range(..day))
            .filter(|(d, _)| !s.unread.get(&g.id).is_some_and(|days| days.contains_key(d)))
            .flat_map(|(_, rows)| rows)
            .filter(|l| !l.cancelled)
            .map(trace)
            .collect::<HashSet<_>>()
    };
    let own = history(target);
    if own.is_empty() || moved.iter().any(|l| own.contains(&trace(l))) {
        return 0;
    }
    let other = history(source);
    moved
        .into_iter()
        .map(trace)
        .filter(|t| other.contains(t))
        .map(|t| t.0)
        .collect::<HashSet<_>>()
        .len()
}

// Пустой блок не учитывается как признак сдвига. У края листа после него
// может остаться лишь одна или две копии соседних колонок.
pub(super) fn check(
    new: &mut Snapshot,
    old: Option<&Snapshot>,
    today: Date,
    evidence: &Days<Vec<TeacherPair>>,
    needed: &mut Set<Date>,
) -> Result<bool, Failure> {
    let mut unresolved = false;
    for &day in &new.dates {
        if day < today {
            continue;
        }
        let mut columns = Map::new();
        let column = |g: &Group| {
            new.day_columns
                .get(&g.id)
                .and_then(|d| d.get(&day))
                .copied()
                .unwrap_or(g.column)
        };
        for g in &new.groups {
            columns.entry(column(g)).or_insert(g);
        }
        let mut uncertain = Set::new();
        for (&col, &from) in &columns {
            if !lessons(new, &from.id, day).is_empty()
                || new
                    .unread
                    .get(&from.id)
                    .is_some_and(|d| d.contains_key(&day))
            {
                continue;
            }
            for step in [-4, 4] {
                let Some(next) = col.checked_add_signed(step) else {
                    continue;
                };
                let Some(&to) = columns.get(&next) else {
                    continue;
                };
                let prior = old.filter(|s| {
                    !lessons(s, &from.id, day).is_empty() || !lessons(s, &to.id, day).is_empty()
                });
                // За пределами двух недель нет независимой сверки с преподавателями.
                if prior.is_none() && (day - today).num_days() > 14 {
                    continue;
                }
                let score = |a, b| match prior {
                    Some(s) if copied(s, new, day, a, b) => 2,
                    Some(_) => 0,
                    None => foreign_subjects(new, day, a, b),
                };
                let hits = score(from, to);
                if hits == 0 {
                    continue;
                }
                let chain = next
                    .checked_add_signed(step)
                    .and_then(|k| columns.get(&k).map(|&g| (k, g)))
                    .filter(|&(_, g)| score(to, g) > 0);
                if hits < 2 && chain.is_none() {
                    continue;
                }
                let reason = format!(
                    "{day} похоже на сдвиг колонок: у {} день пуст, у {} пары соседа",
                    from.name, to.name
                );
                if prior.is_some() && chain.is_some() {
                    return Err(changed(reason));
                }
                let verdict = match evidence.get(&day) {
                    Some(pairs) => {
                        let first = owner(pairs, lessons(new, &to.id, day), from, to);
                        match (first, chain) {
                            (Owner::Target, Some((_, last))) => {
                                owner(pairs, lessons(new, &last.id, day), to, last)
                            }
                            (verdict, _) => verdict,
                        }
                    }
                    None => {
                        needed.insert(day);
                        Owner::Unknown
                    }
                };
                match verdict {
                    Owner::Target => continue,
                    Owner::Source if prior.is_some() => return Err(changed(reason)),
                    Owner::Source | Owner::Unknown => {
                        unresolved = true;
                        uncertain.extend([col, next]);
                        uncertain.extend(chain.map(|(k, _)| k));
                        new.unread_why.push(reason);
                    }
                }
            }
        }
        if !uncertain.is_empty() {
            for group in new.groups.iter().filter(|g| uncertain.contains(&column(g))) {
                if let Some(days) = new.schedule.get_mut(&group.id) {
                    days.remove(&day);
                }
                new.unread
                    .entry(group.id.clone())
                    .or_default()
                    .insert(day, false);
            }
        }
    }
    Ok(unresolved)
}
