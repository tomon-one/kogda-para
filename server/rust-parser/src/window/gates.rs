use super::{changed, lessons, near};
use crate::{ByGroup, Date, Days, Failure, Lesson, Set, Snapshot, letters, re};
use chrono::{DateTime, Datelike, Duration, Utc};
use serde::Serialize;

pub(super) fn restore(current: &mut Snapshot, old: Option<&Snapshot>) {
    for (id, days) in &mut current.unread {
        for (&day, known) in days {
            let source = old.filter(|s| {
                s.dates.contains(&day)
                    && s.schedule.contains_key(id)
                    && s.unread.get(id).and_then(|d| d.get(&day)) != Some(&false)
            });
            *known = source.is_some();
            if let Some(ls) = source
                .map(|s| lessons(s, id, day))
                .filter(|ls| !ls.is_empty())
            {
                current
                    .schedule
                    .entry(id.clone())
                    .or_default()
                    .insert(day, ls.to_vec());
            }
        }
    }
}

pub(super) fn names(old: &Snapshot, current: &Snapshot, gid: &str) -> Result<(), Failure> {
    let Some(cols) = old.sheet_columns.get(gid) else {
        return Ok(());
    };
    if current.unnamed.is_empty()
        || gid.is_empty()
        || !old.dates.iter().any(|d| current.dates.contains(d))
    {
        return Ok(());
    }
    for g in &old.groups {
        if let Some(&col) = cols.get(&g.id)
            && let Some(n) = current.unnamed.get(&col)
            && !current.groups.iter().any(|current| current.id == g.id)
        {
            return Err(changed(format!(
                "в главном заголовке у колонки {} пропало имя группы {}, а пары под ним на месте ({n})",
                letters(col),
                g.name
            )));
        }
    }
    Ok(())
}

pub(super) fn groups(
    old: &Snapshot,
    current: &Snapshot,
    warnings: &mut Vec<String>,
) -> Result<(), Failure> {
    let (Some(first), Some(last)) = (current.dates.iter().min(), old.dates.iter().max()) else {
        return Ok(());
    };
    let kept: Set<_> = current.groups.iter().map(|g| &g.id).collect();
    let lost: Vec<_> = old
        .groups
        .iter()
        .filter(|g| !kept.contains(&g.id))
        .map(|g| g.name.as_str())
        .collect();
    if lost.len() * 10 <= old.groups.len() * 3 {
        return Ok(());
    }
    let message = format!(
        "пропало {} групп из {}: {}{}",
        lost.len(),
        old.groups.len(),
        lost[..lost.len().min(10)].join(", "),
        if lost.len() > 10 { "…" } else { "" }
    );
    if near(old, current) {
        return Err(changed(message));
    }
    warnings.push(format!(
        "новый лист после перерыва в {} дн.: {message}",
        (*first - *last).num_days()
    ));
    Ok(())
}

fn holiday(d: Date) -> bool {
    matches!(
        (d.month(), d.day()),
        (1, 1..=8) | (2, 23) | (3, 8) | (5, 1 | 9) | (6, 12) | (11, 4)
    )
}

fn explained(state: Option<&str>, lessons: &[Lesson]) -> bool {
    let exam = re!(r"(?i)(?:^|[\s(])экзамен\)?\s*$");
    match state {
        Some("practice" | "holidays") => true,
        Some("session") => !lessons.iter().any(|l| {
            !l.cancelled
                && (exam.is_match(&l.subject) || l.kind.as_ref().is_some_and(|s| exam.is_match(s)))
        }),
        _ => false,
    }
}

pub(super) struct Loss {
    day: Date,
    missing: Vec<String>,
    message: String,
}

#[derive(Serialize, Default)]
pub(crate) struct Review {
    #[serde(skip)]
    pub(super) empty: Vec<Date>,
    #[serde(skip)]
    pub(super) losses: Vec<Loss>,
    pub(crate) cleared_since: Days<DateTime<Utc>>,
    pub(crate) emptied: Vec<(String, Date, usize)>,
}

pub(super) fn review(
    old: &Snapshot,
    current: &Snapshot,
    today: Date,
    dropped: bool,
    calendar: &ByGroup<Days<String>>,
) -> Result<Review, Failure> {
    let mut review = Review::default();
    let dates: Set<_> = current.dates.iter().copied().collect();
    let old_dates: Set<_> = old.dates.iter().copied().filter(|d| *d >= today).collect();
    let had = |day| {
        old.groups
            .iter()
            .filter(|g| {
                !lessons(old, &g.id, day).is_empty()
                    && !old
                        .unread
                        .get(&g.id)
                        .is_some_and(|days| days.contains_key(&day))
            })
            .map(|g| g.id.as_str())
            .collect::<Vec<_>>()
    };
    if let (Some(first), Some(last)) = (dates.first(), dates.last()) {
        for &day in old_dates.difference(&dates) {
            if day <= *first || day >= *last {
                continue;
            }
            let n = had(day).len();
            if n >= 20 {
                return Err(changed(format!(
                    "{day} пропал из листа вместе с датой, а пары в нём были у {n} групп — похоже на вырезанные строки"
                )));
            }
        }
    }
    for &day in old_dates.intersection(&dates) {
        if holiday(day) {
            continue;
        }
        let had = had(day);
        if had.len() < 20 {
            continue;
        }
        let empty = current
            .groups
            .iter()
            .all(|g| lessons(current, &g.id, day).is_empty());
        // Пустой каркас вместо недоступного соседнего листа не означает отмену всех пар.
        if dropped && empty && different_sheet(old, current, day) {
            continue;
        }
        if empty && day > today {
            review.empty.push(day);
        }
        let missing: Vec<_> = had
            .iter()
            .copied()
            .filter(|id| lessons(current, id, day).is_empty())
            .collect();
        let threshold = 12.max(had.len().div_ceil(10));
        if missing.len() < threshold {
            continue;
        }
        let count = missing
            .iter()
            .copied()
            .filter(|id| {
                let state = calendar
                    .get(*id)
                    .and_then(|days| days.get(&day))
                    .map(String::as_str);
                !explained(state, lessons(old, id, day))
            })
            .count();
        if count >= threshold {
            review.losses.push(Loss {
                day, missing:missing.into_iter().map(str::to_owned).collect(),
                message:format!("{day} у {count} групп из {} пропали все пары — похоже на вырезанный или очищенный день",had.len()),
            });
        }
    }
    Ok(review)
}

