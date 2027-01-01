mod alerts;
mod api_home;
mod api_schedule;
mod attestation;
mod auxiliary;
mod calendar;
mod cells;
mod day_image;
mod draft;
mod exams;
mod fetch;
mod groups;
mod http;
mod http_catalogs;
mod http_schedule;
mod input;
mod push;
mod push_store;
mod retakes;
mod rows;
mod schedule;
mod sections;
mod service;
mod sheets;
mod storage;
mod subjects;
mod teacher_sheet;
#[cfg(test)]
mod tests;
mod timer;
mod vk;
mod window;

use chrono::NaiveDate as Date;
use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap as Map, BTreeSet as Set};
use std::io::{self, Read, Write};

macro_rules! re {
    ($pattern:literal) => {{
        static RE: std::sync::LazyLock<regex::Regex> =
            std::sync::LazyLock::new(|| regex::Regex::new($pattern).unwrap());
        &*RE
    }};
}
pub(crate) use re;

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write as _;
    let mut text = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        write!(text, "{byte:02x}").unwrap();
    }
    text
}

type Row = Vec<String>;
type Days<T> = Map<Date, T>;
type ByGroup<T> = IndexMap<String, T>;

#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
struct Lesson {
    number: u8,
    subject: String,
    kind: Option<String>,
    teachers: Vec<String>,
    room: Option<String>,
    url: Option<String>,
    online: bool,
    cancelled: bool,
    note: Option<String>,
}

#[derive(Clone, Deserialize, Serialize)]
struct Group {
    name: String,
    id: String,
    column: usize,
}

#[derive(Clone, Deserialize, Serialize)]
struct Place {
    gid: Option<String>,
    row: usize,
}

#[derive(Clone, Default, Deserialize, Serialize)]
struct Snapshot {
    #[serde(default)]
    sheet_title: String,
    groups: Vec<Group>,
    schedule: ByGroup<Days<Vec<Lesson>>>,
    dates: Vec<Date>,
    #[serde(default)]
    places: Days<Place>,
    #[serde(default)]
    sheet_columns: Map<String, Map<String, usize>>,
    #[serde(default)]
    day_columns: ByGroup<Days<usize>>,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    unnamed: Map<usize, usize>,
    #[serde(default, skip_serializing_if = "Days::is_empty")]
    day_rows: Days<usize>,
    #[serde(skip)]
    first_rows: Days<usize>,
    #[serde(default)]
    unread: ByGroup<Days<bool>>,
    #[serde(default)]
    unread_why: Vec<String>,
    #[serde(default)]
    unread_since: Option<String>,
    #[serde(default)]
    bells: Days<Map<u8, [String; 2]>>,
}

impl Snapshot {
    fn filling(&self) -> (Days<usize>, usize) {
        let mut busy = Days::<usize>::new();
        for lessons in self.schedule.values() {
            for (&day, items) in lessons {
                if !items.is_empty() {
                    *busy.entry(day).or_default() += 1;
                }
            }
        }
        let fullest = self
            .dates
            .iter()
            .map(|d| busy.get(d).copied().unwrap_or(0))
            .max()
            .unwrap_or(0);
        (busy, fullest)
    }

    // API показывает прошедшие дни и сегодня даже при неполных данных.
    // При поиске следующего листа границу определяет только заполненность дней.
    fn published(&self, today: Option<Date>, busy: &Days<usize>, fullest: usize) -> &[Date] {
        let end = self
            .dates
            .iter()
            .rposition(|day| {
                today.is_some_and(|t| *day <= t)
                    || busy.get(day).copied().unwrap_or(0) * 2 >= fullest
            })
            .map_or(0, |i| i + 1);
        &self.dates[..end]
    }

    fn probe(&self, day: Date) -> Option<(Date, Date, usize)> {
        let first = *self.dates.first()?;
        let end = *self.dates.last()?;
        let (busy, fullest) = self.filling();
        let last = self
            .published(None, &busy, fullest)
            .last()
            .copied()
            .unwrap_or(end);
        let partial = if last < day && day <= end {
            busy.get(&day).copied().unwrap_or(0)
        } else {
            0
        };
        Some((first, last, partial))
    }
}

#[derive(Clone, Deserialize)]
struct TeacherPair {
    number: u64,
    subject: String,
    group: String,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(default)]
struct Limits {
    min_groups: usize,
    min_lessons: usize,
    min_dates: usize,
    max_gap_days: i64,
    max_days_ahead: i64,
    settle_min_lessons: usize,
}
impl Default for Limits {
    fn default() -> Self {
        Self {
            min_groups: 100,
            min_lessons: 500,
            min_dates: 5,
            max_gap_days: 25,
            max_days_ahead: 120,
            settle_min_lessons: 40,
        }
    }
}

#[derive(Deserialize)]
struct Request {
    text: String,
    sheet_title: String,
    gid: Option<String>,
    around: Option<Date>,
    #[serde(default)]
    limits: Limits,
    previous: Option<Snapshot>,
    #[serde(default)]
    teacher_pairs: Days<Vec<TeacherPair>>,
    #[serde(default)]
    request_teacher_pairs: bool,
}

#[derive(Debug, Serialize)]
struct Failure {
    kind: &'static str,
    message: String,
    starts: Option<Date>,
}
impl From<String> for Failure {
    fn from(message: String) -> Self {
        Self {
            kind: "SourceFormatChanged",
            message,
            starts: None,
        }
    }
}

