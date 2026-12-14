mod api_home;
mod api_schedule;
mod cells;
mod draft;
mod groups;
mod http;
mod http_groups;
mod http_schedule;
mod input;
mod push_store;
mod rows;
mod schedule;
mod sections;
mod subjects;
mod teacher_sheet;
#[cfg(test)]
mod tests;

use chrono::NaiveDate as Date;
use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap as Map, BTreeSet as Set};
use std::io::{self, Write};

macro_rules! re {
    ($pattern:literal) => {{
        static RE: std::sync::LazyLock<regex::Regex> =
            std::sync::LazyLock::new(|| regex::Regex::new($pattern).unwrap());
        &*RE
    }};
}
pub(crate) use re;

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

#[derive(Deserialize, Serialize)]
struct Place {
    gid: Option<String>,
    row: usize,
}

#[derive(Default, Deserialize, Serialize)]
#[serde(default)]
struct Snapshot {
    sheet_title: String,
    groups: Vec<Group>,
    schedule: ByGroup<Days<Vec<Lesson>>>,
    dates: Vec<Date>,
    places: Days<Place>,
    sheet_columns: Map<String, Map<String, usize>>,
    day_columns: ByGroup<Days<usize>>,
    unnamed: Map<usize, usize>,
    day_rows: Days<usize>,
    unread: ByGroup<Days<bool>>,
    unread_why: Vec<String>,
    unread_since: Option<String>,
    bells: Days<Map<u8, [String; 2]>>,
}

#[derive(Deserialize)]
struct TeacherPair {
    number: u64,
    subject: String,
    group: String,
}

#[derive(Deserialize)]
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
    #[serde(rename = "teacher_days")]
    TeacherDays(Set<Date>),
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args_os().skip(1);
    let mode = args.next();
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
    if mode.is_some_and(|arg| arg == "--schedule-api") {
        let path = args.next().ok_or("нужен файл снимка")?;
        let context = io::BufReader::new(std::fs::File::open(path)?);
        return api_schedule::serve(
            context,
            io::stdin().lock(),
            io::BufWriter::new(io::stdout().lock()),
        );
    }
    let request = serde_json::from_reader(io::stdin().lock())?;
    let mut out = io::BufWriter::new(io::stdout().lock());
    let mut missing = Set::new();
    let result = schedule::parse(request, &mut missing);
    let response = match result {
        _ if !missing.is_empty() => Response::TeacherDays(missing),
        Ok(snapshot) => Response::Snapshot(snapshot),
        Err(error) => Response::Error(error),
    };
    serde_json::to_writer(&mut out, &response)?;
    out.flush()?;
    Ok(())
}
