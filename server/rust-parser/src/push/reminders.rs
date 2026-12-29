use super::{
    Day, Lesson, Payload,
    messages::{Job, message},
};
use crate::{
    Date, Map, Set,
    api_schedule::TIMETABLE,
    service::{read, write_json},
};
use chrono::{Datelike, Duration, NaiveDateTime, NaiveTime, Weekday};
use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::path::Path;

fn kind(text: &str) -> String {
    let key = text.trim().to_lowercase();
    match key.as_str() {
        "лек" => "лекция",
        "пр" => "практика",
        "лаб" => "лабораторная",
        "сем" => "семинар",
        "конс" => "консультация",
        "экз" => "экзамен",
        "зач" => "зачёт",
        "диф.зач" => "диф. зачёт",
        "курс.р." => "курсовая",
        _ => &key,
    }
    .to_owned()
}

fn sentences(parts: &[&str]) -> String {
    let mut line = String::new();
    for s in parts.iter().filter(|s| !s.is_empty()) {
        if !line.is_empty() {
            line.push_str(if line.ends_with('.') { " " } else { ". " })
        }
        line.push_str(s);
    }
    line
}

fn subjects(lessons: &[&Lesson]) -> Vec<String> {
    let mut seen = IndexMap::new();
    for l in lessons {
        let text = l.s.trim_matches([' ', '.']);
        seen.entry(text.to_lowercase())
            .or_insert_with(|| text.to_owned());
    }
    seen.into_values().collect()
}

fn join(names: &[String]) -> String {
    if names.len() > 1
        && let Some((head, _)) = names[0].split_once(", ")
        && !head.is_empty()
    {
        let prefix = format!("{head}, ");
        if names.iter().all(|n| n.starts_with(&prefix)) {
            let tail = names
                .iter()
                .map(|n| &n[prefix.len()..])
                .collect::<Vec<_>>()
                .join(" / ");
            return format!("{head}: {tail}");
        }
    }
    names.join(" / ")
}

fn place(l: &Lesson) -> String {
    if l.online() {
        if l.r.trim().is_empty() {
            return "Онлайн".into();
        }
        return format!("Онлайн, комната {}", l.r.trim());
    }
    let room = l.room();
    let mut chars = room.chars();
    chars
        .next()
        .map(|c| format!("{}{}", c.to_uppercase(), chars.as_str()))
        .unwrap_or_default()
}

fn body(own: &str, on: &[&Lesson], off: &[&Lesson]) -> String {
    let mut number = format!("{} пара", on[0].n);
    let common = kind(&on[0].k);
    if !common.is_empty() && on.iter().all(|l| kind(&l.k) == common) {
        number.push_str(&format!(", {common}"))
    }
    let single = on.len() == 1 && off.is_empty();
    let differ = subjects(&[on, off].concat()).len() > 1;
    let mut lines = if single { vec![] } else { vec![number.clone()] };
    for l in on.iter().chain(off) {
        let gr = if l.gr == own { "" } else { l.gr.trim() };
        let teacher = l.t.first().map_or("", String::as_str);
        let mut head = if l.x == 0 {
            place(l)
        } else {
            "Отменена".into()
        };
        if single {
            return sentences(&[&head, &number, teacher, gr]);
        }
        if differ {
            if !head.is_empty() {
                head.push_str(" — ")
            }
            head.push_str(&l.s)
        }
        lines.push(sentences(&[&head, teacher, gr]));
    }
    lines.join("\n")
}

struct Alarm {
    n: u8,
    start: NaiveDateTime,
    end: NaiveDateTime,
    title: String,
    subject: String,
    body: String,
    join: Option<String>,
}

fn active(day: &Day) -> impl Iterator<Item = &Lesson> {
    day.l.iter().filter(|l| l.x == 0)
}

