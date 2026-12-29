pub(crate) mod rooms;
pub(crate) mod teachers;
use crate::{Date, Days, Lesson, Map, Snapshot, letters};
use chrono::{Datelike, Duration};
use serde::Deserialize;
use serde_json::{Value, json};
use std::io::{BufRead, Write};
use std::sync::LazyLock;

type Bells = Map<u8, [String; 2]>;

#[derive(Deserialize)]
pub(crate) struct Timetable {
    bells: Bells,
    new_bells_from: Date,
    new_bells: Bells,
    pub(crate) session_start: Date,
    pub(crate) session_end: Date,
    pub(crate) break_end: Date,
}

pub(crate) static TIMETABLE: LazyLock<Timetable> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../src/whensclass/domain/timetable.json")).unwrap()
});

impl Timetable {
    pub(crate) fn bells_on(&self, day: Date) -> &Bells {
        if day >= self.new_bells_from {
            &self.new_bells
        } else {
            &self.bells
        }
    }

    pub(crate) fn winter_break(&self, day: Date) -> bool {
        self.session_end < day && day <= self.break_end
    }

    pub(crate) fn possible_break(&self, day: Date, last: Date) -> bool {
        // После каникул отсутствие нового листа снова требует внимания.
        let last = if day > self.break_end {
            last.max(self.break_end)
        } else {
            last
        };
        (day - last).num_days() > 7
    }
}

#[derive(Deserialize)]
pub(crate) struct Context {
    pub(crate) snapshot: Snapshot,
    pub(crate) generated: String,
    source_url: String,
    pub(crate) bells: Bells,
    short_names: Map<String, String>,
    calendar_window: [Date; 2],
    unread_since: Option<String>,
    #[serde(default)]
    place_order: Vec<Date>,
}

#[derive(Deserialize)]
pub(crate) struct Query {
    pub(crate) group: String,
    pub(crate) today: Date,
    pub(crate) start: Date,
    pub(crate) days: u8,
    pub(crate) marks: bool,
    #[serde(default)]
    pub(crate) calendar: Days<String>,
    pub(crate) wire: Option<crate::api_home::V1>,
    pub(crate) home: Option<crate::api_home::Home>,
}

// Держим снимок в памяти между запросами. Каждая строка после снимка — один запрос.
pub fn serve(
    mut context_input: impl BufRead,
    input: impl BufRead,
    mut output: impl Write,
) -> Result<(), Box<dyn std::error::Error>> {
    let mut line = String::new();
    context_input.read_line(&mut line)?;
    let mut context: Context = serde_json::from_str(&line)?;
    drop(line);
    drop(context_input);
    let (busy, fullest) = context.prepare();
    let mut gzip = crate::api_home::PageGzip::new();
    writeln!(output, "ready")?;
    output.flush()?;
    let groups: Vec<_> = context
        .snapshot
        .groups
        .iter()
        .map(|group| json!({"id": group.id, "name": group.name}))
        .collect();
    let groups = serde_json::to_vec(&json!({"v": 1, "gen": context.generated, "groups": groups}))?;
    for line in input.lines() {
        let line = line?;
        if line == "groups" {
            output.write_all(&groups)?;
            writeln!(output)?;
            output.flush()?;
            continue;
        }
        let mut query: Query = serde_json::from_str(&line)?;
        if let Some(mut home) = query.home.take() {
            let schedule = home
                .schedule
                .take()
                .unwrap_or_else(|| context.answer(&query, &busy, fullest));
            let meta = context.home_meta(&home.state, query.today);
            home.write_response(
                schedule,
                &meta,
                query.start,
                query.days,
                &mut gzip,
                &mut output,
            )?;
        } else {
            let response = context.answer(&query, &busy, fullest);
            if let Some(wire) = query.wire {
                wire.write_response(&response, &mut output)?;
            } else {
                serde_json::to_writer(&mut output, &response)?;
                writeln!(output)?;
            }
        }
        output.flush()?;
    }
    Ok(())
}

impl Context {
    pub(crate) fn from_snapshot(snapshot: Snapshot, generated: String, source_url: String) -> Self {
        let first = snapshot.dates.iter().copied().min().unwrap_or(Date::MIN);
        Self {
            short_names: crate::subjects::for_snapshot(&snapshot),
            place_order: snapshot.places.keys().copied().collect(),
            unread_since: snapshot
                .unread_since
                .as_deref()
                .and_then(|s| s.parse::<chrono::DateTime<chrono::Utc>>().ok())
                .map(|t| t.to_rfc3339_opts(chrono::SecondsFormat::Secs, true)),
            snapshot,
            generated,
            source_url,
            bells: TIMETABLE.bells_on(first).clone(),
            calendar_window: [TIMETABLE.session_end, TIMETABLE.break_end],
        }
    }

