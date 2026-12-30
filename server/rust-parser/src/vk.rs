mod render;
mod sections;
#[cfg(test)]
mod tests;
mod transport;

pub(crate) use transport::run;

use crate::{
    Set,
    api_schedule::{Query, teachers::Index},
    http::FileCache,
    http_schedule::{Schedule, notice},
};
use chrono::{DateTime, Duration, Utc};
use indexmap::{IndexMap, IndexSet};
use ring::hmac;
use serde_json::{Value, json};
use std::{io::BufReader, path::PathBuf, time::Instant};

const HELP: &str = "Напишите группу, например «ИСП-924/2», чтобы увидеть пары на сегодня и завтра.\nДля расписания преподавателя напишите фамилию или часть имени.\nДля поиска напишите «аудитория 305» или «пересдачи Фамилия».";
const TEACHER_HELP: &str = "Напишите фамилию или часть имени преподавателя.";

struct Reply {
    text: String,
    keyboard: Option<Value>,
}

impl Reply {
    fn plain(text: impl Into<String>) -> Self {
        Self {
            text: text.into(),
            keyboard: None,
        }
    }

    fn buttons(text: String, kind: &str, subject: &str) -> Self {
        let mut rows = vec![day_buttons(kind, subject)];
        if kind != "room" {
            rows.push(vec![
                button("retakes", "Пересдачи", kind, subject),
                button("exams", "Экзамены", kind, subject),
            ]);
            rows.push(vec![button("rooms", "Аудитории", kind, subject)]);
        }
        Self::with_rows(text, rows)
    }

    fn with_rows(text: String, rows: Vec<Vec<Value>>) -> Self {
        Self {
            text,
            keyboard: Some(json!({"inline":true,"buttons":rows})),
        }
    }
}

fn button(view: &str, label: &str, kind: &str, subject: &str) -> Value {
    let payload = json!({"view":view,(kind):subject}).to_string();
    json!({"action":{"type":"text","label":label,"payload":payload},"color":"secondary"})
}

fn day_buttons(kind: &str, subject: &str) -> Vec<Value> {
    vec![
        button("today", "Сегодня", kind, subject),
        button("tomorrow", "Завтра", kind, subject),
    ]
}

fn action(payload: &Value) -> Option<(&'static str, &str, &str)> {
    let view = match payload["view"].as_str()? {
        // В сообщениях до появления раздела пересдач осталась кнопка next.
        "next" => "retakes",
        v @ ("today" | "tomorrow" | "both" | "exams" | "retakes" | "rooms" | "teachers") => v,
        _ => return None,
    };
    for kind in ["group", "teacher", "room", "rooms"] {
        if let Some(subject) = payload[kind].as_str().filter(|s| !s.is_empty())
            && (kind != "room" || matches!(view, "today" | "tomorrow"))
        {
            return Some((kind, view, subject));
        }
    }
    None
}

fn command(text: &str) -> (&'static str, &str) {
    let (word, rest) = text.split_once(char::is_whitespace).unwrap_or((text, ""));
    let kind = match word.to_lowercase().as_str() {
        "преподаватель" | "преподаватели" => "teacher",
        "аудитория" | "аудитории" | "кабинет" => "room",
        "пересдачи" | "пересдача" => "retakes",
        _ => return ("group", text),
    };
    (kind, rest.trim())
}

fn normalize(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars().flat_map(char::to_lowercase) {
        if c.is_alphanumeric() {
            out.push(if c == 'ё' { 'е' } else { c });
        } else if !out.is_empty() && !out.ends_with('-') {
            out.push('-');
        }
    }
    if out.ends_with('-') {
        out.pop();
    }
    out
}

struct Offer {
    created: Instant,
    kind: &'static str,
    ids: Set<String>,
}

type Matches<'a> = Vec<(&'a str, &'a str)>;

fn groups<'a>(list: &'a [crate::Group], text: &str, offer: Option<&Offer>) -> Matches<'a> {
    let key = normalize(text);
    if key.is_empty() {
        return vec![];
    }
    let mut choices = vec![];
    let suffix = format!("/{key}");
    let subgroup = offer.is_some() && is_subgroup(text);
    for group in list
        .iter()
        .filter(|g| offer.is_none_or(|o| o.ids.contains(&g.id)))
    {
        let item = (group.name.as_str(), group.id.as_str());
        let name = normalize(&group.name);
        if key == group.id || key == name {
            return vec![item];
        }
        let matches = if subgroup {
            group.name.ends_with(&suffix)
        } else {
            name.contains(&key) || group.id.contains(&key)
        };
        if matches {
            choices.push(item);
        }
    }
    if matches!(key.as_str(), "начать" | "start" | "расписание" | "пары") {
        choices.clear();
    }
    choices
}