fn plan(payload: &Payload, day: Date, minutes: i64) -> Map<u8, Alarm> {
    let mut out = Map::new();
    let Some(today) = payload.days.iter().find(|d| d.d == day) else {
        return out;
    };
    let own = if payload.kind == "teacher" {
        ""
    } else {
        &payload.gn
    };
    let mut busy = None;
    let bells = if !today.bl.is_empty() {
        &today.bl
    } else if !payload.bells.is_empty() {
        &payload.bells
    } else {
        TIMETABLE.bells_on(day)
    };
    for n in active(today).map(|l| l.n).collect::<Set<_>>() {
        let Some(range) = bells.get(&n) else { continue };
        let [Some(start), Some(end)] = range.each_ref().map(|s| {
            NaiveTime::parse_from_str(s, "%H:%M")
                .ok()
                .map(|time| day.and_time(time))
        }) else {
            continue;
        };
        let during = busy.is_some_and(|last| start - Duration::minutes(minutes) <= last);
        busy = Some(end);
        if during {
            continue;
        }
        let (on, off): (Vec<_>, Vec<_>) =
            today.l.iter().filter(|l| l.n == n).partition(|l| l.x == 0);
        let subject = join(&subjects(&on));
        let title = format!("{} — {subject}", range[0]);
        let join = on
            .iter()
            .find(|l| l.webinar())
            .map(|l| l.u.trim().to_owned());
        out.insert(
            n,
            Alarm {
                n,
                start,
                end,
                title,
                subject,
                join,
                body: body(own, &on, &off),
            },
        );
    }
    out
}