    fn own_bells(&self, day: Date) -> Option<&Bells> {
        if self.bells.is_empty() {
            return None;
        }
        // У ответа одна базовая сетка, даже если лист пересекает смену звонков.
        let grid = self
            .snapshot
            .bells
            .get(&day)
            .unwrap_or_else(|| TIMETABLE.bells_on(day));
        grid.iter()
            .any(|(n, span)| self.bells.get(n) != Some(span))
            .then_some(grid)
    }

    pub(crate) fn prepare(&mut self) -> (Days<usize>, usize) {
        self.snapshot.dates.sort_unstable();
        self.snapshot.filling()
    }

    pub(crate) fn home_meta(
        &self,
        live: &crate::api_home::State,
        today: Date,
    ) -> serde_json::Map<String, Value> {
        let unread = &self.snapshot.unread;
        let affected = live.status == "ok"
            && unread
                .values()
                .any(|days| days.range(today..).next().is_some());
        let status = if affected { "stale" } else { &live.status };
        let mut meta = serde_json::Map::new();
        meta.insert("gen".into(), json!(self.generated));
        meta.insert("status".into(), json!(status));
        if live.editing || !unread.is_empty() {
            meta.insert(
                "refresh".into(),
                json!(if live.editing {
                    "editing"
                } else {
                    &live.status
                }),
            );
        }
        let since = if affected {
            self.unread_since.as_ref()
        } else {
            live.failing_since.as_ref()
        };
        if status != "ok"
            && let Some(since) = since
        {
            meta.insert("since".into(), json!(since));
        }
        if let Some(checked) = &live.checked {
            meta.insert("checked".into(), json!(checked));
        }
        if let Some(calendar) = live.calendar.as_ref().filter(|s| !s.is_empty()) {
            meta.insert("calendar".into(), json!(calendar));
        }
        if live.min_build > 0 {
            meta.insert("min".into(), json!(live.min_build));
        }
        let place = self.snapshot.places.get(&today).or_else(|| {
            let day = self
                .place_order
                .iter()
                .min_by_key(|&&day| (day - today).num_days().abs())?;
            self.snapshot.places.get(day)
        });
        let gid = place
            .and_then(|p| p.gid.as_ref())
            .filter(|gid| !gid.is_empty());
        let url = gid.map_or_else(
            || self.source_url.clone(),
            |gid| format!("{}#gid={gid}", self.source_url),
        );
        meta.insert("src_url".into(), json!(url));
        meta
    }

    pub(crate) fn sheet(&self, today: Date, busy: &Days<usize>, fullest: usize) -> &[Date] {
        self.snapshot.published(Some(today), busy, fullest)
    }
    fn edge(&self, group: &str, today: Date, marks: bool, sheet: &[Date]) -> Option<Date> {
        let lessons = self.snapshot.schedule.get(group);
        let unread = self.snapshot.unread.get(group);
        let edge = lessons.and_then(|days| {
            days.iter()
                .rev()
                .find_map(|(&day, items)| (!items.is_empty()).then_some(day))
        });
        edge.map(|mut last| {
            if let Some(&sheet_last) = sheet.last() {
                let sunday =
                    last + Duration::days(i64::from(6 - last.weekday().num_days_from_monday()));
                last = last.max(sunday.min(sheet_last));
            }
            if let Some(unread) = unread {
                if marks {
                    for &day in unread.keys() {
                        let next = last + Duration::days(1);
                        let after = sheet
                            .get(sheet.partition_point(|d| *d <= last))
                            .copied()
                            .unwrap_or(next);
                        if last < day && day <= after && sheet.last().is_none_or(|d| day <= *d) {
                            last = day;
                        }
                    }
                } else if let Some((&day, _)) = unread.range(today..).find(|(_, known)| !**known) {
                    last = last.min(day - Duration::days(1));
                }
            }
            last
        })
    }

