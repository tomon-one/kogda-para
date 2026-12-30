mod gates;
mod merge;
pub(crate) mod shift;
mod short_shift;
#[cfg(test)]
mod tests;

use crate::{
    ByGroup, Date, Days, Failure, Lesson, Limits, Request, Set, Snapshot, TeacherPair, schedule,
};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use std::io;

#[derive(Clone, Deserialize)]
pub(crate) struct Sheet {
    pub(crate) title: String,
    pub(crate) gid: Option<String>,
    pub(crate) text: String,
}

#[derive(Clone, Deserialize)]
pub(crate) struct Window {
    pub(crate) today: Date,
    pub(crate) checked: DateTime<Utc>,
    pub(crate) cleared_since: Days<DateTime<Utc>>,
    pub(crate) sheets: Vec<Sheet>,
    pub(crate) previous: Option<Snapshot>,
    pub(crate) limits: Limits,
    pub(crate) accepting: bool,
    #[serde(default)]
    pub(crate) canary: bool,
    pub(crate) unavailable: Vec<Unavailable>,
    pub(crate) calendar: ByGroup<Days<String>>,
    pub(crate) teacher_pairs: Days<Vec<TeacherPair>>,
}

#[derive(Clone, Deserialize)]
pub(crate) struct Unavailable {
    pub(crate) title: String,
    pub(crate) gid: Option<String>,
    // При сетевом сбое можно вернуть принятую неделю. При отказе по
    // размеру сохраняем причину и предупреждаем о неправильном формате.
    pub(crate) rejected: Option<String>,
}

#[derive(Default, Serialize)]
#[serde(tag = "decision", rename_all = "snake_case")]
pub(crate) enum Decision {
    #[default]
    Empty,
    Pending,
    FetchFailed {
        index: usize,
    },
    Rejected {
        title: Option<String>,
        error: Failure,
    },
    Accept,
}

#[derive(Default, Serialize)]
pub(crate) struct ResultSet {
    #[serde(flatten)]
    pub(crate) decision: Decision,
    #[serde(skip_serializing_if = "Set::is_empty")]
    pub(crate) teacher_days: Set<Date>,
    pub(crate) recheck: bool,
    pub(crate) dropped: ByGroup<String>,
    pub(crate) next_rejected: Option<(String, Failure)>,
    pub(crate) warnings: Vec<String>,
    pub(crate) review: gates::Review,
    #[serde(skip)]
    pub(crate) snapshot: Option<Snapshot>,
}

impl ResultSet {
    fn exclude(&mut self, title: String, mut error: Failure, fatal: bool) {
        let small = error.kind == "SheetTooSmall";
        if !fatal {
            let why = if small {
                "ещё недописан"
            } else {
                "отвергнут"
            };
            self.dropped.insert(
                title.clone(),
                format!("следующий лист {why}: {}", error.message),
            );
            if small {
                return;
            }
        }
        error.message = format!("лист '{title}': {}", error.message);
        self.next_rejected = Some((title, error));
    }

    fn reject_sheet(&mut self) {
        if let Some((title, error)) = self.next_rejected.take() {
            self.decision = Decision::Rejected {
                title: Some(title),
                error,
            };
        }
    }
}

fn lessons<'a>(s: &'a Snapshot, id: &str, day: Date) -> &'a [Lesson] {
    s.schedule
        .get(id)
        .and_then(|d| d.get(&day))
        .map_or(&[], Vec::as_slice)
}

fn near(old: &Snapshot, current: &Snapshot) -> bool {
    let (Some(first), Some(last)) = (current.dates.iter().min(), old.dates.iter().max()) else {
        return false;
    };
    (0..=3).contains(&(*first - *last).num_days())
        || current.dates.iter().any(|d| old.dates.contains(d))
}

fn changed(message: String) -> Failure {
    Failure {
        kind: "ChangedAgainstPrevious",
        message,
        starts: None,
    }
}

fn missing_day(title: &str, day: Date) -> Failure {
    Failure {
        kind: "SheetNotFound",
        message: format!("новый набор листов ('{title}') не покрывает {day}, прежний покрывал"),
        starts: None,
    }
}

