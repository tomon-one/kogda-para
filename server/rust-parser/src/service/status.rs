use super::{Issue, Settings, read, save, utc};
use crate::{Date, Snapshot, alerts, fetch::Failure, window::ResultSet};
use chrono::{DateTime, SecondsFormat, Utc};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::path::Path;

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
pub(super) struct Status {
    pub(super) since: Option<DateTime<Utc>>,
    error: Option<String>,
    fetch_only: bool,
    fetch_since: Option<DateTime<Utc>>,
    alerted: bool,
    #[serde(skip)]
    pub pending: crate::Map<String, String>,
}

impl Issue {
    pub fn message(&self) -> (&'static str, String) {
        match self {
            Self::Download(Failure::Closed) => ("closed", "Таблица колледжа закрыта.".into()),
            Self::Download(Failure::TooLarge) => {
                ("format", "Таблица больше допустимого размера.".into())
            }
            Self::Download(Failure::Invalid) => {
                ("format", "Неверный формат ответа таблицы.".into())
            }
            Self::Download(e) => ("fetch", format!("Таблица не прочиталась ({e:?}).")),
            Self::Missing | Self::Moved(_) => ("sheet", "Не найден лист на сегодня.".into()),
            Self::Format(detail) => ("format", format!("Изменился формат таблицы. {detail}")),
            Self::Disk => ("disk", "Снимок не записался на диск.".into()),
            Self::Internal => ("error", "Сбой при обновлении расписания.".into()),
        }
    }
}

impl Status {
    pub fn open(dir: &Path) -> Self {
        read(dir, "failing.json").unwrap_or_default()
    }

    pub fn healthy(&self) -> bool {
        self.since
            .is_none_or(|since| self.fetch_only && utc() - since < chrono::Duration::minutes(30))
    }

    fn publish(&self, dir: &Path, loaded: bool, checked: Option<DateTime<Utc>>) {
        let status = if !loaded {
            "empty"
        } else if self.healthy() {
            "ok"
        } else {
            "stale"
        };
        let stamp = |t: DateTime<Utc>| t.to_rfc3339_opts(SecondsFormat::Secs, true);
        let file = "refresh-status.json";
        if let Err(e) = super::write_json(
            dir,
            file,
            &json!({"status":status,"checked":checked.map(stamp),
            "since":self.since.map(stamp),"error":if status=="ok"{None}else{self.error.as_ref()}}),
        ) {
            eprintln!("не удалось записать {file}: {e}");
            // Переименование скрывает устаревший статус ok, даже если на диске нет места для нового файла.
            if let Err(error) = std::fs::rename(dir.join(file), dir.join("refresh-status.failed")) {
                eprintln!("не удалось пометить отказ записи статуса: {error}");
            }
        }
    }

    pub fn freeze(&mut self, dir: &Path, loaded: bool) {
        self.since.get_or_insert_with(utc);
        self.fetch_only = false;
        self.error = Some("Обновление приостановлено.".into());
        save(dir, "failing.json", self);
        let checked = read::<serde_json::Value>(dir, "refresh-status.json")
            .and_then(|v| v["checked"].as_str()?.parse().ok());
        self.publish(dir, loaded, checked);
    }

    pub async fn fail(&mut self, dir: &Path, loaded: bool, issue: Issue) {
        let (kind, message) = issue.message();
        let now = utc();
        if self.since.is_none() {
            self.since = Some(now);
            self.fetch_only = true;
        }
        self.fetch_only &= kind == "fetch";
        if kind != "fetch" || self.fetch_only {
            self.error = Some(message.clone());
        }
        let warn = if kind == "fetch" {
            now - *self.fetch_since.get_or_insert(now) >= chrono::Duration::minutes(30)
        } else {
            self.fetch_since = None;
            true
        };
        save(dir, "failing.json", self);
        self.publish(dir, loaded, Some(now));
        eprintln!("{kind}: {message}");
        if warn && alerts::notify(dir, kind, &message, false).await {
            self.alerted = true;
            save(dir, "failing.json", self);
        }
    }