fn is_subgroup(text: &str) -> bool {
    text.strip_prefix('/')
        .is_some_and(|s| !s.is_empty() && s.chars().all(|c| c.is_ascii_digit()))
}

fn teachers<'a>(index: &'a Index, text: &str, offer: Option<&Offer>) -> Matches<'a> {
    let key = normalize(text);
    let exact = index.resolve(text);
    let mut found = vec![];
    for (id, name) in index
        .names()
        .filter(|(id, _)| offer.is_none_or(|o| o.ids.contains(*id)))
    {
        if exact == Some(id) {
            return vec![(name, id)];
        }
        if !key.is_empty() && normalize(name).contains(&key) {
            found.push((name, id));
        }
    }
    found.sort_unstable();
    found
}

struct Bot {
    dir: PathBuf,
    schedule: Schedule,
    retakes: FileCache<Value>,
    secret: hmac::Key,
    offers: IndexMap<[u8; 32], Offer>,
    recent_events: IndexSet<String>,
}

impl Bot {
    fn new(dir: PathBuf) -> std::io::Result<Self> {
        let mut bytes = [0u8; 32];
        getrandom::fill(&mut bytes)
            .map_err(|_| std::io::Error::other("не удалось создать ключ уточнений"))?;
        Ok(Self {
            dir,
            schedule: Schedule::default(),
            retakes: FileCache::default(),
            secret: hmac::Key::new(hmac::HMAC_SHA256, &bytes),
            offers: IndexMap::new(),
            recent_events: IndexSet::new(),
        })
    }

    fn offer(&mut self, key: [u8; 32], kind: &'static str, choices: Matches<'_>) -> Reply {
        let title = if kind == "group" {
            "Найдено несколько групп — уточните:"
        } else {
            "Уточните имя преподавателя:"
        };
        let mut text = title.to_owned();
        let mut ids = Set::new();
        let mut buttons = vec![];
        for (name, id) in choices {
            text.push_str("\n· ");
            text.push_str(name);
            ids.insert(id.to_owned());
            let label = render::truncate(name, 40);
            buttons.push(button("both", &label, kind, id));
        }
        self.offers.shift_remove(&key);
        if self.offers.len() >= 256 {
            self.offers.shift_remove_index(0);
        }
        self.offers.insert(
            key,
            Offer {
                created: Instant::now(),
                kind,
                ids,
            },
        );
        Reply::with_rows(text, buttons.chunks(2).map(<[_]>::to_vec).collect())
    }

    fn retakes(
        &self,
        today: crate::Date,
        notice: Option<&str>,
        query: &str,
        teacher: Option<&Value>,
    ) -> String {
        let data = self
            .retakes
            .load(&self.dir, &["retakes.json"], |file| {
                let data: Value = serde_json::from_reader(BufReader::new(file)).ok()?;
                data["rows"].is_array().then_some(data)
            })
            .or_else(|| self.retakes.last());
        sections::retakes(data.as_deref(), today, notice, query, teacher)
    }

    fn expire(&mut self) {
        while self
            .offers
            .first()
            .is_some_and(|(_, o)| o.created.elapsed().as_secs() >= 120)
        {
            self.offers.shift_remove_index(0);
        }
    }

    fn handle(&mut self, update: &Value, utc: DateTime<Utc>) -> Option<(i64, Reply)> {
        if update["type"] != "message_new" {
            return None;
        }
        let m = &update["object"]["message"];
        let peer = m["from_id"].as_i64().filter(|id| *id > 0)?;
        let payload = m["payload"]
            .as_str()
            .and_then(|s| serde_json::from_str::<Value>(s).ok())
            .unwrap_or_default();
        let click = action(&payload);
        let (kind, view, subject) = if let Some(action) = click {
            action
        } else {
            let (kind, query) = command(
                m["text"]
                    .as_str()
                    .map(str::trim)
                    .filter(|s| !s.is_empty())?,
            );
            (kind, "both", query)
        };
        // Повторная доставка старого запроса не должна менять текущее уточнение.
        if let Some(id) = update["event_id"].as_str().filter(|s| !s.is_empty()) {
            if !self.recent_events.insert(id.to_owned()) {
                return None;
            }
            if self.recent_events.len() > 1024 {
                self.recent_events.shift_remove_index(0);
            }
        }
        self.expire();
        let key = hmac::sign(&self.secret, &peer.to_be_bytes())
            .as_ref()
            .try_into()
            .unwrap();
        if click.is_some()
            || self
                .offers
                .get(&key)
                .is_some_and(|o| kind != "group" && kind != o.kind)
        {
            self.offers.shift_remove(&key);
        }
        let mut reply = self.reply(key, kind, view, subject, click.is_some(), utc);
        if reply.text.len() > 4096 {
            reply.text = render::truncate(&reply.text, 4096);
        }
        Some((peer, reply))
    }

