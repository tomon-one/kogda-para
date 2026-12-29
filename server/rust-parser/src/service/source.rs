use super::{Issue, Settings, read, save, utc};
use crate::{
    Date, Map, Snapshot,
    fetch::{Book, Failure, Search, Tab},
    sheets::{self, Sheet},
    window,
};
use chrono::{Datelike, Days};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::path::Path;
use tokio::time::Instant;

#[derive(Default)]
pub(super) struct Source {
    pub selected: Vec<Sheet>,
    pub hashes: Vec<(Sheet, String)>,
    pub dropped: crate::ByGroup<String>,
    unsaved: Value,
}

#[derive(Default)]
pub(super) struct Input {
    pub sheets: Vec<window::Sheet>,
    pub unavailable: Vec<window::Unavailable>,
    pub errors: Vec<Failure>,
    pub hashes: Vec<(Sheet, String)>,
}

pub(super) struct Turn<'a> {
    pub day: Date,
    pub deadline: Instant,
    pub cfg: &'a Settings,
    pub book: &'a mut Book,
    pub tabs: Option<Result<Vec<Tab>, Failure>>,
    pub canary: bool,
}

impl Turn<'_> {
    pub async fn list(&mut self) -> Result<Vec<Tab>, Failure> {
        if self.tabs.is_none() {
            self.tabs = Some(self.book.list(self.deadline, 0).await);
        }
        self.tabs.as_ref().unwrap().clone()
    }

    async fn resolve(
        &mut self,
        force: bool,
        lost: &[Sheet],
        missing: Option<Date>,
        texts: &mut Map<String, String>,
    ) -> Result<Vec<Sheet>, Issue> {
        if let Some(gid) = &self.cfg.gid {
            return Ok(vec![(format!("gid {gid}"), Some(gid.clone()))]);
        }
        let today = self.day;
        let (start, until) = if self.canary {
            (today, today)
        } else {
            (
                today - Days::new(today.weekday().num_days_from_monday().into()),
                today + Days::new(self.cfg.days - 1),
            )
        };
        let dir = &self.cfg.dir;
        let known = known(dir);
        let mut misses = sheets::query(
            json!({"misses":{"entries":read::<Map<String,Value>>(dir,"sheet_misses.json").unwrap_or_default(),"now":utc()}}),
        );
        let mut plan = sheets::query(
            json!({"known":known,"window":{"start":start,"until":until,"deep":force,
            "recent_miss":misses.get(start.to_string()).is_some(),"lost":lost,"missing":missing}}),
        );
        let mut selected: Vec<Sheet> = serde_json::from_value(plan["selected"].take())?;
        let search: Option<Date> = serde_json::from_value(plan["search"].take())?;
        if let Some(day) = search {
            let prefix = !selected.is_empty();
            let tabs = match self.list().await {
                Ok(t) => t,
                Err(e) if prefix && lost.is_empty() && !matches!(e, Failure::Deadline) => {
                    return Ok(selected);
                }
                Err(e) => return Err(e.into()),
            };
            let query = Search {
                day,
                until,
                deep: force,
                selected,
                today,
                probed: today,
                tabs,
                limits: crate::Limits {
                    min_dates: 1,
                    min_lessons: 1,
                    ..self.cfg.limits
                },
                known: serde_json::from_value(plan["known"].take())?,
            };
            let (mut meta, exports) = self.book.search(query, self.deadline).await?;
            *texts = exports;
            selected = serde_json::from_value(meta["selected"].take())?;
            if lost.is_empty() {
                save(dir, "sheet_index.json", &meta["known"]);
            }
            let must_find = selected.is_empty() || (!lost.is_empty() && prefix);
            if let Some(code) = meta["error"].as_str() {
                let e = if code == "paused" {
                    Failure::Http { status: 429 }
                } else {
                    serde_json::from_value(meta.clone())?
                };
                if must_find
                    || matches!(
                        e,
                        Failure::Closed | Failure::Deadline | Failure::Invalid | Failure::TooLarge
                    )
                {
                    return Err(e.into());
                }
            }
            if must_find && meta.get("unread").is_some() {
                return Err(Issue::Missing);
            }
            let dates: Vec<Date> = serde_json::from_value(meta["misses"].take())?;
            if !dates.is_empty() {
                for day in dates {
                    misses[day.to_string()] = json!(utc());
                }
                save(dir, "sheet_misses.json", &misses);
            }
            plan["known"] = meta["known"].take();
        }
        if selected.is_empty() {
            return Err(Issue::Missing);
        }
        if !lost.is_empty() {
            save(dir, "sheet_index.json", &plan["known"]);
        }
        if self.canary {
            selected.truncate(1);
        }
        Ok(selected)
    }
}