fn millis(time: NaiveDateTime) -> i64 {
    (time - Duration::hours(7)).and_utc().timestamp_millis()
}
fn cut(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

fn reminder(sub: &Value, alarm: &Alarm, deadline: NaiveDateTime, now: NaiveDateTime) -> Job {
    for (limit, link) in [(300, true), (300, false), (100, false), (40, false)] {
        let mut data = json!({"subject":cut(&alarm.subject,limit),"start":millis(alarm.start),"end":millis(alarm.end),"n":alarm.n});
        if link && let Some(url) = &alarm.join {
            data["join"] = json!(url);
        }
        let mut job = message(
            sub,
            "lesson",
            &cut(&alarm.title, limit),
            &cut(&alarm.body, limit),
            data,
            "",
            (deadline - now).num_seconds().max(60),
        );
        job.deadline = Some(deadline);
        if limit == 40 || job.payload.to_string().len() <= 3000 {
            return job;
        }
    }
    unreachable!()
}

fn rewrite(
    sub: &Value,
    old: &Alarm,
    new: Option<&Alarm>,
    standing: bool,
    now: NaiveDateTime,
) -> Option<Job> {
    let n = old.n;
    let changes = sub["changes"] == true;
    let (title, body, end) = if let Some(new) = new {
        let same = old.title == new.title && old.body == new.body && old.join == new.join;
        if same && old.end == new.end || !same && changes {
            return None;
        }
        if new.end > now {
            return Some(reminder(sub, new, new.end, now));
        }
        (
            format!("Пара закончилась — {}", new.subject),
            format!("До {}, {n} пара", new.end.format("%H:%M")),
            new.end,
        )
    } else {
        if changes || standing {
            return None;
        }
        (
            format!("Пару отменили — {}", old.subject),
            format!("{}, {n} пара", old.start.format("%H:%M")),
            old.end,
        )
    };
    if old.end <= now {
        return None;
    }
    let mut job = message(
        sub,
        "lesson",
        &cut(&title, 300),
        &body,
        json!({"end":millis(end),"n":n}),
        "",
        (old.end - now).num_seconds().max(60),
    );
    job.deadline = Some(old.end);
    Some(job)
}

fn digest(sub: &Value, payload: &Payload, day: Date, today: Date) -> Option<Job> {
    let d = payload
        .days
        .iter()
        .find(|d| d.d == day && d.un.is_empty())?;
    let bells = if d.bl.is_empty() {
        &payload.bells
    } else {
        &d.bl
    };
    let start = |l: &Lesson| bells.get(&l.n).map(|range| range[0].as_str());
    let first = active(d).min_by_key(|l| (start(l).unwrap_or("99:99"), l.n))?;
    let when = if day == today {
        "Сегодня"
    } else {
        "Завтра"
    };
    let title = format!("{when} к {}-й паре", first.n);
    let subject = if first.sn.is_empty() {
        &first.s
    } else {
        &first.sn
    };
    let place = match (first.online(), first.r.trim()) {
        (true, "") => "онлайн".to_string(),
        (true, r) => format!("онлайн · {r}"),
        (false, "" | "0" | "1") => String::new(),
        (false, r) => format!("ауд. {r}"),
    };
    let body = [subject.trim(), start(first).unwrap_or(""), &place]
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join(", ");
    Some(message(
        sub,
        "digest",
        &title,
        &body,
        json!({"day":day}),
        "",
        12 * 3600,
    ))
}

#[derive(Default, Serialize, Deserialize)]
struct Reminded {
    day: Option<Date>,
    marks: Set<(String, u8)>,
}

#[derive(Default, Serialize, Deserialize)]
struct Digests {
    marks: Set<String>,
}

pub(super) struct Reminders {
    reminded: Reminded,
    digests: Digests,
    since: NaiveDateTime,
    dirty: bool,
    dirty_digest: bool,
}

impl Reminders {
    pub fn load(dir: &Path, now: NaiveDateTime) -> Self {
        Self {
            reminded: read(dir, "push-reminded.json").unwrap_or_default(),
            digests: read(dir, "push-digest.json").unwrap_or_default(),
            since: now - Duration::minutes(10),
            dirty: false,
            dirty_digest: false,
        }
    }

    pub fn collect<'a>(
        &mut self,
        subs: impl IntoIterator<Item = &'a Value>,
        old: Option<&Payload>,
        payload: &Payload,
        now: NaiveDateTime,
        jobs: &mut Vec<Job>,
    ) {
        let today = now.date();
        if self.reminded.day != Some(today) {
            self.reminded = Reminded {
                day: Some(today),
                marks: Set::new(),
            };
        }
        let since = if self.since.date() != today || self.since > now {
            now - Duration::minutes(10)
        } else {
            self.since
        };
        let mut current = Map::new();
        let mut previous = Map::new();
        for sub in subs {
            let minutes = sub["remind"].as_i64().unwrap_or_default();
            let evening = sub["digest"].as_i64().unwrap_or_default();
            if minutes == 0 && evening == 0 {
                continue;
            }
            let Some(endpoint) = sub["endpoint"].as_str() else {
                continue;
            };
            let mark = format!("{:x}", Sha256::digest(endpoint))[..16].to_owned();
            if (10..=240).contains(&minutes) {
                let alarms = current
                    .entry(minutes)
                    .or_insert_with(|| plan(payload, today, minutes));
                if let Some(old) = old
                    && self
                        .reminded
                        .marks
                        .range((mark.clone(), 0)..=(mark.clone(), u8::MAX))
                        .next()
                        .is_some()
                {
                    for (&n, previous) in previous
                        .entry(minutes)
                        .or_insert_with(|| plan(old, today, minutes))
                        .iter()
                    {
                        if !self.reminded.marks.contains(&(mark.clone(), n)) {
                            continue;
                        }
                        let standing = payload
                            .days
                            .iter()
                            .any(|d| d.d == today && active(d).any(|l| l.n == n));
                        if let Some(job) = rewrite(sub, previous, alarms.get(&n), standing, now) {
                            jobs.push(job)
                        }
                    }
                }
                for (&n, alarm) in alarms.iter() {
                    let fire = alarm.start - Duration::minutes(minutes);
                    if since < fire
                        && fire <= now
                        && now < alarm.start
                        && self.reminded.marks.insert((mark.clone(), n))
                    {
                        jobs.push(reminder(sub, alarm, alarm.start, now));
                        self.dirty = true;
                    }
                }
            }
            if (960..1440).contains(&evening) {
                let mut at = today.and_hms_opt(0, 0, 0).unwrap() + Duration::minutes(evening);
                if at > now {
                    at -= Duration::days(1)
                }
                let day = at.date() + Duration::days(1);
                let key = format!("{day}|{mark}");
                if since < at
                    && at <= now
                    && day.weekday() != Weekday::Sun
                    && !self.digests.marks.contains(&key)
                    && let Some(job) = digest(sub, payload, day, today)
                {
                    jobs.push(job);
                    self.digests.marks.insert(key);
                    self.dirty_digest = true;
                }
            }
        }
    }
    pub fn save(&mut self, dir: &Path, now: NaiveDateTime) {
        if self.dirty {
            self.dirty = write_json(dir, "push-reminded.json", &self.reminded).is_err();
            if self.dirty {
                eprintln!("Не удалось сохранить отметки напоминаний Web Push")
            }
        }
        if self.dirty_digest {
            let bound = format!("{}|", now.date());
            self.digests.marks.retain(|key| key >= &bound);
            self.dirty_digest = write_json(dir, "push-digest.json", &self.digests).is_err();
            if self.dirty_digest {
                eprintln!("Не удалось сохранить отметки сводок Web Push")
            }
        }
        self.since = now;
    }
}
