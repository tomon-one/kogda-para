use crate::{ByGroup, Date, Days, Map, Row, Set, cell, input, re};
use chrono::Datelike;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Source {
    Sheet {
        text: String,
        known: Set<String>,
        today: Date,
    },
    Weeks {
        rows: Vec<Row>,
        today: Date,
    },
    Expand {
        name: String,
        known: Set<String>,
    },
}

#[derive(Serialize)]
struct Week {
    number: u32,
    start: Date,
    end: Date,
}

pub(crate) const MONTHS: [&str; 12] = [
    "январ",
    "феврал",
    "март",
    "апрел",
    "май",
    "июн",
    "июл",
    "август",
    "сентябр",
    "октябр",
    "ноябр",
    "декабр",
];

fn columns(rows: &[Row], today: Date) -> Result<Vec<(usize, Week)>, String> {
    let mut months = Map::new();
    let mut numbers = Map::new();
    let mut ranges = Vec::new();
    for row in rows.iter().take(8) {
        for (i, c) in row.iter().enumerate() {
            let text = c.trim().to_lowercase();
            if let Some(m) = MONTHS.iter().position(|m| text.starts_with(m)) {
                months.insert(i, m as u32 + 1);
            } else if i > 0 && re!(r"^[0-9]{1,2}$").is_match(&text) {
                numbers.insert(i, text.parse::<u32>().unwrap());
            } else if let Some(c) = re!(r"^([0-9]{1,2})\s*-\s*([0-9]{1,2})$").captures(&text) {
                ranges.push((
                    i,
                    c[1].parse::<u32>().unwrap(),
                    c[2].parse::<u32>().unwrap(),
                ));
            }
        }
    }
    let academic = today.year() - i32::from(today.month() < 8);
    let mut result = Vec::new();
    for (col, first, last) in ranges {
        // У переходящей недели заголовок относится к месяцу её окончания.
        let Some((_, &month)) = months.range(..=col).next_back() else {
            continue;
        };
        let year = academic + i32::from(month < 9);
        let end = Date::from_ymd_opt(year, month, last).ok_or("неверный конец недели")?;
        let start = if first <= last {
            end.with_day(first)
        } else {
            end.with_day(1)
                .and_then(|d| d.pred_opt())
                .and_then(|d| d.with_day(first.min(d.day())))
        }
        .ok_or("неверное начало недели")?;
        result.push((
            col,
            Week {
                number: numbers.get(&col).copied().unwrap_or_default(),
                start,
                end,
            },
        ));
    }
    Ok(result)
}

fn expand<'a>(name: &str, known: &'a Set<String>) -> Vec<&'a str> {
    let name = name.trim();
    if !re!(r"\d").is_match(name) {
        return vec![];
    }
    if let Some(key) = known.get(name) {
        return vec![key];
    }
    let Some(c) = re!(r"^(.+-\d+/)(\d+)-(\d+)$").captures(name) else {
        return vec![];
    };
    let (Ok(first), Ok(last)) = (c[2].parse::<u64>(), c[3].parse::<u64>()) else {
        return vec![];
    };
    if last.saturating_sub(first) > 20 {
        return vec![];
    }
    (first..=last)
        .filter_map(|n| known.get(&format!("{}{n}", &c[1])).map(String::as_str))
        .collect()
}

fn sheet(text: &str, known: &Set<String>, today: Date) -> Result<Value, String> {
    let rows = input::read_csv(text).map_err(|e| e.message)?;
    let weeks = columns(&rows, today)?;
    let mut schedule: ByGroup<Days<&str>> = ByGroup::new();
    let mut unknown = 0;
    let mut marks = Set::new();
    for row in &rows {
        let name = cell(row, 0).trim();
        if name.is_empty() || weeks.is_empty() {
            continue;
        }
        let groups = expand(name, known);
        if groups.is_empty() {
            let lower = name.to_lowercase();
            if !lower.contains("курс") && !matches!(lower.as_str(), "месяц" | "№ недели" | "дата")
            {
                unknown += 1;
            }
            continue;
        }
        for (col, week) in &weeks {
            let state = match cell(row, *col).trim() {
                "::" => "session",
                "=" => "holidays",
                "УП" | "ПП" => "practice",
                "" | "Дфз" | "Х" | "Δ" | "III" | "*" => continue,
                mark => {
                    if mark.chars().count() <= 8 {
                        marks.insert(mark);
                    }
                    continue;
                }
            };
            for group in &groups {
                let days = schedule.entry((*group).to_owned()).or_default();
                for day in week.start.iter_days().take_while(|d| *d <= week.end) {
                    days.insert(day, state);
                }
            }
        }
    }
    Ok(
        json!({"states":schedule, "missing_weeks":weeks.is_empty(), "unknown":unknown, "marks":marks}),
    )
}

pub(crate) fn parse(input: Source) -> Result<Value, String> {
    match input {
        Source::Sheet { text, known, today } => sheet(&text, &known, today),
        Source::Weeks { rows, today } => Ok(json!(columns(&rows, today)?)),
        Source::Expand { name, known } => Ok(json!(expand(&name, &known))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn new_year_keeps_the_academic_year_and_ignores_unknown_marks() {
        let today = "2027-01-02".parse().unwrap();
        let data = "месяц,декабрь,январь,\nдата,21-27,28-3,4-10\nА-123/1-2,::,ПП,??\nБ-2,=,,";
        let result = sheet(data, &Set::from(["А-123/2".into()]), today).unwrap();
        let group = &result["states"]["А-123/2"];
        assert_eq!(group["2026-12-27"], "session");
        assert_eq!(group["2026-12-28"], "practice");
        assert_eq!(group["2027-01-03"], "practice");
        assert!(group.get("2027-01-04").is_none());
        assert_eq!(result["marks"], json!(["??"]));
        assert_eq!(result["unknown"], 1);
    }
}
