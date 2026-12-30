mod dates;
use crate::{Date, IndexMap, Row, cell, input, re};
use dates::{anchor, last_day, months, slots};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Source {
    Sheet {
        text: String,
        today: Date,
    },
    Slots {
        dates: String,
        time: String,
        today: Date,
    },
    Anchor {
        title: String,
        today: Date,
    },
    Months(String),
}

#[derive(Serialize)]
struct Slot {
    start: Date,
    end: Date,
    time: String,
}

#[derive(Serialize)]
struct Retake {
    teacher: String,
    dates: String,
    time: String,
    room: String,
    slots: Vec<Slot>,
    commission: bool,
}

#[derive(Serialize)]
struct Redirect {
    to: String,
    teachers: Vec<String>,
}

#[derive(Serialize)]
struct Schedule {
    title: String,
    rows: Vec<Retake>,
    redirects: Vec<Redirect>,
    last: Option<Date>,
}

fn clean(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn title_in(rows: &[Row]) -> Option<String> {
    rows.iter()
        .flatten()
        .find(|c| re!(r"(?i)пересдач|задолженност").is_match(c))
        .map(|c| clean(c))
}

fn teachers(rows: &[Row], today: Date) -> Result<Schedule, String> {
    let head = rows.iter().enumerate().find_map(|(i, row)| {
        let find = |pattern: &regex::Regex| row.iter().position(|v| pattern.is_match(v));
        Some((
            i,
            find(re!(r"(?i)фио|преподавател"))?,
            find(re!(r"(?i)дата"))?,
            find(re!(r"(?i)время"))?,
            find(re!(r"(?i)кабинет|ауд"))?,
        ))
    });
    let (start, who, day, when, where_) = head
        .ok_or("лист пересдач: не нашёл заголовка «ФИО преподавателя / Дата / Время / Кабинет»")?;
    let title = title_in(&rows[..start]).unwrap_or_else(|| "Пересдачи".into());
    let base = anchor(&title, today);
    let mut list = Vec::new();
    let mut rest = rows[start + 1..].iter();
    for row in &mut rest {
        let teacher = clean(cell(row, who));
        if teacher.is_empty() {
            if row.iter().any(|v| re!(r"(?i)обращаться").is_match(v)) {
                break;
            }
            continue;
        }
        if re!(r"(?i)^обращаться\b").is_match(&teacher)
            && [day, when, where_]
                .iter()
                .all(|&i| cell(row, i).trim().is_empty())
        {
            break;
        }
        let dates = clean(cell(row, day));
        let time = clean(cell(row, when));
        list.push(Retake {
            teacher: teacher.trim_end_matches(',').to_owned(),
            slots: slots(&dates, &time, base),
            dates,
            time,
            room: clean(cell(row, where_)),
            commission: false,
        });
    }
    let mut redirects = Vec::new();
    for row in rest {
        let to = clean(cell(row, who));
        if !to.is_empty() {
            redirects.push(Redirect {
                to,
                teachers: vec![],
            });
        }
        if let Some(last) = redirects.last_mut() {
            last.teachers.extend(
                cell(row, day)
                    .split(',')
                    .map(clean)
                    .filter(|s| !s.is_empty()),
            );
        }
    }
    redirects.retain(|r| !r.teachers.is_empty());
    let last = last_day(&title, &list, base);
    Ok(Schedule {
        title,
        rows: list,
        redirects,
        last,
    })
}

fn session_values(value: &str, count: usize, unknown: &str) -> Vec<String> {
    // Пустая строка внутри ячейки удерживает кабинет у нужной даты.
    let mut lines: Vec<_> = value.split('\n').map(clean).collect();
    if lines.len() >= count && lines[count..].iter().all(String::is_empty) {
        lines.truncate(count);
        lines
    } else if lines.len() == 1 {
        vec![lines.pop().unwrap(); count]
    } else {
        vec![unknown.into(); count]
    }
}

const COMMISSION: &str = "наименование комиссии";

fn commissions(rows: &[Row], title: String, today: Date) -> Result<Schedule, String> {
    let base = anchor(&title, today);
    let head: Vec<_> = rows[0].iter().map(|s| clean(s).to_lowercase()).collect();
    let fail = "лист пересдач: не прочитан заголовок графика комиссий";
    let column = |name: &str| head.iter().position(|v| v == name).ok_or(fail);
    let number = column("№ п/п")?;
    let members = head
        .iter()
        .position(|v| v.starts_with(COMMISSION))
        .ok_or(fail)?;
    let day = column("дата заседания")?;
    let time = column("время заседания")?;
    let room = column("кабинет")?;
    let address = column("адрес")?;
    let mut section = String::new();
    let mut list = Vec::new();
    for row in &rows[1..] {
        let entry = clean(cell(row, number));
        if entry.is_empty() {
            continue;
        }
        if !re!(r"^\d+$").is_match(&entry) {
            section = entry;
            continue;
        }
        if members >= row.len() || cell(row, day).trim().is_empty() {
            continue;
        }
        let mut location = clean(cell(row, address));
        if location.is_empty() && address > room + 1 {
            location = clean(cell(row, address - 1))
        }
        let staff = cell(row, members)
            .split(['\r', '\n'])
            .map(|s| s.trim_matches([' ', ',']))
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()
            .join(", ");
        let name = if section.is_empty() {
            staff
        } else if staff.is_empty() {
            section.clone()
        } else {
            format!("{section} — {staff}")
        };
        let dates: Vec<_> = cell(row, day).split('\n').map(clean).collect();
        let times = session_values(
            cell(row, time),
            dates.len(),
            "Время уточните в таблице колледжа",
        );
        let rooms = session_values(cell(row, room), dates.len(), "");
        let mut places: IndexMap<String, Vec<(String, String)>> = IndexMap::new();
        for ((date, when), cabinet) in dates.into_iter().zip(times).zip(rooms) {
            if date.is_empty() {
                continue;
            }
            let place = if location.is_empty() {
                cabinet
            } else {
                let label = if cabinet.is_empty() { "—" } else { &cabinet };
                format!("{label} · {location}")
            };
            places.entry(place).or_default().push((date, when));
        }
        for (room, sessions) in places {
            let dates = sessions
                .iter()
                .map(|(d, _)| d.as_str())
                .collect::<Vec<_>>()
                .join("; ");
            let time = sessions
                .iter()
                .map(|(_, t)| t.as_str())
                .collect::<Vec<_>>()
                .join("; ");
            let mut parsed: Vec<_> = sessions
                .iter()
                .flat_map(|(d, t)| slots(d, t, base))
                .collect();
            if parsed.len() != sessions.len() {
                parsed.clear()
            }
            list.push(Retake {
                teacher: name.clone(),
                dates,
                time,
                room,
                slots: parsed,
                commission: true,
            });
        }
    }
    let last = last_day(&title, &list, base);
    Ok(Schedule {
        title,
        rows: list,
        redirects: vec![],
        last,
    })
}

fn sheet(text: &str, today: Date) -> Result<Schedule, String> {
    let rows = input::read_csv(text).map_err(|e| e.message)?;
    let Some(i) = rows.iter().position(|r| {
        r.iter()
            .any(|c| clean(c).to_lowercase().starts_with(COMMISSION))
    }) else {
        return teachers(&rows, today);
    };
    let top = rows[..i]
        .iter()
        .rposition(|r| {
            r.iter()
                .any(|c| clean(c).to_lowercase().contains("комиссионные пересдачи"))
        })
        .unwrap_or(i);
    let title = title_in(&rows[top..=top]).unwrap_or_else(|| "Комиссионные пересдачи".into());
    let board = commissions(&rows[i..], title, today)?;
    let Ok(mut general) = teachers(&rows[..top], today) else {
        return Ok(board);
    };
    let active = |s: &Schedule| !s.rows.is_empty() && s.last.is_none_or(|d| d >= today);
    if !active(&general) {
        return Ok(board);
    }
    if active(&board) {
        general.title = "Пересдачи".into();
        general.rows.extend(board.rows);
        general.last = general.last.zip(board.last).map(|(a, b)| a.max(b));
    }
    Ok(general)
}

pub(crate) fn payload(
    source: Option<(&str, &str)>,
    today: Date,
    snapshot: Option<&crate::Snapshot>,
) -> Result<Value, String> {
    let empty = || json!({"title":null,"sheet":null,"rows":[],"redirects":[]});
    let Some((name, text)) = source else {
        return Ok(empty());
    };
    let parsed = sheet(text, today)?;
    if (parsed.rows.is_empty() && parsed.redirects.is_empty())
        || parsed.last.is_some_and(|last| last < today)
    {
        return Ok(empty());
    }
    let index = snapshot
        .map(crate::api_schedule::teachers::Index::new)
        .unwrap_or_default();
    let rows: Vec<_> = parsed
        .rows
        .iter()
        .map(|r| {
            let (id, subjects) = if r.commission {
                (None, Vec::new())
            } else {
                index.retake(&r.teacher)
            };
            let slots: Vec<_> = r
                .slots
                .iter()
                .map(|s| json!({"from":s.start,"to":s.end,"time":s.time}))
                .collect();
            json!({"teacher":r.teacher,"dates":r.dates,"time":r.time,"room":r.room,
            "slots":slots,"teacher_id":id,"subjects":subjects})
        })
        .collect();
    let redirects: Vec<_> = parsed
        .redirects
        .iter()
        .map(|r| {
            let ids: Vec<_> = r.teachers.iter().map(|name| index.retake(name).0).collect();
            json!({"to":r.to,"teachers":r.teachers,"to_id":index.retake(&r.to).0,"teacher_ids":ids})
        })
        .collect();
    Ok(json!({"title":parsed.title,"sheet":name,"rows":rows,"redirects":redirects}))
}

pub(crate) fn parse(source: Source) -> Result<Value, String> {
    Ok(match source {
        Source::Sheet { text, today } => json!(sheet(&text, today)?),
        Source::Slots { dates, time, today } => json!(slots(&dates, &time, today)),
        Source::Anchor { title, today } => json!(anchor(&title, today)),
        Source::Months(title) => json!(months(&title)),
    })
}

#[test]
fn commissions_use_the_year_in_the_heading() {
    let text = "Комиссионные пересдачи декабрь 2025 – январь 2026\n№ п/п,Наименование комиссии,Дата заседания,Время заседания,Кабинет,Адрес\n1,Факел Ф.Ф.,\"25.12\n14.01\",12.00,403,Корпус Т";
    let day = "2027-01-11".parse().unwrap();
    let parsed = sheet(text, day).unwrap();
    assert_eq!(parsed.last.unwrap().to_string(), "2026-01-14");
    assert_eq!(parsed.rows[0].slots[0].start.to_string(), "2025-12-25");
    assert_eq!(
        payload(Some(("Пересдачи", text)), day, None).unwrap(),
        payload(None, day, None).unwrap()
    );
}

#[test]
fn empty_retake_table_and_redirect_heading_in_teacher_column() {
    let header = "Пересдачи январь 2027\nФИО,Дата,Время,Кабинет";
    let day = "2027-01-11".parse().unwrap();
    assert_eq!(
        payload(Some(("Пересдачи", header)), day, None).unwrap(),
        payload(None, day, None).unwrap()
    );
    let text = format!(
        "{header}\nРомб Р.Р.,обращаться к куратору,,\nОбращаться к преподавателям,,,\nФакел Ф.Ф.,Луч Л.Л.,,"
    );
    let data = payload(Some(("Пересдачи", &text)), day, None).unwrap();
    assert_eq!(data["rows"].as_array().unwrap().len(), 1);
    assert_eq!(data["redirects"][0]["to"], "Факел Ф.Ф.");
    assert_eq!(data["redirects"][0]["teachers"], json!(["Луч Л.Л."]));
}
