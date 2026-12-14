use crate::{Date, cell, input, re};
use serde::Serialize;

#[derive(Serialize)]
pub struct Pair {
    teacher: String,
    day: Date,
    number: u32,
    subject: String,
    room: String,
    group: String,
}

pub fn parse(text: &str) -> Result<Vec<Pair>, String> {
    let rows = input::read_csv(text).map_err(|error| error.message)?;
    let (head, teacher_col) = rows
        .iter()
        .enumerate()
        .find_map(|(i, row)| {
            row.windows(2)
                .position(|cells| cells[0].trim() == "Преподаватель" && cells[1].trim() == "Пара")
                .map(|col| (i, col))
        })
        .ok_or("лист преподавателей: нет заголовка")?;
    let mut dates = Vec::new();
    for (col, value) in rows[head].iter().enumerate() {
        if let Some(parts) = re!(r"^(\d{2})\.(\d{2})\.(\d{4})").captures(value.trim()) {
            let year = input::decimal(&parts[3]).ok_or("неверный год")? as i32;
            let day = Date::from_ymd_opt(
                year,
                input::decimal(&parts[2]).unwrap_or(0),
                input::decimal(&parts[1]).unwrap_or(0),
            )
            .filter(|_| year > 0)
            .ok_or("неверная дата")?;
            dates.push((col, day));
        }
    }
    if dates.is_empty() {
        return Err("в заголовке нет дат".into());
    }
    let clean = |s: &str| s.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut teacher = String::new();
    let mut pairs = Vec::new();
    for (i, row) in rows.iter().enumerate().skip(head + 1) {
        let name = clean(cell(row, teacher_col));
        if !name.is_empty() {
            teacher = name;
        }
        let number = cell(row, teacher_col + 1).trim();
        if teacher.is_empty() || number.is_empty() {
            continue;
        }
        if !number.is_ascii() {
            return Err("номер требует сверки".into());
        }
        if !number.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let number = input::decimal(number).ok_or("слишком большой номер")?;
        for &(col, day) in &dates {
            let subject = clean(cell(row, col));
            if !subject.is_empty() {
                pairs.push(Pair {
                    teacher: teacher.clone(),
                    day,
                    number,
                    subject,
                    room: clean(cell(row, col + 3)),
                    group: rows
                        .get(i + 1)
                        .map_or_else(String::new, |r| clean(cell(r, col))),
                });
            }
        }
    }
    Ok(pairs)
}
