mod crosscheck;
#[cfg(test)]
mod tests;

pub(crate) use crate::exams::{ExamLink, new_links};
use crate::{
    ByGroup, Date, Days, Snapshot, alerts, exams,
    fetch::{Book, Failure, Tab},
    http_schedule::Calendar,
    retakes,
    service::{read, write_json as save},
};
use chrono::{DateTime, FixedOffset, SecondsFormat, Timelike, Utc};
pub(crate) use crosscheck::evidence;
use serde_json::{Value, json};
use std::{io, path::Path, time::Duration};
use tokio::time::Instant;

type LocalTime = DateTime<FixedOffset>;

fn update(dir: &Path, name: &str, mut data: Value, now: Option<LocalTime>) -> io::Result<()> {
    let mut previous = read::<Value>(dir, name);
    if now.is_some()
        && let Some(map) = previous.as_mut().and_then(Value::as_object_mut)
    {
        map.shift_remove("updated");
    }
    if previous.as_ref() == Some(&data) {
        return Ok(());
    }
    if let Some(now) = now {
        data["updated"] = json!(
            now.with_timezone(&Utc)
                .to_rfc3339_opts(SecondsFormat::Secs, false)
        );
    }
    save(dir, name, &data)
}

pub(crate) fn calendar(directory: &Path, snapshot: &Snapshot) -> ByGroup<Days<String>> {
    let calendar: Calendar = read(directory, "calendar.json").unwrap_or_default();
    snapshot
        .groups
        .iter()
        .map(|g| (g.id.clone(), calendar.states(&g.id)))
        .collect()
}

fn calendar_payload(title: &str, text: String, snapshot: &Snapshot, today: Date) -> Option<Value> {
    let known = snapshot.groups.iter().map(|g| g.name.clone()).collect();
    let mut parsed =
        crate::calendar::parse(crate::calendar::Source::Sheet { text, known, today }).ok()?;
    let states = parsed["states"].as_object_mut()?;
    let groups: serde_json::Map<_, _> = snapshot
        .groups
        .iter()
        .filter_map(|g| states.remove(&g.name).map(|days| (g.id.clone(), days)))
        .collect();
    // Отсутствие календаря или сдвиг колонок не отменяет весь учебный год.
    (!groups.is_empty()).then(|| json!({"sheet":title,"groups":groups}))
}

fn deadline() -> Instant {
    Instant::now() + Duration::from_secs(120)
}

fn last_visible(tabs: Vec<Tab>, keyword: &str) -> Option<(String, String)> {
    tabs.into_iter()
        .rev()
        .filter(|t| !t.hidden && t.title.to_lowercase().contains(keyword))
        .find_map(|t| Some((t.title, t.gid.filter(|id| !id.is_empty())?)))
}

async fn latest(
    book: &mut Book,
    keyword: &str,
    max_age: u64,
) -> Result<Option<(String, String)>, Failure> {
    let until = deadline();
    let tabs = book.list(until, max_age).await?;
    let Some((title, gid)) = last_visible(tabs, keyword) else {
        return Ok(None);
    };
    let text = book.csv(&gid, until).await?;
    Ok(Some((title, text)))
}

async fn refresh_calendar(
    dir: &Path,
    book: &mut Book,
    snapshot: Option<&Snapshot>,
    now: LocalTime,
) -> bool {
    let Some(snapshot) = snapshot else {
        return false;
    };
    let Ok(Some((title, text))) = latest(book, "календарн", 21600).await else {
        return false;
    };
    let Some(data) = calendar_payload(&title, text, snapshot, now.date_naive()) else {
        return false;
    };
    update(dir, "calendar.json", data, Some(now)).is_ok()
}

async fn refresh_exams(dir: &Path, book: &mut Book, snapshot: Option<&Snapshot>, today: Date) {
    let Ok(sheet) = latest(book, "промежуточной аттестации", 3600).await
    else {
        eprintln!("График экзаменов не загружен, остаётся прежний");
        return;
    };
    match exams::payload(sheet.map(|(_, text)| text), today, snapshot) {
        Ok(data) => {
            if let Err(e) = update(dir, "exams.json", data, None) {
                eprintln!("Не записан график экзаменов ({})", e.kind());
            }
        }
        Err(_) => eprintln!("График экзаменов не прочитан, остаётся прежний"),
    }
}