fn cell(row: &[String], col: usize) -> &str {
    row.get(col).map_or("", String::as_str)
}
fn letters(mut col: usize) -> String {
    let mut out = vec![];
    loop {
        out.push((b'A' + (col % 26) as u8) as char);
        if col < 26 {
            break;
        }
        col = col / 26 - 1;
    }
    out.into_iter().rev().collect()
}
fn quoted(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let escaped = s
        .replace('\\', "\\\\")
        .replace(q, &format!("\\{q}"))
        .replace('\n', "\\n")
        .replace('\t', "\\t")
        .replace('\r', "\\r");
    format!("{q}{escaped}{q}")
}

#[derive(Serialize)]
#[serde(rename_all = "lowercase")]
enum Response {
    Snapshot(Snapshot),
    Error(Failure),
}

#[derive(Serialize)]
struct Checked {
    #[serde(skip_serializing_if = "Set::is_empty")]
    teacher_days: Set<Date>,
    #[serde(flatten)]
    result: Response,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args_os().skip(1);
    let mode = args.next();
    if mode.as_deref() == Some(std::ffi::OsStr::new("--vk")) {
        let directory = args.next().ok_or("нужен каталог состояния")?;
        vk::run(directory.into())?;
        return Ok(());
    }
    if mode.as_deref() == Some(std::ffi::OsStr::new("--serve")) {
        let socket = args.next().ok_or("нужен путь Unix-сокета")?;
        let directory = args.next().ok_or("нужен каталог состояния")?;
        service::serve(socket.into(), directory.into())?;
        return Ok(());
    }
    if mode.as_deref() == Some(std::ffi::OsStr::new("--canary")) {
        let directory = args.next().ok_or("нужен каталог состояния")?;
        let code = service::canary(directory.into()).unwrap_or_else(|e| {
            eprintln!("БЕДА: {e}");
            2
        });
        std::process::exit(code);
    }
    if mode.as_deref() == Some(std::ffi::OsStr::new("--http")) {
        let socket = args.next().ok_or("нужен путь Unix-сокета")?;
        let directory = args.next().ok_or("нужен каталог состояния")?;
        http::serve(socket.into(), directory.into())?;
        return Ok(());
    }
    if mode.as_deref() == Some(std::ffi::OsStr::new("--teacher-sheet")) {
        let text = io::read_to_string(io::stdin().lock())?;
        let pairs = teacher_sheet::parse(&text)?;
        serde_json::to_writer(io::BufWriter::new(io::stdout().lock()), &pairs)?;
        return Ok(());
    }
    if mode.as_deref() == Some(std::ffi::OsStr::new("--schedule-api")) {
        let path = args.next().ok_or("нужен файл снимка")?;
        let context = io::BufReader::new(std::fs::File::open(path)?);
        return api_schedule::serve(
            context,
            io::stdin().lock(),
            io::BufWriter::new(io::stdout().lock()),
        );
    }
    if mode.as_deref() == Some(std::ffi::OsStr::new("--archive")) {
        let directory = args.next().ok_or("нужен каталог состояния")?;
        let path = storage::archive(std::path::Path::new(&directory), io::stdin().lock())?;
        serde_json::to_writer(io::stdout().lock(), &path)?;
        return Ok(());
    }
    let mut bytes = Vec::new();
    io::stdin().lock().read_to_end(&mut bytes)?;
    let mut out = io::BufWriter::new(io::stdout().lock());
    match mode.as_ref().and_then(|a| a.to_str()) {
        Some("--fetch") => {
            let request = serde_json::from_slice(&bytes)?;
            drop(bytes);
            fetch::run(request, &mut out)?;
        }
        Some("--sheets") => {
            serde_json::to_writer(&mut out, &sheets::run(serde_json::from_slice(&bytes)?))?
        }
        Some("--check-snapshot") => storage::validate(&bytes)?,
        Some("--publish") => {
            let directory = args.next().ok_or("нужен каталог состояния")?;
            storage::publish(std::path::Path::new(&directory), &bytes)?;
            out.write_all(b"ok")?;
        }
        Some("--window") => window::run(bytes, &mut out)?,
        Some("--crosscheck") => {
            let found = teacher_sheet::compare(serde_json::from_slice(&bytes)?);
            serde_json::to_writer(&mut out, &serde_json::json!({"Ok": found}))?
        }
        Some("--exams") => {
            serde_json::to_writer(&mut out, &exams::parse(serde_json::from_slice(&bytes)?))?
        }
        Some("--calendar") => {
            serde_json::to_writer(&mut out, &calendar::parse(serde_json::from_slice(&bytes)?))?
        }
        Some("--retakes") => {
            serde_json::to_writer(&mut out, &retakes::parse(serde_json::from_slice(&bytes)?))?
        }
        _ => parse_schedule(bytes, &mut out)?,
    }
    out.flush()?;
    Ok(())
}

fn parse_schedule(bytes: Vec<u8>, out: impl Write) -> Result<(), serde_json::Error> {
    let request = serde_json::from_slice(&bytes)?;
    drop(bytes);
    let mut teacher_days = Set::new();
    let result = match schedule::parse(request, &mut teacher_days) {
        Ok(snapshot) => Response::Snapshot(snapshot),
        Err(error) => Response::Error(error),
    };
    serde_json::to_writer(
        out,
        &Checked {
            teacher_days,
            result,
        },
    )
}