fn different_sheet(old: &Snapshot, new: &Snapshot, day: Date) -> bool {
    !matches!((old.places.get(&day),new.places.get(&day)),(Some(a),Some(b)) if a.gid==b.gid)
}

pub(super) fn emptied(
    old: &Snapshot,
    current: &Snapshot,
    today: Date,
    dropped: bool,
    calendar: &ByGroup<Days<String>>,
) -> Vec<(String, Date, usize)> {
    let days: Vec<_> = current
        .dates
        .iter()
        .copied()
        .filter(|&day| day >= today && old.dates.contains(&day))
        .filter(|&day| {
            !dropped
                || !different_sheet(old, current, day)
                || current
                    .groups
                    .iter()
                    .any(|g| !lessons(current, &g.id, day).is_empty())
        })
        .collect();
    let mut result = vec![];
    for group in &old.groups {
        let id = &group.id;
        if !current.groups.iter().any(|g| &g.id == id) {
            continue;
        }
        let lost: Vec<_> = days
            .iter()
            .rev()
            .copied()
            .take_while(|&day| lessons(current, id, day).is_empty())
            .filter(|&day| {
                !lessons(old, id, day).is_empty()
                    && !old.unread.get(id).is_some_and(|d| d.contains_key(&day))
                    && !matches!(
                        calendar
                            .get(id)
                            .and_then(|d| d.get(&day))
                            .map(String::as_str),
                        Some("practice" | "holidays")
                    )
            })
            .collect();
        if lost.len() >= 3
            && !current
                .unread
                .get(id)
                .is_some_and(|by_day| lost.iter().any(|d| by_day.contains_key(d)))
        {
            result.push((group.name.clone(), *lost.last().unwrap(), lost.len()));
        }
    }
    result
}

impl Review {
    pub(super) fn check_cleared(
        &mut self,
        now: DateTime<Utc>,
        previous: &Days<DateTime<Utc>>,
        warnings: &mut Vec<String>,
    ) -> Result<(), Failure> {
        // Запоминаем все пустые будущие дни, даже если отказ будет по первому.
        let mut confirmed = Set::new();
        for &day in &self.empty {
            let first = previous.get(&day).copied().unwrap_or(now);
            self.cleared_since.insert(day, first);
            if now - first >= Duration::hours(1) {
                confirmed.insert(day);
                warnings.push(format!(
                    "{} пуст у всех групп больше часа — принят как выходной",
                    day.format("%d.%m")
                ));
            }
        }
        if let Some(loss) = self
            .losses
            .iter()
            .find(|loss| !confirmed.contains(&loss.day))
        {
            return Err(changed(loss.message.clone()));
        }
        Ok(())
    }

    // Нижняя копия дня может заменить опубликованную только при независимом подтверждении.
    pub(super) fn check_retyped(
        &mut self,
        old: &Snapshot,
        new: &Snapshot,
        first: &crate::Map<String, Days<usize>>,
        evidence: &Days<Vec<crate::TeacherPair>>,
        needed: &mut Set<Date>,
    ) {
        if self.losses.is_empty() {
            return;
        }
        let known = old
            .groups
            .iter()
            .filter(|g| new.groups.iter().any(|a| g.id == a.id))
            .map(|g| g.id.as_str())
            .collect::<Set<_>>();
        self.losses.retain(|loss| {
            let day = loss.day;
            let (Some(a), Some(b)) = (old.places.get(&day), new.places.get(&day)) else {
                return true;
            };
            let Some(gid) = a.gid.as_ref() else {
                return true;
            };
            if a.gid != b.gid
                || a.row == 0
                || a.row >= b.row
                || first.get(gid).and_then(|d| d.get(&day)) != Some(&a.row)
                || loss.missing.iter().any(|id| !known.contains(id.as_str()))
            {
                return true;
            }
            let Some(pairs) = evidence.get(&day) else {
                needed.insert(day);
                return true;
            };
            let mut rows = Set::new();
            for pair in pairs {
                for name in crate::groups::names(&pair.group) {
                    let id = crate::groups::gid(&name);
                    if known.contains(id.as_str()) {
                        rows.insert((id, pair.number, pair.subject.as_str()));
                    }
                }
            }
            let groups: Set<_> = rows.iter().map(|(id, _, _)| id).collect();
            if rows.len() < 40
                || groups.len() < 20
                || loss.missing.iter().any(|id| groups.contains(id))
            {
                return true;
            }
            let count = |s: &Snapshot| {
                rows.iter()
                    .filter(|(id, n, subject)| {
                        !s.unread.get(id).is_some_and(|d| d.contains_key(&day))
                            && lessons(s, id, day).iter().any(|l| {
                                !l.cancelled
                                    && u64::from(l.number) == *n
                                    && crate::sections::same_subject(subject, &l.subject)
                            })
                    })
                    .count()
            };
            let after = count(new);
            after * 100 < 95 * rows.len() || after.saturating_sub(count(old)) * 5 < rows.len()
        });
    }
}
