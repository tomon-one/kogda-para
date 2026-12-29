mod raster;

use crate::{
    Date,
    api_home::{digest, etag, matches},
    http::error,
};
use axum::{
    body::{Body, Bytes},
    http::{StatusCode, header},
    response::Response,
};
use chrono::Datelike;
use raster::*;
use serde_json::{Value, json};
use std::collections::VecDeque;

const MARGIN: i32 = 64;
const PAD: i32 = 24;
const GAP: i32 = 12;
const INNER: i32 = WIDTH - 2 * (MARGIN + PAD);
const SUBJECT: Face = bold(44);
const ROOM: Face = regular(36);
const TEACHER: Face = regular(34);
const FOOTER: &str = "kogda-para-nsk.ru";
const MAX_CARDS: usize = 7;

fn date_label(day: Date) -> String {
    let weekdays = [
        "Понедельник",
        "Вторник",
        "Среда",
        "Четверг",
        "Пятница",
        "Суббота",
        "Воскресенье",
    ];
    let months = [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ];
    format!(
        "{}, {} {}",
        weekdays[day.weekday().num_days_from_monday() as usize],
        day.day(),
        months[day.month0() as usize]
    )
}

fn capital(text: &str) -> String {
    let mut chars = text.chars();
    chars
        .next()
        .map(|c| format!("{}{}", c.to_uppercase(), chars.as_str()))
        .unwrap_or_default()
}

fn subject(text: &str) -> Vec<String> {
    let mut lines = Vec::new();
    let mut words = text.split_whitespace().peekable();
    while let Some(first) = words.next() {
        let mut line = first.to_owned();
        while let Some(word) = words.peek() {
            let trial = format!("{line} {word}");
            if SUBJECT.width(&trial) > INNER {
                break;
            }
            line = trial;
            words.next();
        }
        let last = lines.len() == 1;
        lines.push(SUBJECT.fit(&line, INNER, last && words.peek().is_some()));
        if last {
            break;
        }
    }
    lines
}

fn initials(name: &str) -> String {
    let mut words = name.split_whitespace();
    let mut out = words.next().unwrap_or_default().to_owned();
    for c in words.filter_map(|word| word.chars().next()) {
        out.push(' ');
        out.push(c);
        out.push('.');
    }
    out
}

fn span<'a>(item: &Value, bells: &'a Value) -> Option<(&'a str, &'a str)> {
    let pair = bells[item["n"].as_u64()?.to_string()].as_array()?;
    let [start, end] = pair.as_slice() else {
        return None;
    };
    Some((
        start.as_str().filter(|s| !s.is_empty())?,
        end.as_str().filter(|s| !s.is_empty())?,
    ))
}

struct Card {
    time: String,
    lines: Vec<String>,
    room: String,
    teacher: String,
    stacked: bool,
    cancelled: bool,
}

impl Card {
    fn new(item: &Value, bells: &Value) -> Self {
        let mut time = format!("{}-я пара", item["n"]);
        if let Some((a, b)) = span(item, bells) {
            time.push_str(&format!(" · {a}–{b}"))
        }
        let name = item["sn"]
            .as_str()
            .or_else(|| item["s"].as_str())
            .unwrap_or_default();
        let lines = subject(&capital(name));
        let teacher = item["t"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(initials)
            .collect::<Vec<_>>()
            .join(", ");
        let room = match (item["o"] == 1, item["r"].as_str()) {
            (true, Some(r)) => format!("Онлайн · {r}"),
            (true, None) => "Онлайн".into(),
            (false, Some(r)) => format!("каб. {r}"),
            _ => String::new(),
        };
        let stacked = !room.is_empty()
            && !teacher.is_empty()
            && ROOM.width(&room) + TEACHER.width(&teacher) + 24 > INNER;
        Self {
            time,
            lines,
            room: ROOM.fit(&room, INNER, false),
            teacher: TEACHER.fit(&teacher, INNER, false),
            stacked,
            cancelled: item["x"] == 1,
        }
    }

    fn height(&self) -> i32 {
        let bottom = if self.stacked {
            GAP + 84
        } else if !self.room.is_empty() || !self.teacher.is_empty() {
            GAP + 42
        } else {
            0
        };
        PAD * 2 + 44 + GAP + self.lines.len() as i32 * 54 + bottom
    }

    fn draw(&self, canvas: &mut Canvas, top: i32) {
        let left = MARGIN + PAD;
        let right = left + INNER;
        canvas.card(MARGIN, top, self.height());
        canvas.text(left, top + PAD, ROOM, QUIET, &self.time);
        if self.cancelled {
            let word = "отменена";
            canvas.text(right - ROOM.width(word), top + PAD, ROOM, ACCENT, word);
        }
        let mut y = top + PAD + 44 + GAP;
        for line in &self.lines {
            canvas.text(left, y, SUBJECT, MAIN, line);
            if self.cancelled {
                for j in 30..33 {
                    canvas.line(left, y + j, SUBJECT.width(line), MAIN)
                }
            }
            y += 54;
        }
        y += GAP;
        canvas.text(left, y, ROOM, ACCENT, &self.room);
        let (x, y) = if self.stacked {
            (left, y + 42)
        } else {
            (right - TEACHER.width(&self.teacher), y + 2)
        };
        canvas.text(x, y, TEACHER, QUIET, &self.teacher);
    }
}

fn day_span<'a>(lessons: &[Value], bells: &'a Value) -> Option<(&'a str, &'a str)> {
    let mut active = lessons.iter().filter(|l| l["x"] != 1);
    let (mut start, mut end) = span(active.next()?, bells)?;
    for item in active {
        let (a, b) = span(item, bells)?;
        start = start.min(a);
        end = end.max(b);
    }
    Some((start, end))
}