    pub async fn ok(&mut self, dir: &Path, lever: bool) {
        if let Err(e) = std::fs::remove_file(dir.join("college-editing"))
            && e.kind() != std::io::ErrorKind::NotFound
        {
            eprintln!("не снят признак правки таблицы: {e}");
        }
        let recovered = self.alerted;

        if self.since.is_some() {
            self.error = None;
            self.since = None;
            self.fetch_since = None;
            self.alerted = false;
            self.fetch_only = false;
            if let Err(e) = std::fs::remove_file(dir.join("failing.json")) {
                eprintln!("не снят признак сбоя: {e}");
            }
            for kind in [
                "closed", "sheet", "format", "disk", "fetch", "error", "crash",
            ] {
                alerts::forget(dir, kind);
            }
        }
        self.publish(dir, true, Some(utc()));
        if recovered {
            alerts::notify(
                dir,
                "recovered",
                if lever {
                    "Расписание принято вручную."
                } else {
                    "Расписание снова обновляется."
                },
                true,
            )
            .await;
        }
    }

    pub async fn events(&mut self, dir: &Path) {
        for (kind, text) in std::mem::take(&mut self.pending) {
            if !alerts::notify(dir, &kind, &text, false).await {
                self.pending.insert(kind, text);
            }
        }
    }

    pub async fn accepted(
        &mut self,
        cfg: &Settings,
        today: Date,
        old: Option<&Snapshot>,
        new: &Snapshot,
        result: &ResultSet,
    ) {
        let dir = &cfg.dir;
        let unread = |snapshot: &Snapshot| {
            snapshot
                .unread
                .iter()
                .filter(|(id, _)| !cfg.quiet.contains(*id))
                .flat_map(|(id, days)| days.range(today..).map(move |(&day, _)| (day, id.clone())))
                .collect::<crate::Set<_>>()
        };
        let before = old.map(unread).unwrap_or_default();
        let after = unread(new);
        if !after.is_empty() {
            if !after.is_subset(&before) {
                alerts::forget(dir, "unread");
            }
            let sample = after
                .iter()
                .take(5)
                .map(|(day, id)| format!("{id} {day}"))
                .collect::<Vec<_>>()
                .join(", ");
            alerts::notify(
                dir,
                "unread",
                &format!("Непрочитанных дней у групп — {}. {sample}", after.len()),
                false,
            )
            .await;
        } else if !before.is_empty() {
            alerts::forget(dir, "unread");
            alerts::notify(dir, "unread-ok", "Все дни с сегодняшнего прочитаны.", true).await;
        }
        if let Some((title, e)) = &result.next_rejected {
            alerts::notify(
                dir,
                "next-format",
                &format!("Следующий лист «{title}» отклонён. {}", e.message),
                false,
            )
            .await;
        }
        if !result.warnings.is_empty() {
            alerts::notify(
                dir,
                "strangers",
                &result.warnings[..result.warnings.len().min(2)].join(". "),
                false,
            )
            .await;
        }
        if !result.review.emptied.is_empty() {
            let sample = result
                .review
                .emptied
                .iter()
                .take(3)
                .map(|(name, day, _)| format!("{name} с {day}"))
                .collect::<Vec<_>>();
            self.pending.insert(
                "emptied".into(),
                format!("Пропали все будущие пары. {}", sample.join(", ")),
            );
        }
        if let Some((day, grid)) = new.bells.iter().find(|(day, grid)| {
            let usual = crate::api_schedule::TIMETABLE.bells_on(**day);
            old.and_then(|s| s.bells.get(day)) != Some(*grid)
                && grid.iter().any(|(n, t)| usual.get(n) != Some(t))
        }) {
            let spans = grid.values().map(|t| t.join("–")).collect::<Vec<_>>();
            self.pending.insert(
                "bells".into(),
                format!("На {day} особые звонки. {}", spans.join(", ")),
            );
        }
        self.events(dir).await;
    }
}
