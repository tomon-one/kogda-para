use crate::Date;
use blake2::{
    Blake2bVar,
    digest::{Update, VariableOutput},
};
use chrono::Duration;
use flate2::{Compress, Compression, FlushCompress, Status};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::fmt::Write as _;
use std::io::{self, Write};

const LIMIT: usize = 14_000;

// За пределом страницы достаточно одного лишнего байта, чтобы попробовать меньше дней.
pub struct PageGzip {
    codec: Compress,
    buffer: Vec<u8>,
}

impl PageGzip {
    pub fn new() -> Self {
        Self {
            codec: Compress::new_gzip(Compression::new(6), 15),
            buffer: vec![0; LIMIT + 1],
        }
    }

    fn encode(&mut self, raw: &[u8]) -> io::Result<Option<&[u8]>> {
        self.codec.reset();
        let status = self
            .codec
            .compress(raw, &mut self.buffer, FlushCompress::Finish)?;
        let size = self.codec.total_out() as usize;
        Ok((status == Status::StreamEnd && size <= LIMIT).then(|| &self.buffer[..size]))
    }
}

#[derive(Deserialize)]
pub struct Home {
    pub schedule: Option<Value>,
    pub state: State,
    pub(crate) notice: Value,
    pub(crate) revision: String,
    pub(crate) encoding: Option<Encoding>,
    pub(crate) if_none_match: Option<String>,
}

#[derive(Deserialize)]
pub struct State {
    pub status: String,
    pub checked: Option<String>,
    pub failing_since: Option<String>,
    pub calendar: Option<String>,
    pub min_build: i64,
    pub editing: bool,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub(crate) enum Encoding {
    Gzip,
    Identity,
}

#[derive(Serialize)]
pub(crate) struct Header<'a> {
    pub(crate) status: u16,
    pub(crate) length: usize,
    pub(crate) etag: Option<&'a str>,
    pub(crate) encoding: Option<Encoding>,
}

impl Header<'_> {
    fn write(self, bytes: &[u8], out: &mut impl Write) -> io::Result<()> {
        serde_json::to_writer(&mut *out, &self)?;
        writeln!(out)?;
        out.write_all(bytes)
    }
}

#[derive(Serialize)]
struct Compact<'a> {
    #[serde(flatten)]
    rest: &'a Map<String, Value>,
    days: &'a [Value],
}

#[derive(Serialize)]
struct Continuation<'a> {
    from: Date,
    days: u8,
    rev: &'a str,
}

#[derive(Serialize)]
struct Body<'a> {
    v: u8,
    meta: &'a Map<String, Value>,
    notice: Value,
    schedule: Compact<'a>,
    rev: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    next: Option<Continuation<'a>>,
}

impl Home {
    pub fn write_response(
        self,
        schedule: Value,
        meta: &Map<String, Value>,
        start: Date,
        days: u8,
        gzip: &mut PageGzip,
        out: &mut impl Write,
    ) -> io::Result<()> {
        self.render(schedule, meta, start, days, gzip, |header, bytes| {
            header.write(bytes, out)
        })
    }

