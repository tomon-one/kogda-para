use super::*;
use crate::Set;
use crate::calendar::MONTHS;
use chrono::Datelike;

pub(super) fn months(title: &str) -> Vec<(i32, u32)> {
    let title = title.to_lowercase();
    let years: Vec<_> = re!(r"\b20[0-9]{2}\b")
        .find_iter(&title)
        .map(|m| (m.start(), m.as_str().parse::<i32>().unwrap()))
        .collect();
    let Some(&(_, last)) = years.last() else {
        return vec![];
    };
    let mut found = Vec::new();
    for word in re!(r"[а-яё]+").find_iter(&title) {
        let w = word.as_str();
        let month = if w == "мая" {
            Some(5)
        } else {
            MONTHS
                .iter()
                .position(|stem| w.starts_with(stem) && (*stem != "май" || w == "май"))
                .map(|i| i as u32 + 1)
        };
        if let Some(month) = month {
            let at = years.partition_point(|(pos, _)| *pos <= word.start());
            let year = years.get(at).map_or(last, |&(_, year)| year);
            found.push((year, month, at));
        }
    }
    let school_years: Set<i32> = re!(r"\b(20[0-9]{2})\s*[-–—/]\s*(?:20)?([0-9]{2})\b")
        .captures_iter(&title)
        .filter_map(|m| {
            let year = m[1].parse::<i32>().ok()?;
            ((year + 1) % 100 == m[2].parse::<i32>().ok()?).then_some(year)
        })
        .collect();
    // «декабрь – январь 2027» и «декабрь 2026 – январь» пересекают одну границу.
    for i in (1..found.len()).rev() {
        let (y, m, at) = found[i - 1];
        if y == found[i].0 && m > found[i].1 {
            if school_years.contains(&y) || at < found[i].2 {
                found[i].0 += 1
            } else {
                found[i - 1].0 -= 1
            }
        }
    }
    found.into_iter().map(|(y, m, _)| (y, m)).collect()
}

pub(super) fn anchor(title: &str, today: Date) -> Date {
    if let Some((y, m)) = months(title).into_iter().min() {
        return Date::from_ymd_opt(y, m, 15).unwrap();
    }
    if let Some(c) = re!(r"\b(20[0-9]{2})\s*[-–/]\s*(?:20)?([0-9]{2})\b").captures(title) {
        let y = c[1].parse::<i32>().unwrap() + 1;
        if y % 100 == c[2].parse::<i32>().unwrap() {
            return Date::from_ymd_opt(y, 1, 1).unwrap();
        }
    }
    re!(r"\b20[0-9]{2}\b")
        .find(title)
        .and_then(|m| Date::from_ymd_opt(m.as_str().parse().ok()?, 7, 1))
        .unwrap_or(today)
}

fn day(d: &str, m: &str, year: Option<regex::Match<'_>>, today: Date) -> Option<Date> {
    let (d, m) = (d.parse().ok()?, m.parse().ok()?);
    if let Some(year) = year {
        let y = year.as_str().parse::<i32>().ok()? + if year.len() == 2 { 2000 } else { 0 };
        return (y > 0).then(|| Date::from_ymd_opt(y, m, d)).flatten();
    }
    (today.year() - 1..=today.year() + 1)
        .filter(|y| (1..=9999).contains(y))
        .filter_map(|y| Date::from_ymd_opt(y, m, d))
        .min_by_key(|dt| (*dt - today).num_days().abs())
}

fn span(part: &str, today: Date) -> Option<(Date, Date)> {
    let c = re!(
        r"^([0-9]{1,2})(?:\.?\s*[-–]\s*([0-9]{1,2}))?\.([0-9]{1,2})(?:\.([0-9]{4}|[0-9]{2}))?\.?$"
    )
    .captures(part)?;
    let first = day(&c[1], &c[3], c.get(4), today)?;
    let last = match c.get(2) {
        Some(end) => first.with_day(end.as_str().parse().ok()?)?,
        None => first,
    };
    (last >= first).then_some((first, last))
}

fn clock(text: &str) -> String {
    let Some(c) = re!(r"^([0-9]{1,2})[.:]([0-9]{2})(?:\s*[-–]\s*([0-9]{1,2})[.:]([0-9]{2}))?$")
        .captures(text)
    else {
        return text.into();
    };
    let mut out = format!("{}:{}", &c[1].parse::<u8>().unwrap(), &c[2]);
    if let Some(h) = c.get(3) {
        out.push_str(&format!("–{}:{}", h.as_str().parse::<u8>().unwrap(), &c[4]));
    }
    out
}

pub(super) fn slots(dates: &str, time: &str, today: Date) -> Vec<Slot> {
    const LIMIT: usize = 40;
    let dates: Vec<_> = dates
        .split(';')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .take(LIMIT + 1)
        .collect();
    let times: Vec<_> = time
        .split(';')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .take(LIMIT + 1)
        .map(clock)
        .collect();
    if dates.len() > LIMIT || times.len() > LIMIT {
        return vec![];
    }
    let shared = times.join(", ");
    // Не показываем разобранную часть списка, если одна из дат непонятна.
    dates
        .iter()
        .enumerate()
        .map(|(i, date)| {
            let (start, end) = span(date, today)?;
            let time = if dates.len() == times.len() {
                &times[i]
            } else {
                &shared
            };
            Some(Slot {
                start,
                end,
                time: time.clone(),
            })
        })
        .collect::<Option<_>>()
        .unwrap_or_default()
}

pub(super) fn last_day(title: &str, rows: &[Retake], anchor: Date) -> Option<Date> {
    let month_end = months(title)
        .into_iter()
        .max()
        .and_then(|(y, m)| Date::from_ymd_opt(y + i32::from(m == 12), m % 12 + 1, 1)?.pred_opt());
    let mut last = None;
    for row in rows {
        let end = row
            .slots
            .iter()
            .map(|s| s.end)
            .max()
            .or_else(|| {
                // «19.10 перенос на 26.10» не разбирается в слоты, но продлевает срок листа.
                re!(r"(?:^|[^\d.])([0-9]{1,2})\.([0-9]{1,2})(?:\.([0-9]{4}|[0-9]{2}))?")
                    .captures_iter(&row.dates)
                    .filter_map(|m| day(&m[1], &m[2], m.get(3), anchor))
                    .max()
            })
            .or(month_end)?;
        last = last.max(Some(end));
    }
    last
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn winter_dates_and_invalid_range() {
        let today = "2026-12-27".parse().unwrap();
        for title in [
            "декабрь – январь 2027",
            "декабрь 2026 – январь",
            "декабрь – январь 2026/27",
        ] {
            assert_eq!(months(title), [(2026, 12), (2027, 1)]);
        }
        let days = slots("28.12; 11.01", "9.00; 10:00", today);
        assert_eq!(days[1].start.to_string(), "2027-01-11");
        assert_eq!(days[1].time, "10:00");
        assert!(slots("28.12; 31.02", "", today).is_empty());
    }
}
