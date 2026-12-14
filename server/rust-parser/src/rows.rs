use crate::cells::{at, has_letter, is_room, online_room};
use crate::*;
pub fn number(s: &str) -> Option<u8> {
    match s.trim().as_bytes() {
        [n @ b'1'..=b'9'] => Some(n - b'0'),
        _ => None,
    }
}
pub fn time_re() -> &'static regex::Regex {
    re!(r"^(\d{1,2})[.:-](\d{2})\s*[-–—]\s*(\d{1,2})[.:-](\d{2})$")
}
pub fn looks_date(s: &str) -> bool {
    re!(r"\d{1,2}\s*[.,/-]\s*\d{1,2}").is_match(s)
}
pub fn teacher(rows: &[Row], i: usize, skip: &Set<usize>) -> Option<usize> {
    let mut first = None;
    for (j, row) in rows.iter().enumerate().skip(i + 1) {
        let s = cell(row, 1).trim();
        if skip.contains(&j) || number(s).is_some() {
            break;
        }
        if time_re().is_match(s) {
            return Some(j);
        }
        first.get_or_insert(j);
    }
    first
}
fn halves(row: &Row, col: usize, t: &[String]) -> bool {
    let l = cell(row, col).trim();
    let r = cell(row, col + 2).trim();
    if is_room(l) {
        return false;
    }
    if r.is_empty() {
        return has_letter(l)
            && is_room(cell(row, col + 1).trim())
            && cell(row, col + 3).trim().is_empty()
            && cell(t, col + 2).trim().is_empty();
    }
    has_letter(r)
        && !is_room(r)
        && (!cell(row, col + 3).trim().is_empty()
            || (has_letter(l) && has_letter(cell(t, col + 2))))
}
pub fn lessons(row: &Row, t: &[String], col: usize, n: u8) -> Vec<Lesson> {
    if halves(row, col, t) {
        let mut out = at(n, cell(row, col), cell(row, col + 1), cell(t, col));
        out.extend(at(
            n,
            cell(row, col + 2),
            cell(row, col + 3),
            cell(t, col + 2),
        ));
        out
    } else {
        at(n, cell(row, col), cell(row, col + 3), cell(t, col))
    }
}
pub fn spill(
    rows: &[Row],
    nums: &[usize],
    groups: &[Group],
    skip: &Set<usize>,
) -> Result<Vec<(usize, usize, usize)>, String> {
    let cols: Set<_> = groups.iter().map(|g| g.column).collect();
    let mut halved = Set::new();
    for (i, row) in rows.iter().enumerate() {
        if skip.contains(&i) || number(cell(row, 1)).is_none() {
            continue;
        }
        let t = teacher(rows, i, skip);
        for &c in &cols {
            if halves(row, c, t.map_or(&[], |j| rows[j].as_slice())) {
                halved.insert((i, c));
                if let Some(j) = t {
                    halved.insert((j, c));
                }
            }
        }
    }
    let mut found = vec![];
    let mut blocks = Set::new();
    for (i, row) in rows.iter().enumerate() {
        if skip.contains(&i) {
            continue;
        }
        for &c in &cols {
            if halved.contains(&(i, c)) {
                continue;
            }
            for offset in [1, 2] {
                let s = cell(row, c + offset).trim();
                if s.is_empty()
                    || s.chars()
                        .filter(|c| c.is_alphanumeric() || *c == '_')
                        .take(2)
                        .count()
                        <= 1
                {
                    continue;
                }
                if (online_room(s).is_some() || is_room(s))
                    && (i.saturating_sub(1)..=(i + 1).min(rows.len() - 1))
                        .all(|j| cell(&rows[j], c).trim().is_empty())
                {
                    continue;
                }
                blocks.insert(c);
                found.push((i, c, c + offset))
            }
        }
    }
    if blocks.len() >= 3 {
        let (i, _, col) = found[0];
        return Err(format!(
            "в {} ячейках пустых колонок блоков есть текст, первая — строке {} листа, колонка {}: похоже на вставку ячеек не на ширину блока",
            found.len(),
            nums[i],
            letters(col)
        ));
    }
    Ok(found)
}
pub fn bells(numbers: &[u8], times: Option<&Map<u8, Vec<&str>>>) -> Option<Map<u8, [String; 2]>> {
    let mut grid = Map::new();
    let mut end = 0;
    for n in numbers {
        let mut spans = Set::new();
        for cell in times?.get(n)? {
            let c = time_re().captures(cell)?;
            let h = input::decimal(&c[1])? as u16;
            let m = input::decimal(&c[2])? as u16;
            let h2 = input::decimal(&c[3])? as u16;
            let m2 = input::decimal(&c[4])? as u16;
            if h > 23 || h2 > 23 || m > 59 || m2 > 59 {
                return None;
            }
            spans.insert((h * 60 + m, h2 * 60 + m2));
        }
        if spans.len() != 1 {
            return None;
        }
        let (a, b) = spans.pop_first()?;
        if a < end || a >= b {
            return None;
        }
        end = b;
        let hm = |v: u16| format!("{:02}:{:02}", v / 60, v % 60);
        grid.insert(*n, [hm(a), hm(b)]);
    }
    (!grid.is_empty()).then_some(grid)
}

#[cfg(test)]
#[test]
fn distinguishes_subgroups_from_shifted_cells() {
    for (row, teacher, expected) in [
        (
            ["Немецкий (Пр)", "55/1", "Английский (Пр)", "467"],
            ["", "", "", ""],
            true,
        ),
        (
            ["", "", "Английский (Пр)", "467"],
            ["", "", "Уэллс Д. Р.", ""],
            true,
        ),
        (
            ["Немецкий (Пр)", "55/1", "Английский (Пр)", ""],
            ["Миллер Д. Х.", "", "Уэллс Д. Р.", ""],
            true,
        ),
        (
            ["Немецкий (Пр)", "55/1", "Английский (Пр)", ""],
            ["Миллер Д. Х.", "", "", ""],
            false,
        ),
        (
            ["", "", "Английский (Пр)", ""],
            ["", "", "Уэллс Д. Р.", ""],
            false,
        ),
        (
            ["Немецкий (Пр)", "", "467", "55"],
            ["Миллер Д. Х.", "", "", ""],
            false,
        ),
        (
            ["467", "", "Английский (Пр)", "55"],
            ["", "", "Уэллс Д. Р.", ""],
            false,
        ),
        (
            ["Немецкий (Пр)", "55/1", "", ""],
            ["Миллер Д. Х.", "", "", ""],
            true,
        ),
        (["Немецкий (Пр)", "55/1", "", ""], ["", "", "", ""], true),
        (
            ["Немецкий (Пр)", "55/1", "", ""],
            ["Миллер Д. Х.", "", "Уэллс Д. Р.", ""],
            false,
        ),
        (
            ["Немецкий (Пр)", "55/1", "", "467"],
            ["Миллер Д. Х.", "", "", ""],
            false,
        ),
        (
            ["Спортзал", "Немецкий (Пр)", "", ""],
            ["", "Миллер Д. Х.", "", ""],
            false,
        ),
        (
            ["269", "Немецкий (Пр)", "", ""],
            ["", "Миллер Д. Х.", "", ""],
            false,
        ),
        (["", "55/1", "", ""], ["", "", "", ""], false),
    ] {
        let row: Row = row.map(str::to_owned).into();
        assert_eq!(
            halves(&row, 0, &teacher.map(str::to_owned)),
            expected,
            "{row:?}"
        );
    }
}
