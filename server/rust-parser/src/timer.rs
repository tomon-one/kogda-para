use crate::{Date, Map, Set};
use chrono::{NaiveTime, Timelike};
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
pub(crate) struct Plan {
    pub(crate) starts: Vec<String>,
    pub(crate) hours: [u32; 2],
    pub(crate) interval: u32,
    pub(crate) before: i32,
    pub(crate) day: Date,
    pub(crate) start: Option<u32>,
    pub(crate) recheck: bool,
    pub(crate) retry: Option<Failure>,
    pub(crate) book_retry: Option<(Date, u32, Check)>,
}

#[derive(Clone, Copy, Deserialize)]
pub(crate) struct Failure {
    pub(crate) day: Date,
    pub(crate) minute: u32,
    pub(crate) check: Option<Check>,
    pub(crate) force: bool,
    pub(crate) searched: bool,
}

#[derive(Clone, Copy, Deserialize, Serialize, Debug, PartialEq)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Check {
    Regular,
    Retry,
}

#[derive(Default, Serialize, Debug, PartialEq)]
pub(crate) struct Action {
    pub(crate) refresh: Option<Check>,
    pub(crate) watch: Option<Check>,
    pub(crate) force: bool,
}

fn plan(
    starts: Vec<String>,
    [first, last]: [u32; 2],
    interval: u32,
    before: i32,
) -> (Set<u32>, Set<u32>) {
    let hours = (first.min(24) * 60)..((last.min(23) + 1) * 60);
    // Шаг отсчитывается заново с начала каждого часа.
    let mut regular: Set<_> = hours
        .clone()
        .filter(|m| (m % 60).is_multiple_of(interval))
        .collect();
    for start in starts {
        let Ok(time) = NaiveTime::parse_from_str(&start, "%H:%M") else {
            continue;
        };
        let bell = time.hour() * 60 + time.minute();
        for offset in [before.saturating_neg(), -10, -5, 0, 5, 10] {
            if let Some(at) = bell
                .checked_add_signed(offset)
                .filter(|m| hours.contains(m))
            {
                regular.insert(at);
            }
        }
    }
    (regular, hours.step_by(30).collect())
}

impl Plan {
    // Ожидающий повтор может занять любую свободную минуту до конца дня.
    // Передаём одинаковые задания подряд одним интервалом.
    pub(crate) fn runs(self) -> Vec<(u32, u32, Action)> {
        let mut runs: Vec<(u32, u32, Action)> = Vec::new();
        for (minute, action) in self.actions() {
            if let Some((_, end, previous)) = runs.last_mut()
                && *end + 1 == minute
                && *previous == action
            {
                *end = minute;
            } else {
                runs.push((minute, minute, action));
            }
        }
        runs
    }

    pub(crate) fn actions(self) -> Map<u32, Action> {
        let [first, last] = self.hours;
        let (regular, watch) = plan(self.starts, self.hours, self.interval, self.before);
        let retry = self
            .retry
            .filter(|f| f.day == self.day && (f.searched || f.check == Some(Check::Regular)));
        let deep = retry.as_ref().is_some_and(|f| f.force || f.searched);
        let book = self
            .book_retry
            .filter(|(day, _, check)| *day == self.day && *check == Check::Regular);
        let mut actions = Map::new();
        // Слоты повтора действуют до первой свободной минуты. После попытки
        // служба сбрасывает причину, даже если сеть по-прежнему недоступна.
        for minute in first.min(24) * 60..(last.min(23) + 1) * 60 {
            let search = watch.contains(&minute);
            let recheck = search && self.recheck;
            let refresh = if self.start == Some(minute) || regular.contains(&minute) || recheck {
                Some(Check::Regular)
            } else if retry
                .as_ref()
                .is_some_and(|f| minute >= f.minute.saturating_add(2))
            {
                Some(Check::Retry)
            } else {
                None
            };
            let watch = if search {
                Some(Check::Regular)
            } else if book.is_some_and(|(_, at, _)| minute >= at.saturating_add(2)) {
                Some(Check::Retry)
            } else {
                None
            };
            if refresh.is_some() || watch.is_some() {
                let force = minute == first * 60 || recheck || deep;
                actions.insert(
                    minute,
                    Action {
                        refresh,
                        watch,
                        force,
                    },
                );
            }
        }
        actions
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn plan_clips_bell_checks_and_restarts_the_step_each_hour() {
        let (regular, watch) = plan(vec!["06:01".into(), "07:59".into()], [6, 7], 17, 20);
        assert_eq!(
            json!(regular),
            json!([
                360, 361, 366, 371, 377, 394, 411, 420, 437, 454, 459, 469, 471, 474, 479
            ])
        );
        assert_eq!(json!(watch), json!([360, 390, 420, 450]));
    }

    #[test]
    fn schedule_and_book_retries_are_independent_and_expire_at_midnight() {
        let day = Date::from_ymd_opt(2027, 1, 11).unwrap();
        let plan = |today| Plan {
            starts: vec!["08:20".into()],
            hours: [6, 23],
            interval: 20,
            before: 20,
            day: today,
            start: None,
            recheck: false,
            retry: Some(Failure {
                day,
                minute: 498,
                check: Some(Check::Regular),
                force: true,
                searched: false,
            }),
            book_retry: Some((day, 499, Check::Regular)),
        };
        let mut repeated = plan(day);
        repeated.retry.as_mut().unwrap().check = Some(Check::Retry);
        repeated.book_retry = Some((day, 499, Check::Retry));
        assert!(!repeated.actions().contains_key(&501));
        let actions = plan(day).actions();
        let runs = plan(day).runs();
        assert!(runs.len() < actions.len() / 3);
        for (start, end, action) in runs {
            for minute in start..=end {
                assert_eq!(action, actions[&minute]);
            }
        }
        assert!(!actions.contains_key(&499));
        assert_eq!(actions[&500].refresh, Some(Check::Regular));
        assert!(actions[&500].force);
        assert_eq!(actions[&500].watch, None);
        assert_eq!(actions[&501].watch, Some(Check::Retry));
        assert_eq!(actions[&501].refresh, Some(Check::Retry));
        let tomorrow = plan(day.succ_opt().unwrap()).actions();
        assert!(!tomorrow.contains_key(&501));
        assert!(!tomorrow[&500].force);
    }
}
