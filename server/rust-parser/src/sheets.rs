use crate::{Date, Map, re};
use chrono::{DateTime, Datelike, Duration, Utc};
use indexmap::IndexMap;
use serde::Deserialize;
use serde_json::{Value, json};

mod watch;

pub(crate) type Sheet = (String, Option<String>);

pub(crate) type Known = IndexMap<String, Value>;

pub(crate) fn remember(
    known: &mut Known,
    title: String,
    gid: Option<String>,
    from: Date,
    to: Date,
    probed: Date,
) {
    // При переименовании вкладки старое имя с тем же gid больше не подходит.
    if let Some(id) = gid.as_deref() {
        known.retain(|name, row| name == &title || row["gid"].as_str() != Some(id));
    }
    known.insert(
        title,
        json!({"gid":gid,"from":from,"to":to,"probed":probed}),
    );
}

#[derive(Deserialize)]
struct Entry {
    gid: Option<String>,
    from: Date,
    to: Date,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Pick {
    Covering,
    Nearest,
    Following,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Query {
    Daily(crate::timer::Plan),
    Watch(watch::Request),
    Watched {
        directory: std::path::PathBuf,
        retry: Map<String, u64>,
    },
    Candidates {
        day: Date,
        titles: Vec<(String, bool)>,
    },
    Remember {
        title: String,
        gid: Option<String>,
        from: Date,
        to: Date,
        probed: Date,
    },
    Shorten {
        day: Date,
        probed: Date,
        sheets: Vec<Sheet>,
        places: Map<Date, Option<String>>,
    },
    Pick {
        day: Date,
        which: Pick,
        until: Option<Date>,
    },
    Window {
        start: Date,
        until: Date,
        deep: bool,
        #[serde(default)]
        recent_miss: bool,
        #[serde(default)]
        lost: Vec<Sheet>,
        missing: Option<Date>,
    },
    Misses {
        entries: Map<String, Value>,
        now: DateTime<Utc>,
        add: Option<Date>,
    },
}

#[derive(Deserialize)]
pub(crate) struct Request {
    #[serde(default)]
    known: Known,
    #[serde(flatten)]
    query: Query,
}

fn candidate(name: &str, hidden: bool) -> bool {
    !hidden
        && re!(r"(?i)расписан|график").is_match(name)
        && !re!(r"(?i)индивидуальн|преподавател|аудитор|экз").is_match(name)
}

pub(crate) fn candidates(day: Date, titles: &[(String, bool)]) -> Vec<usize> {
    let mut ranked = Vec::new();
    for (i, (name, hidden)) in titles.iter().enumerate() {
        if !candidate(name, *hidden) {
            continue;
        }
        // Даты в названии неточны и влияют только на порядок чтения.
        let distance = re!(r"[0-9]{1,2}")
            .find_iter(name)
            .filter_map(|m| m.as_str().parse::<u32>().ok())
            .filter(|n| (1..=31).contains(n))
            .map(|n| day.day().abs_diff(n))
            .min()
            .unwrap_or(99);
        ranked.push((distance, i));
    }
    ranked.sort_unstable();
    ranked.into_iter().map(|(_, i)| i).collect()
}

pub(crate) struct Index(IndexMap<String, Entry>);

impl Index {
    pub(crate) fn load(known: &Known) -> Self {
        // Ошибка в одной сохранённой подсказке не мешает использовать остальные.
        Self(
            known
                .iter()
                .filter_map(|(title, data)| {
                    let row = Entry::deserialize(data).ok()?;
                    (row.from <= row.to).then(|| (title.clone(), row))
                })
                .collect(),
        )
    }

    fn pick(&self, day: Date, which: Pick, until: Option<Date>) -> Option<Sheet> {
        self.0
            .iter()
            .filter_map(|(name, row)| {
                let priority = match which {
                    Pick::Covering if row.from <= day && day <= row.to => (false, 0),
                    Pick::Nearest => distance(day, row.from, row.to),
                    Pick::Following if day < row.from && until.is_none_or(|d| row.from <= d) => {
                        (false, (row.from - day).num_days())
                    }
                    _ => return None,
                };
                Some((priority, name, row))
            })
            .min_by_key(|(priority, ..)| *priority)
            .map(|(_, name, row)| (name.clone(), row.gid.clone()))
    }

    pub(crate) fn extend(
        &self,
        mut selected: Vec<Sheet>,
        until: Date,
        mut next: Option<Sheet>,
        deep: bool,
    ) -> (Vec<Sheet>, Option<Date>) {
        fn id((title, gid): &Sheet) -> &str {
            gid.as_deref().filter(|s| !s.is_empty()).unwrap_or(title)
        }
        while let Some(current) = selected.last() {
            let following = if let Some(found) = next.take() {
                found
            } else {
                let Some(row) = self.0.get(&current.0) else {
                    break;
                };
                if row.to >= until {
                    break;
                }
                if let Some(sheet) = self.pick(row.to, Pick::Following, Some(until)) {
                    sheet
                } else if deep && let Some(day) = row.to.succ_opt() {
                    // При общей граничной дате второй лист уже начался.
                    let Some(sheet) = self.pick(day, Pick::Covering, None) else {
                        return (selected, Some(day));
                    };
                    sheet
                } else {
                    break;
                }
            };
            if let Some(pos) = selected
                .iter()
                .position(|sheet| sheet.0 == following.0 || id(sheet) == id(&following))
            {
                // Вкладку могли переименовать или пересоздать под прежним именем.
                if pos + 1 == selected.len() || selected[pos].0 == following.0 {
                    selected[pos] = following;
                }
                break;
            }
            if self.0.get(&following.0).is_some_and(|row| row.from > until) {
                break;
            }
            selected.push(following);
        }
        (selected, None)
    }

    fn plan(
        &self,
        start: Date,
        until: Date,
        deep: bool,
        recent_miss: bool,
        repair: Option<Date>,
    ) -> (Vec<Sheet>, Option<Date>) {
        let first = match self.pick(start, Pick::Covering, None) {
            Some(sheet) => sheet,
            None if !deep && recent_miss => match self.pick(start, Pick::Nearest, None) {
                Some(sheet) => sheet,
                None => return (vec![], None),
            },
            None => return (vec![], Some(start)),
        };
        // Сначала ищем замену пропавшей неделе, потом добавляем дальние листы.
        if let Some(day) = repair.filter(|d| start < *d && *d <= until)
            && self.pick(day, Pick::Covering, None).is_none()
        {
            let (prefix, _) = self.extend(vec![first], day.pred_opt().unwrap(), None, false);
            return (prefix, Some(day));
        }
        self.extend(vec![first], until, None, deep)
    }
}

pub(crate) fn nearest(known: &Known, day: Date) -> Option<Sheet> {
    Index::load(known).pick(day, Pick::Nearest, None)
}

pub(crate) fn distance(day: Date, first: Date, last: Date) -> (bool, i64) {
    // Между субботой и понедельником выбираем будущую неделю.
    if day > last {
        (true, (day - last).num_days())
    } else {
        (false, (first - day).num_days().max(0))
    }
}

pub(crate) fn query(value: Value) -> Value {
    run(serde_json::from_value(value).expect("внутренний запрос к книге"))["Ok"].take()
}

pub(crate) fn run(request: Request) -> Value {
    let mut known = request.known;
    let result = match request.query {
        Query::Daily(timer) => json!(timer.runs()),
        Query::Watch(req) => req.run(),
        Query::Watched { directory, retry } => watch::accepted(&directory, retry),
        Query::Candidates { day, titles } => json!(candidates(day, &titles)),
        Query::Remember {
            title,
            gid,
            from,
            to,
            probed,
        } => {
            remember(&mut known, title, gid, from, to, probed);
            json!(known)
        }
        Query::Shorten {
            day,
            probed,
            sheets,
            places,
        } => {
            // После переноса недели прежняя граница мешает найти новый лист.
            // Меняем только проверенные вкладки, сохраняя подсказки для остальных.
            for (title, gid) in sheets {
                let Some(row) = known.get(&title) else {
                    continue;
                };
                if row["gid"].as_str() != gid.as_deref()
                    || row["to"]
                        .as_str()
                        .and_then(|s| s.parse::<Date>().ok())
                        .is_none_or(|last| last < day)
                {
                    continue;
                }
                let mut dates = places
                    .iter()
                    .filter(|(_, id)| **id == gid)
                    .map(|(date, _)| *date);
                if let Some(first) = dates.next() {
                    let last = dates.next_back().unwrap_or(first);
                    if last < day {
                        remember(&mut known, title, gid, first, last, probed);
                    }
                }
            }
            json!(known)
        }
        Query::Pick { day, which, until } => json!(Index::load(&known).pick(day, which, until)),
        Query::Window {
            start,
            until,
            deep,
            recent_miss,
            lost,
            missing,
        } => {
            let mut repair = missing;
            for (title, gid) in lost {
                if let Some(entry) = known.get(&title)
                    && entry["gid"].as_str() == gid.as_deref()
                {
                    if repair.is_none() {
                        repair = entry["from"].as_str().and_then(|d| d.parse().ok());
                    }
                    known.shift_remove(&title);
                }
            }
            let (selected, search) =
                Index::load(&known).plan(start, until, deep, recent_miss, repair);
            json!({"selected":selected, "search":search, "known":known})
        }
        Query::Misses {
            mut entries,
            now,
            add,
        } => {
            entries.retain(|day, stamp| {
                day.parse::<Date>().is_ok()
                    && stamp
                        .as_str()
                        .and_then(|s| s.parse::<DateTime<Utc>>().ok())
                        .is_some_and(|at| {
                            (Duration::zero()..Duration::hours(2)).contains(&(now - at))
                        })
            });
            if let Some(day) = add {
                entries.insert(day.to_string(), json!(now.to_rfc3339()));
            }
            json!(entries)
        }
    };
    json!({"Ok":result})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn equal_distance_preserves_the_order_in_the_book() {
        let day = Date::from_ymd_opt(2027, 1, 11).unwrap();
        let titles = [
            ("График 12".into(), false),
            ("Расписание групп 10".into(), false),
            ("Расписание групп 11".into(), true),
            ("расписание ГРУПП 11".into(), false),
        ];
        assert_eq!(candidates(day, &titles), [3, 0, 1]);
    }

    #[test]
    fn moved_week_preserves_later_hints_and_ignores_outdated_errors() {
        let mut request = json!({
            "known": {
                "A": {"gid":"1","from":"2027-01-11","to":"2027-01-16"},
                "B": {"gid":"2","from":"2027-01-18","to":"2027-01-23"},
                "C": {"gid":"3","from":"2027-01-25","to":"2027-01-30"}
            },
            "window": {"start":"2027-01-11","until":"2027-01-30","deep":true,"lost":[["B","2"]]}
        });
        let plan = run(serde_json::from_value(request.clone()).unwrap());
        assert_eq!(plan["Ok"]["search"], "2027-01-18");
        assert_eq!(plan["Ok"]["selected"], json!([["A", "1"]]));
        assert_eq!(plan["Ok"]["known"]["C"]["gid"], "3");
        assert!(plan["Ok"]["known"].get("B").is_none());

        request["known"]["B"]["gid"] = json!("4");
        let plan = run(serde_json::from_value(request).unwrap());
        assert_eq!(plan["Ok"]["search"], Value::Null);
        assert_eq!(
            plan["Ok"]["selected"],
            json!([["A", "1"], ["B", "4"], ["C", "3"]])
        );
    }

    #[test]
    fn renamed_sheet_and_duplicate_gid_do_not_extend_the_window_twice() {
        let response = run(serde_json::from_value(json!({
            "known": {
                "A": {"gid":"1","from":"2026-12-21","to":"2026-12-26"},
                "B": {"gid":"2","from":"2027-01-11","to":"2027-01-16"},
                "C": {"gid":"1","from":"2027-01-18","to":"2027-01-23"}
            },
            "window": {"start":"2026-12-21","until":"2027-01-23","deep":true}
        }))
        .unwrap());
        assert_eq!(response["Ok"]["selected"], json!([["A", "1"], ["B", "2"]]));
        assert_eq!(response["Ok"]["search"], Value::Null);
    }
}
