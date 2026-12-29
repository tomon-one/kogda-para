use super::{
    Issue, Job, read, save,
    source::{Input, Turn},
    utc,
};
use crate::{
    Date, Map, Snapshot, alerts,
    api_schedule::teachers,
    auxiliary,
    fetch::Failure,
    storage,
    window::{self, Decision, ResultSet, Window},
};
use serde_json::{Value, json};
use std::{
    fs,
    io::{Cursor, Read},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::time::{Instant, timeout_at};

fn accept(dir: &Path) -> bool {
    let path = dir.join("accept-next");
    match path
        .metadata()
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.elapsed().ok())
    {
        Some(age) if age <= Duration::from_secs(7200) => true,
        Some(_) => {
            let _ = fs::remove_file(path);
            false
        }
        None => false,
    }
}

fn archive(dir: &Path, input: &Input, result: &ResultSet) {
    let stamp = super::now().format("%Y-%m-%d-%H%M").to_string();
    for (sheet, (_, digest)) in input.sheets.iter().zip(&input.hashes) {
        let reason = match &result.decision {
            Decision::Rejected { title, error }
                if title.as_ref().is_none_or(|t| t == &sheet.title) =>
            {
                Some(&error.message)
            }
            _ => result.dropped.get(&sheet.title),
        };
        let mut header=json!({"stamp":stamp,"digest":digest,"gid":sheet.gid.as_deref().unwrap_or("unknown"),"size":sheet.text.len(),"rejected":reason}).to_string();
        header.push('\n');
        if let Err(e) = storage::archive(dir, Cursor::new(header).chain(sheet.text.as_bytes())) {
            eprintln!("не удалось сохранить выгрузку: {e}");
        }
    }
}

fn remember(dir: &Path, today: Date, snapshot: &Snapshot) {
    let mut seen: Map<String, Value> = read(dir, "teachers_seen.json").unwrap_or_default();
    seen.retain(|_, entry| {
        entry["name"].is_string()
            && entry["seen"]
                .as_str()
                .and_then(|s| s.parse::<Date>().ok())
                .is_some_and(|d| d >= today - chrono::Days::new(60))
    });
    let names = teachers::Index::new(snapshot).list("");
    for teacher in names["teachers"].as_array().into_iter().flatten() {
        if let Some(id) = teacher["id"].as_str() {
            seen.insert(id.into(), json!({"seen":today,"name":teacher["name"]}));
        }
    }
    save(dir, "teachers_seen.json", &seen);
}

impl Job {
    pub(super) async fn evaluate(
        &mut self,
        turn: &mut Turn<'_>,
        input: &Input,
        accepting: bool,
    ) -> Result<ResultSet, Issue> {
        let cleared_since = std::mem::take(&mut self.cleared);
        let calendar = self
            .snapshot
            .as_ref()
            .map(|old| auxiliary::calendar(&turn.cfg.dir, old))
            .unwrap_or_default();
        let mut evidence = Map::new();
        loop {
            if Instant::now() >= turn.deadline {
                return Err(Failure::Deadline.into());
            }
            let request = Window {
                today: turn.day,
                checked: utc(),
                cleared_since: cleared_since.clone(),
                limits: turn.cfg.limits,
                accepting,
                canary: turn.canary,
                sheets: input.sheets.clone(),
                unavailable: input.unavailable.clone(),
                previous: self.snapshot.as_deref().cloned(),
                calendar: calendar.clone(),
                teacher_pairs: evidence.clone(),
            };
            let parse = tokio::task::spawn_blocking(move || window::evaluate(request));
            let out = timeout_at(
                turn.deadline.min(Instant::now() + Duration::from_secs(30)),
                parse,
            )
            .await
            .map_err(|_| Failure::Deadline)?
            .map_err(|_| Issue::Internal)?;
            if out.teacher_days.is_empty() {
                self.cleared = out.review.cleared_since.clone();
                return Ok(out);
            }
            if out.teacher_days.iter().any(|d| evidence.contains_key(d)) {
                return Err(Issue::Internal);
            }
            evidence.extend(
                auxiliary::evidence(turn.book, turn.day, &out.teacher_days, turn.deadline).await?,
            );
        }
    }

