use crate::*;
use chrono::Datelike;

// Пустая строка CSV тоже занимает строку в Sheets. Перенос внутри кавычек — часть ячейки.
pub fn read_csv(s: &str) -> Result<Vec<Row>, Failure> {
    let csv_error = |message: &str| Failure {
        kind: "Error",
        message: message.to_owned(),
        starts: None,
    };
    let mut field_len = 0;
    let mut rows = vec![];
    let mut row = vec![];
    let mut field = String::new();
    let mut quoted = false;
    let mut started = false;
    let mut chars = s.trim_start_matches('\u{feff}').chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '"' if quoted => {
                if chars.next_if_eq(&'"').is_some() {
                    field_len += 1;
                    field.push('"')
                } else {
                    quoted = false
                }
            }
            '"' if !started => {
                quoted = true;
                started = true;
            }
            ',' if !quoted => {
                row.push(std::mem::take(&mut field));
                started = false;
                field_len = 0;
            }
            '\n' | '\r' if !quoted => {
                if c == '\r' {
                    while chars.next_if_eq(&'\r').is_some() {}
                    if chars.next_if_eq(&'\n').is_none() && chars.peek().is_some() {
                        return Err(csv_error(
                            "new-line character seen in unquoted field - do you need to open the file with newline=''?",
                        ));
                    }
                }
                if started || !row.is_empty() {
                    row.push(std::mem::take(&mut field));
                }
                rows.push(std::mem::take(&mut row));
                started = false;
                field_len = 0;
            }
            _ => {
                field_len += 1;
                field.push(c);
                started = true;
            }
        }
        if field_len > 131_072 {
            return Err(csv_error("field larger than field limit (131072)"));
        }
    }
    if started || !row.is_empty() {
        row.push(field);
        rows.push(row);
    }
    Ok(rows)
}

pub fn collapse(rows: Vec<Row>, min: usize) -> (Vec<Row>, Vec<usize>) {
    for (i, row) in rows.iter().enumerate() {
        if row
            .iter()
            .filter(|v| v.trim().starts_with("Дисциплина Преподаватель "))
            .count()
            >= min
        {
            break;
        }
        if row.iter().filter(|v| v.trim() == "Дисциплина").count() < min
            || rows
                .get(i + 1)
                .is_none_or(|r| r.iter().filter(|v| v.trim() == "Преподаватель").count() < min)
        {
            continue;
        }
        let head = &rows[..(i + 3).min(rows.len())];
        let width = head.iter().map(Vec::len).max().unwrap_or(0);
        let merged = (0..width)
            .map(|c| {
                head.iter()
                    .map(|r| cell(r, c).trim())
                    .filter(|v| !v.is_empty())
                    .collect::<Vec<_>>()
                    .join(" ")
            })
            .collect();
        let mut out = vec![merged];
        let mut nums = vec![i + 3];
        for (k, r) in rows.into_iter().enumerate().skip(i + 3) {
            if r.iter().any(|c| !c.trim().is_empty()) {
                out.push(r);
                nums.push(k + 1);
            }
        }
        return (out, nums);
    }
    let numbers = (1..=rows.len()).collect();
    (rows, numbers)
}

// Разбор CSV в Python принимает все десятичные цифры Unicode. В Unicode они
// идут непрерывными десятками от нуля до девяти, иногда несколько десятков подряд.
pub fn decimal(s: &str) -> Option<u32> {
    if s.is_ascii() {
        return s.parse().ok();
    }
    let is_digit = |c: char| re!(r"^\d$").is_match(c.encode_utf8(&mut [0; 4]));
    s.chars().try_fold(0u32, |value, c| {
        if !is_digit(c) {
            return None;
        }
        let mut start = u32::from(c);
        while let Some(previous) = start
            .checked_sub(1)
            .and_then(char::from_u32)
            .filter(|p| is_digit(*p))
        {
            start = u32::from(previous);
        }
        value
            .checked_mul(10)?
            .checked_add((u32::from(c) - start) % 10)
    })
}

pub fn date(s: &str) -> Result<Option<Date>, String> {
    const DAYS: [&str; 7] = [
        "понедельник",
        "вторник",
        "среда",
        "четверг",
        "пятница",
        "суббота",
        "воскресенье",
    ];
    let Some(c) = re!(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})").captures(s) else {
        return Ok(None);
    };
    let year = decimal(&c[3]).unwrap_or(0) as i32;
    let Some(d) = Date::from_ymd_opt(
        if year < 100 { year + 2000 } else { year },
        decimal(&c[2]).unwrap_or(0),
        decimal(&c[1]).unwrap_or(0),
    ) else {
        return Ok(None);
    };
    let m = c.get(0).unwrap();
    let expected = DAYS[d.weekday().num_days_from_monday() as usize];
    let weekday = s[..m.start()]
        .split_whitespace()
        .chain(s[m.end()..].split_whitespace())
        .map(|w| w.trim_matches([' ', ',', '.', ';']).to_lowercase())
        .find(|w| DAYS.contains(&w.as_str()));
    if let Some(w) = weekday
        && w != expected
    {
        return Err(format!(
            "дата {} помечена как {w}, а это {expected}",
            d.format("%d.%m.%Y")
        ));
    }
    Ok(Some(d))
}