#[derive(Default)]
pub(crate) struct State {
    startup: [bool; 3],
    last: [Option<i64>; 4],
    calendar_failed: bool,
    network_since: Option<LocalTime>,
    reported: crosscheck::Reports,
}

impl State {
    fn due(&mut self, now: LocalTime, [first, last]: [u32; 2], elapsed: u64) -> [bool; 4] {
        let hour = now.hour();
        let minute = now.minute();
        let active = (first..=last).contains(&hour);
        let mut jobs = [
            minute == 7,
            minute == 12,
            hour == first && minute == 23 || self.calendar_failed && minute == 53,
            minute == 37 && hour.saturating_sub(first).is_multiple_of(3),
        ];
        for (i, delay) in [30, 35, 45].into_iter().enumerate() {
            if elapsed >= delay && !self.startup[i] {
                self.startup[i] = true;
                jobs[i] = true;
            }
        }
        let stamp = now.timestamp().div_euclid(60);
        for (job, last) in jobs.iter_mut().zip(&mut self.last) {
            *job &= active && *last != Some(stamp);
            if *job {
                *last = Some(stamp)
            }
        }
        jobs
    }

    async fn refresh_retakes(
        &mut self,
        dir: &Path,
        book: &mut Book,
        snapshot: Option<&Snapshot>,
        now: LocalTime,
    ) {
        // Сбой списка вкладок уже обрабатывается при его получении.
        let until = deadline();
        let Ok(tabs) = book.list(until, 3600).await else {
            return;
        };
        let parsed = if let Some((title, gid)) = last_visible(tabs, "пересдач") {
            match book.csv(&gid, until).await {
                Ok(csv) => retakes::payload(Some((&title, &csv)), now.date_naive(), snapshot),
                Err(e) => {
                    if e.is_network()
                        && now - *self.network_since.get_or_insert(now) < chrono::Duration::hours(3)
                    {
                        return;
                    }
                    Err("сбой загрузки".into())
                }
            }
        } else {
            retakes::payload(None, now.date_naive(), snapshot)
        };
        let Ok(data) = parsed else {
            alerts::notify(
                dir,
                "retakes",
                "Лист пересдач не прочитан. Отдаётся прежний список.",
                false,
            )
            .await;
            return;
        };
        self.network_since = None;
        alerts::forget(dir, "retakes");
        if update(dir, "retakes.json", data, Some(now)).is_err() {
            alerts::notify(
                dir,
                "retakes-disk",
                "Пересдачи не записались на диск.",
                false,
            )
            .await;
        } else {
            alerts::forget(dir, "retakes-disk");
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub(crate) async fn tick(
        &mut self,
        directory: &Path,
        book: &mut Book,
        snapshot: Option<&Snapshot>,
        healthy: bool,
        now: LocalTime,
        hours: [u32; 2],
        started_seconds: u64,
    ) {
        let [retakes, exams, calendar, check] = self.due(now, hours, started_seconds);
        if !(retakes || exams || calendar || check) {
            return;
        }
        if book.paused() {
            self.calendar_failed |= calendar;
            return;
        }
        if retakes {
            self.refresh_retakes(directory, book, snapshot, now).await;
        }
        if exams {
            refresh_exams(directory, book, snapshot, now.date_naive()).await;
        }
        if calendar {
            self.calendar_failed = !refresh_calendar(directory, book, snapshot, now).await;
            if self.calendar_failed {
                eprintln!(
                    "Календарный график не обновился. Следующая попытка в 53 минуты активного часа."
                );
            }
        }
        if check
            && healthy
            && let Some(snapshot) = snapshot
        {
            self.reported
                .check(directory, book, snapshot, now.date_naive())
                .await;
        }
    }
}
