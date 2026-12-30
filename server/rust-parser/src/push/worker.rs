use super::{
    Lines, Payload, Subject, changes, delivery, lookup,
    messages::{self, Job},
    now,
    reminders::Reminders,
    subject,
};
use crate::{
    Date, Map, Set, auxiliary,
    http::{Config, FileCache},
    http_schedule::View,
    service::{read, write_json},
    window::shift,
};
use chrono::{NaiveDateTime, Timelike};
use serde_json::{Value, json};
use std::{
    io,
    path::Path,
    sync::Arc,
    time::{Duration, Instant},
};

type Updates = Map<Subject, Lines>;

struct Worker {
    view: Option<Arc<View>>,
    exam_cache: FileCache<Value>,
    exams: Option<Arc<Value>>,
    missing: Map<Subject, Instant>,
    held: Updates,
    reminders: Reminders,
    last: Option<(Date, u32, u32)>,
    checked: Instant,
}

#[derive(Default)]
struct Batch {
    jobs: Vec<Job>,
    suspects: Vec<String>,
    check: bool,
}

fn enabled(sub: &Value) -> bool {
    sub["changes"] == true && sub["gone"].is_null()
}

fn exam_updates(added: Vec<auxiliary::ExamLink>, wanted: &Set<Subject>, updates: &mut Updates) {
    for event in added {
        let text = format!(
            "Ссылка на экзамен · {} {} · {}",
            messages::day_label(event.day),
            event.time,
            event.title
        );
        let line = (event.day, text);
        for who in event.audience {
            let Some((kind, id)) = who.split_once(':') else {
                continue;
            };
            let key = (kind.to_owned(), id.to_owned());
            if wanted.contains(&key) {
                let lines = updates.entry(key).or_default();
                if !lines.contains(&line) {
                    lines.push(line.clone());
                }
            }
        }
    }
}

fn save_held(dir: &Path, held: &Updates) -> io::Result<()> {
    let rows: Vec<_> = held
        .iter()
        .map(|((kind, id), lines)| (kind, id, lines))
        .collect();
    write_json(dir, "push-held.json", &rows)
}

fn load_held(dir: &Path) -> Updates {
    read::<Vec<(String, String, Lines)>>(dir, "push-held.json")
        .unwrap_or_default()
        .into_iter()
        .map(|(k, id, lines)| ((k, id), lines))
        .collect()
}

fn collect_changes(
    dir: &Path,
    now: NaiveDateTime,
    subs: &[Value],
    held: &mut Updates,
    fresh: Updates,
    jobs: &mut Vec<Job>,
) -> io::Result<()> {
    let quiet = !(7..22).contains(&now.hour());
    let had = !held.is_empty();
    if fresh.is_empty() && (!had || quiet) {
        return Ok(());
    }
    for (key, lines) in fresh {
        changes::merge(held.entry(key).or_default(), lines);
    }
    if quiet {
        return save_held(dir, held);
    }
    if had {
        save_held(dir, &Updates::new())?;
    }
    for lines in held.values_mut() {
        lines.retain(|(day, _)| *day >= now.date());
    }
    for sub in subs.iter().filter(|s| enabled(s)) {
        if let Some(lines) = held.get(&subject(sub)).filter(|lines| !lines.is_empty()) {
            jobs.push(messages::changes(sub, lines, now));
        }
    }
    held.clear();
    Ok(())
}

impl Worker {
    fn new(dir: &Path, at: NaiveDateTime) -> Self {
        Self {
            view: None,
            exam_cache: Default::default(),
            exams: None,
            missing: Map::new(),
            held: load_held(dir),
            reminders: Reminders::load(dir, at),
            last: None,
            checked: Instant::now(),
        }
    }

