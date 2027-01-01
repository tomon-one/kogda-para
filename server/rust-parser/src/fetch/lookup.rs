use super::{Client, Failure, Instant, Request, fetch, pause, report, timeout_at};
use crate::{
    Date, Limits, Map, Set, schedule,
    sheets::{self, Sheet},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::io::{self, Write};
use std::time::Duration;

#[derive(Clone, Deserialize)]
pub(crate) struct Tab {
    pub(crate) title: String,
    pub(crate) gid: Option<String>,
    pub(crate) hidden: bool,
}

#[derive(Clone, Deserialize)]
pub(crate) struct Search {
    pub(crate) day: Date,
    pub(crate) until: Date,
    pub(crate) deep: bool,
    pub(crate) selected: Vec<Sheet>,
    pub(crate) today: Date,
    pub(crate) probed: Date,
    pub(crate) limits: Limits,
    pub(crate) known: sheets::Known,
    pub(crate) tabs: Vec<Tab>,
}

enum Match {
    Found(Sheet),
    Miss(Option<Sheet>),
    Failed(Value),
}

#[derive(Default)]
struct Exports {
    texts: Map<String, String>,
    fallback: bool,
}

impl Exports {
    fn retain(&mut self, choice: &mut Choice) {
        if let Some(gid) = &choice.sheet.1
            && !choice.text.is_empty()
        {
            self.texts
                .insert(gid.clone(), std::mem::take(&mut choice.text));
        }
    }
}

struct Choice {
    sheet: Sheet,
    text: String,
    first: Date,
    last: Date,
    count: usize,
}

impl Choice {
    fn better_than(&self, old: &Self, day: Date) -> bool {
        self.count > old.count
            || (self.count == 0
                && old.count == 0
                && sheets::distance(day, self.first, self.last)
                    < sheets::distance(day, old.first, old.last))
    }

    fn remember(&self, known: &mut sheets::Known, probed: Date) {
        let (title, gid) = self.sheet.clone();
        sheets::remember(known, title, gid, self.first, self.last, probed);
    }
}

impl Search {
    async fn probe(
        &self,
        tab: &Tab,
        text: String,
        deadline: Instant,
    ) -> io::Result<Result<Option<Choice>, Failure>> {
        if text.trim().is_empty() {
            return Ok(Err(Failure::Invalid));
        }
        let day = self.day;
        let today = self.today;
        let sheet = crate::Request {
            text,
            sheet_title: tab.title.clone(),
            gid: tab.gid.clone(),
            around: Some(day),
            limits: self.limits,
            previous: None,
            teacher_pairs: Map::new(),
            request_teacher_pairs: false,
        };
        // Отдельный лист не должен занять всё время, отведённое на книгу.
        let until = deadline.min(Instant::now() + Duration::from_secs(30));
        let parse = tokio::task::spawn_blocking(move || {
            let range = match schedule::parse_sheet(&sheet, &mut Set::new()) {
                Ok(snapshot) => snapshot.probe(day),
                // Лист с разметкой, но без пар ещё не считается опубликованным.
                Err(e) if e.kind == "SheetTooSmall" => None,
                Err(_) => return Err(Failure::Invalid),
            };
            Ok(range.map(|(first, last, count)| Choice {
                sheet: (sheet.sheet_title, sheet.gid),
                text: sheet.text,
                first,
                last,
                count: if day == today { count } else { 0 },
            }))
        });
        match timeout_at(until, parse).await {
            Ok(result) => Ok(result?),
            Err(_) => Ok(Err(Failure::Deadline)),
        }
    }

    async fn scan(
        &mut self,
        req: &mut Request,
        client: &Client,
        deadline: Instant,
        exports: &mut Exports,
    ) -> io::Result<Match> {
        let day = self.day;
        let titles: Vec<_> = self
            .tabs
            .iter()
            .map(|t| (t.title.clone(), t.hidden))
            .collect();
        let mut best: Option<Choice> = None;
        let mut unread = Vec::new();
        let mut network = Vec::new();
        for i in sheets::candidates(day, &titles) {
            let tab = &self.tabs[i];
            req.gid.clone_from(&tab.gid);
            let keep = self.selected.iter().any(|(_, id)| *id == tab.gid);
            // Уже загруженный лист нужен за пределами его недели только для неполных данных на сегодня.
            if keep
                && day != self.today
                && tab
                    .gid
                    .as_ref()
                    .is_some_and(|id| exports.texts.contains_key(id))
            {
                continue;
            }
            let cached = tab.gid.as_ref().and_then(|id| exports.texts.remove(id));
            let text = match (tab.gid.as_ref().filter(|id| !id.is_empty()), cached) {
                (None, _) => Err(Failure::Invalid),
                (_, Some(text)) => Ok(text),
                (Some(_), None) => {
                    if let Some(error) = pause(req) {
                        return Ok(Match::Failed(error));
                    }
                    fetch(req, client, deadline)
                        .await
                        .and_then(|(bytes, via_exit)| {
                            exports.fallback |= via_exit;
                            String::from_utf8(bytes).map_err(|_| Failure::Invalid)
                        })
                }
            };
            let probe = match text {
                Ok(text) => self.probe(tab, text, deadline).await?,
                Err(error) => Err(error),
            };
            let mut choice = match probe {
                Ok(Some(choice)) => choice,
                Ok(None) => continue,
                Err(e @ (Failure::Closed | Failure::Deadline | Failure::Http { status: 429 })) => {
                    let mut error = report(req, e);
                    error["gid"] = json!(tab.gid);
                    return Ok(Match::Failed(error));
                }
                Err(e) => {
                    // Недоступный календарь не мешает искать расписание групп.
                    if tab.title.to_lowercase().contains("групп") {
                        unread.push(&tab.title);
                        if matches!(
                            e,
                            Failure::Network | Failure::Timeout | Failure::Http { status: 500.. }
                        ) {
                            network.push(e);
                        }
                    }
                    continue;
                }
            };
            choice.remember(&mut self.known, self.probed);
            // При поиске следующей недели в выборку может снова попасть уже выбранный лист.
            let covered = choice.first <= day && day <= choice.last;
            if covered || keep {
                exports.retain(&mut choice);
            }
            if covered {
                return Ok(Match::Found(choice.sheet));
            }
            // Пока полного листа нет, достаточно лучшего частичного совпадения или ближайшего по дате CSV.
            if best.as_ref().is_none_or(|old| choice.better_than(old, day)) {
                best = Some(choice);
            }
        }
        if !unread.is_empty() {
            let error = if unread.len() == network.len() {
                json!(network.last())
            } else {
                json!({"unread":unread})
            };
            return Ok(Match::Failed(error));
        }
        if let Some(mut choice) = best.take_if(|s| s.count > 0) {
            choice.last = day;
            choice.remember(&mut self.known, self.probed);
            exports.retain(&mut choice);
            return Ok(Match::Found(choice.sheet));
        }
        let nearest = sheets::nearest(&self.known, day);
        if let Some(mut choice) = best.filter(|s| Some(&s.sheet) == nearest.as_ref()) {
            exports.retain(&mut choice);
        }
        Ok(Match::Miss(nearest))
    }

    pub(crate) async fn run(
        self,
        req: &mut Request,
        client: &Client,
        deadline: Instant,
        out: &mut impl Write,
    ) -> io::Result<()> {
        if req.key.is_some() || req.gid.is_some() || req.window.is_some() {
            return writeln!(out, "{}", json!(Failure::Invalid));
        }
        let (mut result, texts) = self.resolve(req, client, deadline).await?;
        result["exports"] = json!(
            texts
                .iter()
                .map(|(gid, text)| (gid, text.len()))
                .collect::<Vec<_>>()
        );
        writeln!(out, "{result}")?;
        for text in texts.values() {
            out.write_all(text.as_bytes())?;
        }
        Ok(())
    }

    pub(crate) async fn resolve(
        mut self,
        req: &mut Request,
        client: &Client,
        deadline: Instant,
    ) -> io::Result<(Value, Map<String, String>)> {
        let mut exports = Exports::default();
        let mut misses = Vec::new();
        let mut result = loop {
            let sheet = match self.scan(req, client, deadline, &mut exports).await? {
                Match::Found(sheet) => sheet,
                Match::Miss(nearest) => {
                    misses.push(self.day);
                    let Some(sheet) = nearest else {
                        break json!({});
                    };
                    sheet
                }
                Match::Failed(error) => break error,
            };
            let first = self.selected.is_empty();
            let next = if first {
                self.selected.push(sheet);
                None
            } else {
                Some(sheet)
            };
            let index = sheets::Index::load(&self.known);
            let more;
            (self.selected, more) =
                index.extend(self.selected, self.until, next, self.deep && first);
            // За один заход ищем начальную неделю и максимум одно продолжение.
            if let Some(day) = more.filter(|&d| d > self.day) {
                self.day = day;
            } else {
                break json!({});
            }
        };
        result["selected"] = json!(self.selected);
        result["misses"] = json!(misses);
        result["day"] = json!(self.day);
        result["known"] = Value::Object(self.known.into_iter().collect());
        result["fallback"] = json!(exports.fallback);
        Ok((result, exports.texts))
    }
}