    async fn attempt(&mut self, turn: &mut Turn<'_>, force: bool) -> Result<(), Issue> {
        let cfg = turn.cfg;
        let dir = &cfg.dir;
        let today = turn.day;
        let mut lost = Vec::new();
        let mut missing = None;
        let accepting = accept(dir);
        let (data, mut result) = loop {
            let retry = !lost.is_empty();
            let input = match self.source.load(turn, force || retry, &lost, missing).await {
                Err(Issue::Moved(sheet)) if !retry => {
                    lost.push(sheet);
                    turn.tabs = None;
                    continue;
                }
                r => r?,
            };
            self.retryable |= input.errors.iter().any(Failure::is_network);
            if !force
                && !retry
                && !accepting
                && !(self.recheck && self.status.since.is_some())
                && let Some(old) = self.snapshot.as_ref()
                && self.source.same(&input, old, today)
            {
                self.cleared.clear();
                if !covers(old, today) {
                    self.source.selected.clear();
                }
                self.status.ok(dir, false).await;
                return Ok(());
            }
            let out = self.evaluate(turn, &input, accepting).await?;
            if !retry
                && matches!(&out.decision,Decision::Rejected{error,..} if error.kind=="SheetNotFound")
                && cfg.gid.is_none()
            {
                lost = self.source.selected.clone();
                missing = Some(today);
                turn.tabs = None;
                continue;
            }
            break (input, out);
        };
        if Instant::now() >= turn.deadline {
            return Err(Failure::Deadline.into());
        }
        match &result.decision {
            Decision::Accept => {}
            Decision::Pending if self.snapshot.is_some() => {
                archive(dir, &data, &result);
                self.source.dropped = result.dropped;
                self.source.hashes = data.hashes;
                self.status.ok(dir, false).await;
                return Ok(());
            }
            Decision::Rejected { error, .. } => {
                archive(dir, &data, &result);
                if error.kind == "SheetNotFound" {
                    return Err(Issue::Missing);
                }
                return Err(Issue::Format(error.message.clone()));
            }
            Decision::FetchFailed { index } => return Err(data.errors[*index].into()),
            _ => return Err(Issue::Missing),
        }
        let snapshot = result.snapshot.take().ok_or(Issue::Internal)?;
        if !covers(&snapshot, today) {
            self.source.shorten(dir, today, &snapshot);
        }
        let stored = storage::Stored {
            generated: utc(),
            snapshot,
        };
        let bytes = serde_json::to_vec(&stored)?;
        let snapshot = stored.snapshot;
        if Instant::now() >= turn.deadline {
            return Err(Failure::Deadline.into());
        }
        storage::publish(dir, &bytes).map_err(|_| Issue::Disk)?;
        if accepting && let Err(e) = fs::remove_file(dir.join("accept-next")) {
            eprintln!("не удалось снять accept-next: {e}");
        }
        self.recheck = result.recheck;
        let old = self.snapshot.replace(Arc::new(snapshot));
        let current = self.snapshot.as_deref().unwrap();
        remember(dir, today, current);
        self.status.ok(dir, accepting).await;
        eprintln!(
            "снимок принят: {} групп, {} дней",
            current.groups.len(),
            current.dates.len()
        );
        archive(dir, &data, &result);
        self.status
            .accepted(cfg, today, old.as_deref(), current, &result)
            .await;
        self.source.dropped = result.dropped;
        self.source.hashes = data.hashes;
        Ok(())
    }

    pub(super) async fn refresh(&mut self, turn: &mut Turn<'_>, force: bool) {
        let dir = &turn.cfg.dir;
        let crashes = read::<u32>(dir, "refresh.running").unwrap_or(0);
        save(dir, "refresh.running", &crashes.saturating_add(1));
        if crashes >= 2 {
            alerts::notify(dir,"crash","Служба несколько раз остановилась во время обновления. Проверьте журнал и расход памяти.",false).await;
        }
        if !self.status.pending.is_empty() {
            self.status.events(dir).await;
        }
        if let Err(e) = self.attempt(turn, force).await {
            self.retryable |= matches!(e,Issue::Download(f) if f.is_network());
            self.source.selected.clear();
            self.status.fail(dir, self.snapshot.is_some(), e).await;
        }
        let _ = fs::remove_file(dir.join("refresh.running"));
    }
}

fn covers(snapshot: &Snapshot, today: Date) -> bool {
    snapshot.dates.first().is_some_and(|d| *d <= today)
        && snapshot.dates.last().is_some_and(|d| *d >= today)
}