    fn tick(&mut self, config: &Config, at: NaiveDateTime) -> io::Result<Batch> {
        let dir = &config.directory;
        let mut batch = Batch::default();
        // Откат на резерв не означает, что колледж поменял пары.
        let Some(view) = config.schedule.primary(dir) else {
            return Ok(batch);
        };
        let before = self
            .view
            .replace(view.clone())
            .filter(|old| !Arc::ptr_eq(old, &view));
        let exams = self.exam_cache.load(dir, &["exams.json"], |file| {
            serde_json::from_reader(file).ok()
        });
        let changed = exams.as_ref().and_then(|next| {
            self.exams
                .replace(next.clone())
                .filter(|old| !Arc::ptr_eq(old, next))
        });
        let day = at.date();
        let minute = (day, at.hour(), at.minute());
        if self.last == Some(minute) && before.is_none() && changed.is_none() {
            return Ok(batch);
        }
        let subs = config.subscriptions.snapshot(dir)?;
        self.last = Some(minute);
        batch.check = self.checked.elapsed() >= Duration::from_secs(600);
        if batch.check {
            self.checked = Instant::now();
        }
        if subs.is_empty() {
            if !self.held.is_empty() {
                save_held(dir, &Updates::new())?;
                self.held.clear();
            }
            return Ok(batch);
        }
        let wanted: Set<_> = subs.iter().filter(|s| enabled(s)).map(subject).collect();
        let mut fresh = Updates::new();
        if let (Some(old), Some(new)) = (changed, &exams) {
            exam_updates(auxiliary::new_links(&old, new, day), &wanted, &mut fresh);
        }
        let snapshot = &view.context.snapshot;
        let suspects = before
            .as_ref()
            .filter(|_| !wanted.is_empty())
            .map(|old| shift::suspects(snapshot, &old.context.snapshot, day))
            .unwrap_or_default();
        batch.suspects = snapshot
            .groups
            .iter()
            .filter(|g| suspects.contains(&g.id))
            .map(|g| g.name.clone())
            .collect();
        let mut by_subject = Map::<Subject, Vec<&Value>>::new();
        for sub in &subs {
            by_subject.entry(subject(sub)).or_default().push(sub)
        }
        let mut absent = Set::new();
        for (key, records) in by_subject {
            let interested = wanted.contains(&key);
            let remind = records.iter().any(|s| {
                s["gone"].is_null()
                    && (s["remind"].as_u64().unwrap_or_default() > 0
                        || s["digest"].as_u64().unwrap_or_default() > 0)
            });
            if !batch.check && !remind && !(interested && before.is_some()) {
                continue;
            }
            let data = lookup(&view, dir, &key, day);
            if data.is_null() {
                absent.insert(key);
                continue;
            }
            let Ok(payload) = serde_json::from_value::<Payload>(data) else {
                eprintln!("Не удалось разобрать расписание для Web Push");
                continue;
            };
            let old = before
                .as_deref()
                .and_then(|v| serde_json::from_value::<Payload>(lookup(v, dir, &key, day)).ok());
            if remind {
                let active = records.into_iter().filter(|s| s["gone"].is_null());
                self.reminders
                    .collect(active, old.as_ref(), &payload, at, &mut batch.jobs);
            }
            if interested
                && let Some(old) = old
                && !(key.0 == "group" && suspects.contains(&key.1))
            {
                let mut lines = changes::lines(&old, &payload, day);
                lines.retain(|(_, line)| {
                    !batch.suspects.iter().any(|name| {
                        line.contains(&format!("({name}")) || line.contains(&format!(", {name}"))
                    })
                });
                if !lines.is_empty() {
                    fresh.entry(key).or_default().extend(lines)
                }
            }
        }
        self.reminders.save(dir, at);
        collect_changes(dir, at, &subs, &mut self.held, fresh, &mut batch.jobs)?;
        if batch.check
            && read::<Value>(dir, "refresh-status.json").is_some_and(|s| s["status"] == "ok")
        {
            let present = snapshot
                .groups
                .iter()
                .map(|g| g.id.as_str())
                .collect::<Set<_>>();
            for sub in &subs {
                if let Some(extras) = sub["extras"].as_object() {
                    absent.extend(
                        extras
                            .keys()
                            .filter(|g| !present.contains(g.as_str()))
                            .map(|g| ("group".into(), g.clone())),
                    );
                }
            }
            self.missing.retain(|key, _| absent.contains(key));
            for key in absent {
                self.missing.entry(key).or_insert_with(Instant::now);
            }
            config.subscriptions.edit(dir, |records| {
                let mut dirty = false;
                records.retain(|_, sub| {
                    let (keep, changed) = missing_notices(&self.missing, sub, day, &mut batch.jobs);
                    dirty |= changed;
                    keep
                });
                ((), dirty)
            })?;
        }
        Ok(batch)
    }
}

