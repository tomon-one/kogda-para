use super::{Book, Failure, deadline, read, save};
use crate::{
    Date, Days, Set, Snapshot, TeacherPair, alerts,
    fetch::Tab,
    input, re,
    teacher_sheet::{self, Mismatch, Pair},
};
use chrono::{Datelike, Duration};
use std::path::Path;
use tokio::time::Instant;

type Week = (Date, Date);
const AHEAD: Duration = Duration::days(14);

fn week(title: &str, today: Date) -> Option<Week> {
    let tail = re!(r"(?i)препод\w*(.*)").captures(title)?;
    let mut dates = re!(r"(\d{1,2})\.(\d{1,2})?").captures_iter(&tail[1]);
    let first = dates.next()?;
    let last = dates.last()?;
    let end_month = input::decimal(last.get(2)?.as_str())?;
    let start_month = first
        .get(2)
        .map_or(Some(end_month), |m| input::decimal(m.as_str()))?;
    let d1 = input::decimal(&first[1])?;
    let d2 = input::decimal(&last[1])?;
    let start = (today.year() - 1..=today.year() + 1)
        .map(|year| Date::from_ymd_opt(year, start_month, d1))
        .collect::<Option<Vec<_>>>()?
        .into_iter()
        .min_by_key(|d| (*d - today).num_days().abs())?;
    let mut end = Date::from_ymd_opt(start.year(), end_month, d2)?;
    if end < start {
        end = end.with_year(start.year() + 1)?;
    }
    Some((start, end))
}

fn sheets(tabs: &[Tab], today: Date) -> impl Iterator<Item = (&str, &str, Option<Week>)> {
    tabs.iter()
        .filter(|t| !t.hidden && t.title.to_lowercase().contains("препод"))
        .filter_map(move |t| {
            Some((
                t.gid.as_deref().filter(|id| !id.is_empty())?,
                t.title.as_str(),
                week(&t.title, today),
            ))
        })
}

fn signature(pairs: &[TeacherPair]) -> Set<(&str, u64, &str)> {
    pairs
        .iter()
        .map(|p| (p.group.as_str(), p.number, p.subject.as_str()))
        .collect()
}

fn merge(
    days: &mut Days<Vec<TeacherPair>>,
    conflicts: &mut Set<Date>,
    range: Week,
    pairs: Vec<Pair>,
) {
    let mut sheet = Days::<Vec<TeacherPair>>::new();
    for p in pairs {
        if p.day >= range.0
            && p.day <= range.1
            && days.contains_key(&p.day)
            && !conflicts.contains(&p.day)
        {
            sheet.entry(p.day).or_default().push(TeacherPair {
                number: p.number.into(),
                subject: p.subject,
                group: p.group,
            });
        }
    }
    // Совпадающие записи учитываем один раз. Если листы расходятся, исключаем спорный день из сверки.
    for (day, candidates) in sheet {
        let saved = days.get_mut(&day).unwrap();
        if !saved.is_empty() && signature(saved) != signature(&candidates) {
            saved.clear();
            conflicts.insert(day);
        } else {
            *saved = candidates;
        }
    }
}

pub(crate) async fn evidence(
    book: &mut Book,
    today: Date,
    requested: &Set<Date>,
    until: Instant,
) -> Result<Days<Vec<TeacherPair>>, Failure> {
    let mut days: Days<_> = requested.iter().map(|&day| (day, Vec::new())).collect();
    if requested.range(today..=today + AHEAD).next().is_none() || book.paused() {
        return Ok(days);
    }
    let tabs = match book.list(until, 3600).await {
        Ok(tabs) => tabs,
        Err(Failure::Deadline) => return Err(Failure::Deadline),
        Err(_) => return Ok(days),
    };
    let mut conflicts = Set::new();
    for (gid, _, period) in sheets(&tabs, today) {
        let Some((start, end)) = period else { continue };
        let range = (start.max(today), end.min(today + AHEAD));
        if range.0 > range.1 || requested.range(range.0..=range.1).next().is_none() {
            continue;
        }
        match book.csv(gid, until).await {
            Ok(csv) => {
                if let Ok(pairs) = teacher_sheet::parse(&csv) {
                    merge(&mut days, &mut conflicts, range, pairs);
                }
            }
            Err(Failure::Deadline) => return Err(Failure::Deadline),
            Err(_) => continue,
        }
    }
    if Instant::now() >= until {
        return Err(Failure::Deadline);
    }
    Ok(days)
}