fn known(dir: &Path) -> sheets::Known {
    let mut entries = read::<sheets::Known>(dir, "sheet_index.json").unwrap_or_default();
    entries.retain(|_, v| v.is_object());
    entries
}

impl Source {
    pub async fn load(
        &mut self,
        turn: &mut Turn<'_>,
        force: bool,
        lost: &[Sheet],
        missing: Option<Date>,
    ) -> Result<Input, Issue> {
        let mut texts = Map::new();
        if self.selected.is_empty() || force {
            self.selected.clear();
            self.selected = turn.resolve(force, lost, missing, &mut texts).await?;
        }
        let mut data = Input::default();
        for sheet @ (title, gid) in &self.selected {
            let id = gid.as_deref().ok_or(Failure::Invalid)?;
            let result = match texts.remove(id) {
                Some(text) => Ok(text),
                None => turn.book.csv(id, turn.deadline).await,
            };
            match result {
                Ok(text) => {
                    let digest = format!("{:x}", Sha256::digest(text.as_bytes()));
                    data.hashes.push((sheet.clone(), digest));
                    data.sheets.push(window::Sheet {
                        title: title.clone(),
                        gid: gid.clone(),
                        text,
                    });
                }
                Err(Failure::Http { status: 400 | 404 })
                    if lost.is_empty() && turn.cfg.gid.is_none() =>
                {
                    return Err(Issue::Moved(sheet.clone()));
                }
                Err(e @ (Failure::Deadline | Failure::Closed | Failure::Invalid)) => {
                    return Err(e.into());
                }
                Err(e) if data.sheets.is_empty() => return Err(e.into()),
                Err(e) => {
                    data.errors.push(e);
                    let rejected =
                        matches!(e, Failure::TooLarge).then(|| "лист больше предела".into());
                    data.unavailable.push(window::Unavailable {
                        title: title.clone(),
                        gid: gid.clone(),
                        rejected,
                    });
                }
            }
        }
        Ok(data)
    }

    pub fn same(&self, data: &Input, old: &Snapshot, today: Date) -> bool {
        !data.hashes.is_empty()
            && self.hashes == data.hashes
            && (self.dropped.is_empty() || old.dates.last().is_some_and(|last| *last >= today))
            && data.unavailable.iter().all(|u| {
                self.dropped.contains_key(&u.title)
                    && !old.places.get(&today).is_some_and(|p| p.gid == u.gid)
            })
    }

    pub fn shorten(&mut self, dir: &Path, today: Date, snapshot: &Snapshot) {
        let places: Map<_, _> = snapshot
            .places
            .iter()
            .map(|(day, p)| (day, &p.gid))
            .collect();
        let known = sheets::query(
            json!({"known":known(dir),"shorten":{"day":today,"probed":today,
            "sheets":self.selected,"places":places}}),
        );
        save(dir, "sheet_index.json", &known);
        self.selected.clear();
    }

    pub fn watch(&mut self, dir: &Path, tabs: Vec<Tab>) -> Option<Value> {
        let titles: Vec<_> = tabs.into_iter().map(|t| (t.title, t.hidden)).collect();
        let result = sheets::query(json!({"watch":{"directory":dir,"titles":titles,
            "seen":self.unsaved["titles"],"retry":self.unsaved["retry"]}}));
        self.unsaved = if result["error"].is_null() {
            Value::Null
        } else {
            result.clone()
        };
        result["fresh"]
            .as_array()
            .is_some_and(|a| !a.is_empty())
            .then_some(result)
    }

    pub fn watched(&mut self, dir: &Path, mut result: Value) {
        if result["retry"].as_object().is_some_and(|v| !v.is_empty()) {
            let mut accepted =
                sheets::query(json!({"watched":{"directory":dir,"retry":result["retry"]}}));
            if !self.unsaved.is_null() || !accepted["error"].is_null() {
                result["retry"] = accepted["retry"].take();
                self.unsaved = result;
            }
        }
    }
}