fn missing_notices(
    missing: &Map<Subject, Instant>,
    sub: &mut Value,
    today: Date,
    jobs: &mut Vec<Job>,
) -> (bool, bool) {
    let ready = |stamp: &Instant| stamp.elapsed() >= Duration::from_secs(3600);
    let mut dirty = false;
    let key = subject(sub);
    let mut notify = false;
    if let Some(stamp) = missing.get(&key) {
        if let Some(day) = sub["gone"].as_str().and_then(|s| s.parse::<Date>().ok()) {
            if (today - day).num_days() >= 14 {
                return (false, true);
            }
        } else if ready(stamp) {
            sub["gone"] = json!(today);
            notify = true;
            dirty = true;
        }
    } else if let Some(record) = sub.as_object_mut() {
        dirty = record.shift_remove("gone").is_some();
    }
    if let Some(extras) = sub["extras"].as_object() {
        let told: Set<String> =
            serde_json::from_value(sub["extras_gone"].clone()).unwrap_or_default();
        let mut updated = Set::new();
        let mut names = vec![];
        for (id, name) in extras {
            if let Some(stamp) = missing.get(&("group".to_owned(), id.clone())) {
                if told.contains(id) {
                    updated.insert(id.clone());
                } else if ready(stamp)
                    && let Some(name) = name.as_str()
                {
                    updated.insert(id.clone());
                    names.push(name);
                }
            }
        }
        if !names.is_empty() {
            jobs.push(messages::extras_gone(sub, names))
        }
        if updated != told {
            sub["extras_gone"] = json!(updated);
            dirty = true;
        }
    }
    if notify {
        jobs.push(messages::gone(sub))
    }
    (true, dirty)
}

pub(crate) async fn run(config: Arc<Config>) {
    let mut worker = Worker::new(&config.directory, now());
    let mut timer = tokio::time::interval(Duration::from_secs(10));
    timer.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    loop {
        timer.tick().await;
        let state = config.clone();
        let result = tokio::task::spawn_blocking(move || {
            let batch = worker.tick(&state, now());
            (worker, batch)
        })
        .await;
        let Ok((next, batch)) = result else {
            eprintln!("Не удалось вычислить уведомления сайта");
            return;
        };
        worker = next;
        let Ok(batch) = batch else {
            eprintln!("Не удалось прочитать или сохранить состояние Web Push");
            continue;
        };
        for job in batch.jobs {
            delivery::dispatch(&config, job)
        }
        if !batch.suspects.is_empty() {
            let names = batch
                .suspects
                .into_iter()
                .take(6)
                .collect::<Vec<_>>()
                .join(", ");
            let text = format!(
                "Изменения на сегодня или завтра у групп {names} похожи на сдвиг ячеек. Уведомления сайта им не ушли."
            );
            crate::alerts::notify(&config.directory, "push-shift", &text, false).await;
        }
        if batch.check
            && let Some(sender) = &config.sender
        {
            sender.check(&config).await;
        }
    }
}

#[cfg(test)]
#[path = "tests.rs"]
mod tests;