    pub(crate) fn answer(&self, query: &Query, busy: &Days<usize>, fullest: usize) -> Value {
        if !(1..=14).contains(&query.days) || (query.start - query.today).num_days().abs() > 366 {
            return json!({"error": "период вне допустимых границ"});
        }
        let snapshot = &self.snapshot;
        let Some(group) = snapshot.groups.iter().find(|g| g.id == query.group) else {
            return Value::Null;
        };
        let lessons = snapshot.schedule.get(&group.id);
        let unread = snapshot.unread.get(&group.id);
        let sheet = self.sheet(query.today, busy, fullest);
        let edge = self.edge(&group.id, query.today, query.marks, sheet);
        let end = edge.map_or(0, |last| snapshot.dates.partition_point(|d| *d <= last));
        let covered = &snapshot.dates[..end];
        let window: Vec<_> = (0..query.days)
            .filter_map(|offset| {
                query
                    .start
                    .checked_add_signed(Duration::days(i64::from(offset)))
            })
            .collect();
        let gid = window
            .iter()
            .filter_map(|d| snapshot.places.get(d)?.gid.as_deref())
            .find(|gid| !gid.is_empty());
        let mut days = Vec::with_capacity(window.len());
        for day in window {
            let state = query.calendar.get(&day);
            let calendar_day = state.is_some_and(|s| !s.is_empty())
                && (self.calendar_window[0] <= day && day <= self.calendar_window[1]
                    || snapshot.dates.binary_search(&day).is_ok());
            if !calendar_day && covered.binary_search(&day).is_err() {
                continue;
            }
            let items = lessons
                .and_then(|days| days.get(&day))
                .map_or(&[][..], Vec::as_slice);
            let moved = snapshot
                .day_columns
                .get(&group.id)
                .and_then(|days| days.get(&day))
                .map(|&col| letters(col));
            let items_json: Vec<_> = items
                .iter()
                .map(|item| self.lesson(item, moved.as_deref()))
                .collect();
            let mut value = json!({"d": day});
            value["l"] = Value::Array(items_json);
            if let Some(place) = snapshot
                .places
                .get(&day)
                .filter(|p| gid.is_some() && gid == p.gid.as_deref())
            {
                value["row"] = json!(place.row);
            }
            if let Some(col) = moved {
                value["col"] = json!(col);
            }
            if let Some(state) = state {
                value["st"] = json!(state);
            }
            if let Some(grid) = self.own_bells(day) {
                value["bl"] = json!(grid);
            }
            if query.marks
                && let Some(known) = unread.and_then(|days| days.get(&day))
            {
                value["un"] = json!(if *known && !items.is_empty() {
                    "kept"
                } else {
                    "missing"
                });
            }
            days.push(value);
        }
        let mut response = json!({
            "v": 1, "g": group.id, "gn": group.name, "gen": self.generated,
            "src": snapshot.sheet_title
        });
        response["days"] = Value::Array(days);
        let columns = gid.and_then(|g| snapshot.sheet_columns.get(g));
        let col = match columns {
            Some(columns) => columns.get(&group.id).copied(),
            None => Some(group.column),
        };
        if let Some(col) = col {
            response["col"] = json!(letters(col));
        }
        if let Some(gid) = gid {
            response["src_url"] = json!(format!("{}#gid={gid}", self.source_url));
        }
        if let (Some(first), Some(last)) = (covered.first(), covered.last()) {
            response["cov"] = json!([first, last]);
        }
        if !self.bells.is_empty() {
            response["bells"] = json!(self.bells);
        }
        response
    }

    fn lesson(&self, item: &Lesson, col: Option<&str>) -> Value {
        let mut value = json!({"n": item.number, "s": item.subject});
        let short = self
            .short_names
            .get(&item.subject)
            .filter(|s| *s != &item.subject);
        if let Some(text) = short.filter(|s| !s.is_empty()) {
            value["sn"] = json!(text);
        }
        if let Some(kind) = item.kind.as_deref().filter(|s| !s.is_empty()) {
            value["k"] = json!(kind);
        }
        if !item.teachers.is_empty() {
            value["t"] = json!(item.teachers);
        }
        for (key, text) in [("r", item.room.as_deref()), ("u", item.url.as_deref())] {
            if let Some(text) = text.filter(|s| !s.is_empty()) {
                value[key] = json!(text);
            }
        }
        if item.online {
            value["o"] = json!(1);
        }
        if item.cancelled {
            value["x"] = json!(1);
        }
        if let Some(note) = item.note.as_deref().filter(|s| !s.is_empty()) {
            value["c"] = json!(note);
        }
        if let Some(col) = col {
            value["col"] = json!(col);
        }
        value
    }
}