    pub(crate) fn render<T>(
        self,
        schedule: Value,
        meta: &Map<String, Value>,
        start: Date,
        days: u8,
        gzip: &mut PageGzip,
        respond: impl FnOnce(Header<'_>, &[u8]) -> io::Result<T>,
    ) -> io::Result<T> {
        if schedule.is_null() {
            return error(404, "расписание не найдено", respond);
        }
        let Some(encoding) = self.encoding else {
            return respond(
                Header {
                    status: 406,
                    length: 0,
                    etag: None,
                    encoding: None,
                },
                &[],
            );
        };
        let Value::Object(mut compact) = schedule else {
            return Err(io::Error::other("ожидался объект расписания"));
        };
        compact.retain(|key, _| key != "v" && key != "gen");
        let Some(Value::Array(mut entries)) = compact.shift_remove("days") else {
            return Err(io::Error::other("нет дней расписания"));
        };
        for day in &mut entries {
            let Some(col) = day.get("col").cloned() else {
                continue;
            };
            if let Some(Value::Array(lessons)) = day.get_mut("l") {
                for lesson in lessons {
                    if let Some(item) = lesson.as_object_mut()
                        && item.get("col") == Some(&col)
                    {
                        item.shift_remove("col");
                    }
                }
            }
        }
        let mut body = Body {
            v: 2,
            notice: self.notice,
            meta,
            schedule: Compact {
                rest: &compact,
                days: &entries,
            },
            rev: &self.revision,
            next: None,
        };
        let mut raw = Vec::new();
        for count in (1..=days).rev() {
            let following = start + Duration::days(i64::from(count));
            let iso = following.to_string();
            let end = entries
                .partition_point(|entry| entry["d"].as_str().is_some_and(|d| d < iso.as_str()));
            body.schedule.days = &entries[..end];
            body.next = (count < days).then_some(Continuation {
                from: following,
                days: days - count,
                rev: &self.revision,
            });
            raw.clear();
            serde_json::to_writer(&mut raw, &body)?;
            let bytes = match encoding {
                Encoding::Gzip => match gzip.encode(&raw)? {
                    Some(bytes) => bytes,
                    None => continue,
                },
                Encoding::Identity if raw.len() <= LIMIT => raw.as_slice(),
                Encoding::Identity => continue,
            };
            let tag = etag(&raw);
            if matches(self.if_none_match.as_deref(), &tag) {
                return respond(
                    Header {
                        status: 304,
                        length: 0,
                        etag: Some(&tag),
                        encoding: None,
                    },
                    &[],
                );
            }
            return respond(
                Header {
                    status: 200,
                    length: bytes.len(),
                    etag: Some(&tag),
                    encoding: Some(encoding),
                },
                bytes,
            );
        }
        error(413, "один день превышает лимит ответа", respond)
    }
}

fn error<T>(
    status: u16,
    message: &str,
    respond: impl FnOnce(Header<'_>, &[u8]) -> io::Result<T>,
) -> io::Result<T> {
    let bytes = serde_json::to_vec(&serde_json::json!({"error": message}))?;
    respond(
        Header {
            status,
            length: bytes.len(),
            etag: None,
            encoding: None,
        },
        &bytes,
    )
}

pub(crate) fn etag(raw: &[u8]) -> String {
    format!("W/\"{}\"", digest(raw))
}

pub(crate) fn digest(raw: &[u8]) -> String {
    let mut hasher = Blake2bVar::new(12).unwrap();
    hasher.update(raw);
    let mut sum = [0; 12];
    hasher.finalize_variable(&mut sum).unwrap();
    let mut tag = String::with_capacity(24);
    for byte in sum {
        write!(tag, "{byte:02x}").unwrap();
    }
    tag
}

pub(crate) fn matches(header: Option<&str>, tag: &str) -> bool {
    let weak = tag.strip_prefix("W/").unwrap_or(tag);
    header.is_some_and(|s| {
        s.split(',')
            .map(str::trim)
            .any(|s| s == "*" || s.strip_prefix("W/").unwrap_or(s) == weak)
    })
}

#[derive(Deserialize)]
pub struct V1 {
    pub(crate) gzip: bool,
    pub(crate) if_none_match: Option<String>,
}

impl V1 {
    pub fn write_response(&self, schedule: &Value, out: &mut impl Write) -> io::Result<()> {
        self.render(schedule, true, |header, bytes| header.write(bytes, out))
    }

    pub(crate) fn render<T>(
        &self,
        schedule: &Value,
        identity_allowed: bool,
        respond: impl FnOnce(Header<'_>, &[u8]) -> io::Result<T>,
    ) -> io::Result<T> {
        if schedule.is_null() {
            return error(404, "группа не найдена", respond);
        }
        let raw = serde_json::to_vec(schedule)?;
        let tag = etag(&raw);
        let mut header = Header {
            status: 200,
            length: raw.len(),
            etag: Some(&tag),
            encoding: None,
        };
        if matches(self.if_none_match.as_deref(), &tag) {
            header.status = 304;
            header.length = 0;
            return respond(header, &[]);
        }
        if self.gzip && (!identity_allowed || raw.len() >= 500) {
            let mut encoder = flate2::write::GzEncoder::new(Vec::new(), Compression::default());
            encoder.write_all(&raw)?;
            let bytes = encoder.finish()?;
            header.encoding = Some(Encoding::Gzip);
            header.length = bytes.len();
            return respond(header, &bytes);
        }
        respond(header, &raw)
    }
}