fn parse(w: Window, out: &mut ResultSet) -> Result<(), Failure> {
    let mut first_rows = crate::Map::new();
    let mut req = Request {
        text: String::new(),
        sheet_title: String::new(),
        gid: None,
        around: Some(w.today),
        limits: w.limits,
        previous: w.previous,
        teacher_pairs: w.teacher_pairs,
        request_teacher_pairs: !w.canary,
    };
    let previous_today = req.previous.as_ref().filter(|s| s.dates.contains(&w.today));
    let today_gid = previous_today
        .and_then(|s| s.places.get(&w.today))
        .and_then(|p| p.gid.as_ref());
    let mut moved_today = None;
    let mut network = None;
    for (index, missing) in w.unavailable.iter().enumerate() {
        if let Some(reason) = &missing.rejected {
            out.exclude(missing.title.clone(), Failure::from(reason.clone()), false);
        } else {
            network = Some(index);
            out.dropped
                .insert(missing.title.clone(), "следующий лист не скачался".into());
        }
    }
    for sheet in w.sheets {
        req.text = sheet.text;
        req.sheet_title = sheet.title;
        req.gid = sheet.gid;
        let old = req.previous.as_ref();
        let checked = schedule::parse_sheet(&req, &mut out.teacher_days).and_then(|mut current| {
            if let Some(gid) = req.gid.as_ref().filter(|s| !s.is_empty()) {
                first_rows.insert(gid.clone(), std::mem::take(&mut current.first_rows));
            }
            gates::restore(&mut current, old);
            out.warnings.extend(shift::check(
                &current,
                old,
                out.snapshot.as_ref(),
                w.accepting,
            )?);
            // Сначала проверяем длинные сдвиги, пока спорные блоки ещё на месте.
            if !w.accepting
                && !w.canary
                && short_shift::check(
                    &mut current,
                    old,
                    w.today,
                    &req.teacher_pairs,
                    &mut out.teacher_days,
                )?
            {
                out.recheck = true;
                gates::restore(&mut current, old);
            }
            if let (Some(before), Some(gid)) = (old.filter(|_| !w.accepting), req.gid.as_deref()) {
                gates::names(before, &current, gid)?;
            }
            Ok(current)
        });
        match checked {
            Ok(current) => match &mut out.snapshot {
                Some(first) => merge::merge(first, current, true)?,
                None => out.snapshot = Some(current),
            },
            Err(failure) => {
                if w.canary
                    || !matches!(
                        failure.kind,
                        "SourceFormatChanged" | "ChangedAgainstPrevious" | "SheetTooSmall"
                    )
                {
                    return Err(failure);
                }
                let draft =
                    failure.kind == "SheetTooSmall" && failure.starts.is_some_and(|d| d > w.today);
                let active = today_gid.is_some() && req.gid.as_ref() == today_gid;
                let fatal = (out.snapshot.is_none() || active) && !draft;
                if active && draft {
                    moved_today = Some(req.sheet_title.clone());
                }
                out.exclude(req.sheet_title, failure, fatal);
                if fatal {
                    out.reject_sheet();
                    return Ok(());
                }
            }
        }
    }
    let Some(current) = out.snapshot.as_mut() else {
        if let Some(index) = network {
            out.decision = Decision::FetchFailed { index };
        } else if out.next_rejected.is_some() {
            out.reject_sheet();
        } else if let Some(title) = out.dropped.keys().next() {
            if previous_today.is_some() {
                return Err(missing_day(title, w.today));
            }
            out.decision = Decision::Pending;
        }
        return Ok(());
    };

    // Пустая или частично заполненная дата на соседнем листе не заменяет
    // недоступный лист. Проверяем до подстановки сохранённых пар.
    let incomplete = previous_today.is_some_and(|old| {
        !current.dates.contains(&w.today) || merge::adds_groups(current, old, w.today)
    });
    if incomplete && let Some(title) = moved_today {
        return Err(missing_day(&title, w.today));
    }
    if incomplete
        && let Some(gid) = today_gid
        && let Some((index, missing)) = w
            .unavailable
            .iter()
            .enumerate()
            .find(|(_, s)| s.gid.as_ref() == Some(gid))
    {
        if let Some(reason) = &missing.rejected {
            out.exclude(missing.title.clone(), Failure::from(reason.clone()), true);
            out.reject_sheet();
        } else {
            out.decision = Decision::FetchFailed { index };
        }
        return Ok(());
    }
    if current.dates.last().is_some_and(|last| *last < w.today) {
        if out.next_rejected.is_some() {
            out.reject_sheet();
            return Ok(());
        }
        if let Some(index) = network {
            out.decision = Decision::FetchFailed { index };
            return Ok(());
        }
    }
    if let Some(old) = req.previous.as_ref() {
        for missing in w.unavailable {
            if missing.rejected.is_none()
                && let Some(gid) = missing.gid
                && let Some(part) = merge::retain(old, missing.title, gid)
            {
                merge::merge(current, part, false)?;
            }
        }
        // Утренняя проверка читает только один лист из общего снимка.
        let dropped = !out.dropped.is_empty() || (w.canary && old.sheet_columns.len() > 1);
        if !w.accepting {
            gates::groups(old, current, &mut out.warnings)?;
            out.review = gates::review(old, current, w.today, dropped, &w.calendar)?;
            if !w.canary {
                out.review.check_retyped(
                    old,
                    current,
                    &first_rows,
                    &req.teacher_pairs,
                    &mut out.teacher_days,
                );
            }
            out.review
                .check_cleared(w.checked, &w.cleared_since, &mut out.warnings)?;
        }
        out.review.emptied = gates::emptied(old, current, w.today, dropped, &w.calendar);
        // Неделю могли перенести в другую вкладку. Даже при ручном приёме
        // сперва заново ищем лист, не заменяя известное расписание пустотой.
        if !w.canary && previous_today.is_some() && !current.dates.contains(&w.today) {
            return Err(missing_day(&current.sheet_title, w.today));
        }
    }
    current.unread_since = if current.unread.is_empty() {
        None
    } else {
        req.previous
            .as_ref()
            .filter(|old| !old.unread.is_empty())
            .and_then(|old| old.unread_since.clone())
            .or_else(|| Some(w.checked.to_rfc3339()))
    };
    out.decision = Decision::Accept;
    Ok(())
}

pub(crate) fn evaluate(request: Window) -> ResultSet {
    let mut result = ResultSet::default();
    if let Err(failure) = parse(request, &mut result) {
        result.decision = Decision::Rejected {
            title: None,
            error: failure,
        };
    }
    if let Some(snapshot) = &mut result.snapshot {
        snapshot.unnamed.clear();
        snapshot.day_rows.clear();
    }
    result
}

pub(super) fn run(input: Vec<u8>, mut output: impl io::Write) -> io::Result<()> {
    let request = serde_json::from_slice(&input)?;
    drop(input);
    let result = evaluate(request);
    serde_json::to_writer(&mut output, &result)?;
    if matches!(result.decision, Decision::Accept) {
        // Вторая строка сразу идёт в snapshot.json. Рабочие колонки и строки
        // нужны только для сверки, координаты для ссылок уже лежат в places.
        let snapshot = result.snapshot.ok_or(io::ErrorKind::InvalidData)?;
        writeln!(output)?;
        serde_json::to_writer(output, &snapshot)?;
    }
    Ok(())
}