fn render(payload: &Value, day: Date) -> Result<Vec<u8>, png::EncodingError> {
    let body = &payload["days"][0];
    let lessons = body["l"].as_array().unwrap();
    let bells = body.get("bl").unwrap_or(&payload["bells"]);
    let state = match body["st"].as_str() {
        Some("session") => Some("по графику сессия"),
        Some("holidays") => Some("каникулы"),
        Some("practice") => Some("практика"),
        _ => None,
    };
    let mut notes = Vec::new();
    if lessons.len() > 1
        && let Some((a, b)) = day_span(lessons, bells)
    {
        notes.push(format!("Пары с {a} до {b}"));
    }
    if !body["un"].is_null() {
        notes.push("День не прочитан".into())
    }
    if let Some(state) = state.filter(|_| !lessons.is_empty()) {
        notes.push(state.into())
    }
    let cards: Vec<_> = lessons
        .iter()
        .take(MAX_CARDS)
        .map(|l| Card::new(l, bells))
        .collect();
    let extra = lessons.len() - cards.len();
    let top = 204 + 46 * notes.len() as i32;
    let height = if cards.is_empty() {
        80
    } else {
        cards.iter().map(|c| c.height() + GAP).sum::<i32>() - GAP
    };
    let footer = top + height + if extra > 0 { 54 } else { 0 } + 32;
    let mut canvas = Canvas::new(footer + 66);
    let name = bold(56).fit(
        payload["gn"].as_str().unwrap_or_default(),
        WIDTH - 2 * MARGIN,
        false,
    );
    canvas.text(MARGIN, 48, bold(56), MAIN, &name);
    canvas.text(MARGIN, 122, ROOM, QUIET, &date_label(day));
    for (i, note) in notes.iter().enumerate() {
        canvas.text(MARGIN, 168 + i as i32 * 46, regular(32), QUIET, note)
    }
    if cards.is_empty() {
        canvas.card(MARGIN, top, 80);
        canvas.text(
            MARGIN + PAD,
            top + 16,
            bold(36),
            MAIN,
            &capital(state.unwrap_or("Пар нет")),
        );
    }
    let mut y = top;
    for card in &cards {
        card.draw(&mut canvas, y);
        y += card.height() + GAP
    }
    if extra > 0 {
        canvas.text(MARGIN, y, ROOM, QUIET, &format!("и ещё {extra}"))
    }
    canvas.text(
        (WIDTH - regular(28).width(FOOTER)) / 2,
        footer,
        regular(28),
        QUIET,
        FOOTER,
    );
    canvas.encode()
}

// Служба читает каталог состояния без права записи. Не держим распакованные картинки.
#[derive(Default)]
pub(crate) struct Cache(VecDeque<(String, Bytes)>);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn span_never_hides_a_late_lesson() {
        let lessons = [json!({"n":1}), json!({"n":3,"x":1}), json!({"n":7})];
        let mut bells = json!({"1":["08:20","09:50"]});
        assert_eq!(day_span(&lessons, &bells), None);
        bells["7"] = json!(["18:40", "20:10"]);
        assert_eq!(day_span(&lessons, &bells), Some(("08:20", "20:10")));
    }

    #[test]
    fn long_subjects_fit_two_lines_and_room_has_space() {
        let item = json!({"n":7,"s":"Отработка материала ".repeat(20),"r":"аудитория ".repeat(10),
            "t":["Вектор А. Б."],"o":1});
        let card = Card::new(&item, &json!({"7":["18:40","20:10"]}));
        assert_eq!(card.time, "7-я пара · 18:40–20:10");
        assert!(card.stacked && card.room.starts_with("Онлайн"));
        assert_eq!(card.lines.len(), 2);
        assert!(card.lines[1].ends_with('…'));
        assert!(card.lines.iter().all(|l| SUBJECT.width(l) <= INNER));
        assert!(ROOM.width(&card.room) <= INNER);
    }
}

impl Cache {
    pub fn response(&mut self, payload: &Value, day: Date, conditional: Option<&str>) -> Response {
        let key = digest(
            &serde_json::to_vec(&json!([
                day,
                payload["gn"],
                payload["days"][0],
                payload["bells"]
            ]))
            .unwrap(),
        );
        let png = if let Some((_, data)) = self.0.iter().find(|(k, _)| *k == key) {
            data.clone()
        } else {
            let Ok(bytes) = render(payload, day) else {
                return error(StatusCode::SERVICE_UNAVAILABLE, "картинка дня недоступна");
            };
            let bytes = Bytes::from(bytes);
            self.0.push_back((key, bytes.clone()));
            while self.0.iter().map(|(_, data)| data.len()).sum::<usize>() > 4 * 1024 * 1024 {
                self.0.pop_front();
            }
            bytes
        };
        let tag = etag(&png);
        let headers = Response::builder()
            .header(header::CACHE_CONTROL, "public, no-cache")
            .header(header::ETAG, &tag);
        if matches(conditional, &tag) {
            headers.status(304).body(Body::empty()).unwrap()
        } else {
            headers
                .header(header::CONTENT_TYPE, "image/png")
                .body(Body::from(png))
                .unwrap()
        }
    }
}