type Keys = Set<(String, Date)>;

#[derive(Default)]
pub(super) struct Reports {
    reported: Option<Keys>,
}

fn changes(
    reported: &Keys,
    found: &[Mismatch],
    failed: &[Week],
) -> (Keys, Option<(&'static str, String)>) {
    let mut next = Keys::new();
    let mut fresh = crate::IndexMap::new();
    let mut counts = Days::<usize>::new();
    for m in found {
        let key = (m.group.clone(), m.day);
        if next.insert(key.clone()) {
            *counts.entry(m.day).or_default() += 1;
        }
        if !reported.contains(&key) {
            let row = fresh.entry(key).or_insert(m);
            if m.total > row.total {
                *row = m;
            }
        }
    }
    // После ошибки чтения недели повторные предупреждения по старым данным не нужны.
    next.extend(
        reported
            .iter()
            .filter(|(_, day)| failed.iter().any(|(a, b)| a <= day && day <= b))
            .cloned(),
    );
    if fresh.is_empty() {
        return (next, None);
    }
    let loud = fresh.values().any(|m| m.total >= 3 || counts[&m.day] >= 2);
    let kind = if loud {
        "crosscheck"
    } else {
        "crosscheck-quiet"
    };
    let mut text = fresh
        .values()
        .take(5)
        .map(|m| {
            format!(
                "{} {} — сошлось {} из {}",
                m.group,
                m.day.format("%d.%m"),
                m.matched,
                m.total
            )
        })
        .collect::<Vec<_>>()
        .join("; ");
    if fresh.len() > 5 {
        text += &format!(" и ещё {}", fresh.len() - 5)
    }
    (
        next,
        Some((
            kind,
            format!(
                "Лист групп расходится с листом преподавателей: {text}. Возможно, съехала колонка или колледж исправил только один лист."
            ),
        )),
    )
}

impl Reports {
    pub(super) async fn check(
        &mut self,
        dir: &Path,
        book: &mut Book,
        snapshot: &Snapshot,
        today: Date,
    ) {
        let until = deadline();
        let Ok(tabs) = book.list(until, 3600).await else {
            return;
        };
        let mut broken = Vec::new();
        let mut failed = Vec::new();
        let mut found = Vec::new();
        let mut checked = 0;
        for (gid, title, period) in sheets(&tabs, today) {
            let Some((first, last)) = period else {
                broken.push(title);
                continue;
            };
            if last < today || first > today + AHEAD {
                continue;
            }
            let pairs = book
                .csv(gid, until)
                .await
                .and_then(|text| teacher_sheet::parse(&text).map_err(|_| Failure::Invalid));
            match pairs {
                Ok(pairs) => {
                    checked += pairs.len();
                    found.extend(teacher_sheet::check(snapshot, pairs, today));
                }
                Err(error) => {
                    failed.push((first, last));
                    if !error.is_network() {
                        broken.push(title)
                    }
                }
            }
        }
        eprintln!(
            "Сверка с листами преподавателей: пар {checked}, расхождений {}",
            found.len()
        );
        if broken.is_empty() {
            alerts::forget(dir, "crosscheck-sheet")
        } else {
            let names = broken
                .iter()
                .take(3)
                .map(|t| format!("«{t}»"))
                .collect::<Vec<_>>()
                .join("; ");
            alerts::notify(dir,"crosscheck-sheet",&format!("Сверка с листами преподавателей не читает: {names}. Проверь имя и раскладку листа."),false).await;
        }
        let current = self
            .reported
            .get_or_insert_with(|| read(dir, "crosscheck.json").unwrap_or_default());
        let (next, message) = changes(current, &found, &failed);
        if next != *current {
            *current = next;
            if let Err(e) = save(dir, "crosscheck.json", current) {
                eprintln!("Не удалось сохранить результаты сверки ({})", e.kind());
            }
        }
        if let Some((kind, text)) = message {
            alerts::notify(dir, kind, &text, false).await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Group, groups::gid};

    fn day() -> Date {
        "2026-12-21".parse().unwrap()
    }

    fn rows(group: &str, subject: &str, count: usize) -> Vec<Pair> {
        let mut csv = "Преподаватель,Пара,Время,21.12.2026\n".to_owned();
        for n in 1..=count {
            csv += &format!("Лектор,{n},,{subject}\n,,,{group}\n");
        }
        teacher_sheet::parse(&csv).unwrap()
    }

    #[test]
    fn teacher_weeks_resolve_across_new_year_and_omit_hidden_tabs() {
        let period = week("преподаватели 28.12—03.01", day()).unwrap();
        assert_eq!(
            period,
            ("2026-12-28".parse().unwrap(), "2027-01-03".parse().unwrap())
        );
        assert_eq!(
            week("ПРЕПОД 21.-26.12", day()),
            Some((day(), day() + Duration::days(5)))
        );
        assert_eq!(week("группы 21.-26.12", day()), None);
        assert_eq!(week("препод 21.-26", day()), None);
        let mut tab = Tab {
            title: "Преподаватели 21.12–26.12".into(),
            gid: Some("1".into()),
            hidden: true,
        };
        assert_eq!(sheets(std::slice::from_ref(&tab), day()).count(), 0);
        tab.hidden = false;
        assert_eq!(sheets(&[tab], day()).count(), 1);
    }

    #[test]
    fn copies_cannot_confirm_a_disputed_day() {
        let slot = (day(), day());
        let mut selected = Days::from([(day(), vec![])]);
        let mut conflicts = Set::new();
        for _ in 0..2 {
            merge(
                &mut selected,
                &mut conflicts,
                slot,
                rows("А-123", "Биология", 2),
            );
            assert_eq!(selected[&day()].len(), 2);
        }
        merge(
            &mut selected,
            &mut conflicts,
            slot,
            rows("А-123", "Химия", 2),
        );
        merge(
            &mut selected,
            &mut conflicts,
            slot,
            rows("А-123", "Биология", 2),
        );
        assert!(selected[&day()].is_empty());
    }

    #[test]
    fn one_warning_per_group_and_day_even_after_an_outage() {
        let mut snap = Snapshot {
            dates: vec![day()],
            ..Default::default()
        };
        for name in ["А-123", "Б-555"] {
            snap.groups.push(Group {
                name: name.into(),
                id: gid(name),
                column: 4,
            });
        }
        let mut mismatch = teacher_sheet::check(&snap, rows("А-123", "Химия", 2), day());
        let (reported, msg) = changes(&Keys::new(), &mismatch, &[]);
        assert_eq!(msg.unwrap().0, "crosscheck-quiet");
        assert_eq!(reported.len(), 1);
        let (keep, msg) = changes(&reported, &[], &[(day(), day())]);
        assert_eq!(keep, reported);
        assert!(msg.is_none());
        assert!(changes(&keep, &mismatch, &[]).1.is_none());
        mismatch.extend(teacher_sheet::check(
            &snap,
            rows("Б-555", "Физика", 2),
            day(),
        ));
        assert_eq!(changes(&keep, &mismatch, &[]).1.unwrap().0, "crosscheck");
        let loud = teacher_sheet::check(&snap, rows("А-123", "Химия", 3), day());
        assert_eq!(changes(&Keys::new(), &loud, &[]).1.unwrap().0, "crosscheck");
        assert!(changes(&keep, &[], &[]).0.is_empty());
        snap.unread
            .insert(gid("А-123"), Days::from([(day(), false)]));
        assert!(teacher_sheet::check(&snap, rows("А-123", "Химия", 3), day()).is_empty());
        assert!(
            teacher_sheet::check(&snap, rows("Б-555", "Физика", 2), day().succ_opt().unwrap())
                .is_empty()
        );
    }
}