    fn reply(
        &mut self,
        key: [u8; 32],
        mut kind: &'static str,
        view: &str,
        subject: &str,
        clicked: bool,
        utc: DateTime<Utc>,
    ) -> Reply {
        let now = utc.naive_utc() + Duration::hours(7);
        let today = now.date();
        let note = notice(&self.dir, utc);
        let note = note.as_ref().and_then(|v| v["text"].as_str());
        if kind == "retakes" {
            return Reply::plain(self.retakes(today, note, subject, None));
        }
        if view == "teachers" {
            return Reply::buttons(TEACHER_HELP.into(), kind, subject);
        }
        let (Some(data), backup) = self.schedule.with_source(&self.dir) else {
            return Reply::plain("Расписание ещё не загружено.");
        };
        let warn = |mut reply: Reply| {
            if backup {
                reply.text.insert_str(
                    0,
                    "Показана сохранённая копия. Расписание могло измениться.\n\n",
                );
            }
            reply
        };
        if kind == "room" || kind == "rooms" || view == "rooms" {
            return warn(sections::rooms(&data, now, kind, view, subject, note));
        }
        let list = &data.context.snapshot.groups;
        let mut id = subject;
        if !clicked {
            if is_subgroup(subject) && self.offers.get(&key).is_none_or(|o| o.kind != "group") {
                return Reply::plain("Напишите группу целиком, например «ИСП-924/2».");
            }
            let mut found = vec![];
            if let Some(offer) = self.offers.get(&key) {
                if offer.kind == "group" {
                    found = groups(list, subject, Some(offer));
                    if found.is_empty() && is_subgroup(subject) {
                        return Reply::plain(
                            "Такой подгруппы среди предложенных нет. Уточните номер.",
                        );
                    }
                } else {
                    found = teachers(&data.teachers, subject, Some(offer));
                    if !found.is_empty() {
                        kind = "teacher";
                    }
                }
            }
            if found.is_empty() && kind == "group" {
                found = groups(list, subject, None);
            }
            if found.is_empty() {
                if subject.is_empty() {
                    return Reply::plain(TEACHER_HELP);
                }
                found = teachers(&data.teachers, subject, None);
                if found.is_empty() {
                    return Reply::plain(if kind == "teacher" {
                        "Преподаватель не найден. Проверьте фамилию."
                    } else {
                        HELP
                    });
                }
                kind = "teacher";
            }
            match found.len() {
                1 => id = found[0].1,
                2..=10 => return self.offer(key, kind, found),
                _ if kind == "teacher" => {
                    return Reply::plain("Найдено слишком много преподавателей — напишите точнее.");
                }
                _ => {
                    self.offers.shift_remove(&key);
                    return Reply::plain("Найдено слишком много групп — напишите точнее.");
                }
            }
        }
        let teacher = kind == "teacher";
        let calendar = if teacher {
            Default::default()
        } else {
            self.schedule.group_states(&self.dir, id)
        };
        let query = Query {
            group: id.to_owned(),
            today,
            start: today,
            days: if view == "exams" { 14 } else { 2 },
            calendar,
            marks: true,
            wire: None,
            home: None,
        };
        let mut body = data.answer(&self.dir, &query, kind);
        if body.is_null() {
            return Reply::plain(if teacher {
                "Преподаватель не найден. Напишите фамилию заново."
            } else {
                "Этой группы больше нет в расписании. Напишите название группы."
            });
        }
        self.offers.shift_remove(&key);
        let text = if view == "retakes" {
            self.retakes(today, note, "", teacher.then_some(&body))
        } else {
            if !teacher
                && let Some(unread) = data.context.snapshot.unread.get(id)
                && let Some(days) = body["days"].as_array_mut()
            {
                // У колонки может быть пометка за краем опубликованного расписания.
                for (day, _) in unread.range(today..today + Duration::days(query.days.into())) {
                    let date = day.to_string();
                    let i = days.partition_point(|entry| render::field(entry, "d") < date.as_str());
                    if days.get(i).is_none_or(|d| d["d"] != date) {
                        days.insert(i, json!({"d":date,"l":[],"un":"missing"}));
                    }
                }
            }
            render::schedule(&body, now, view, note)
        };
        warn(Reply::buttons(text, kind, body["g"].as_str().unwrap_or(id)))
    }
}
