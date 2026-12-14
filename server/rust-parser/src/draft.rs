use crate::*;
use chrono::{Datelike, Days};
fn monday(d: Date) -> Date {
    d - Days::new(d.weekday().num_days_from_monday() as u64)
}

pub fn trim(rows: &mut Vec<Row>, numbers: &mut Vec<usize>, min: usize) -> Result<(), Failure> {
    let marks: Vec<_> = rows
        .iter()
        .enumerate()
        .filter_map(|(i, r)| input::date(cell(r, 0)).ok().flatten().map(|d| (i, d)))
        .collect();
    let mut seen = Set::new();
    let mut start = None;
    for &(i, d) in &marks {
        if !seen.insert(d) {
            start.get_or_insert(i);
        } else if start.is_some() {
            return Ok(());
        }
    }
    let Some(start) = start else { return Ok(()) };
    let mut ends = vec![];
    let mut week = None;
    for &(i, d) in marks.iter().filter(|(i, _)| *i >= start) {
        let w = monday(d);
        if week.is_some_and(|last| last != w) {
            ends.push(i)
        }
        week = Some(w);
    }
    ends.push(rows.len());
    for end in ends.into_iter().rev() {
        if let Some((lo, hi)) = replacement(&rows[..end], &numbers[..end], start, &marks, min)? {
            let mut out = Vec::with_capacity(end);
            let mut nums = Vec::with_capacity(end);
            for i in (0..lo).chain(start..end).chain(hi..start) {
                out.push(std::mem::take(&mut rows[i]));
                nums.push(numbers[i]);
            }
            *rows = out;
            *numbers = nums;
            return Ok(());
        }
    }
    rows.truncate(start);
    numbers.truncate(start);
    Ok(())
}

fn replacement(
    rows: &[Row],
    nums: &[usize],
    start: usize,
    marks: &[(usize, Date)],
    min: usize,
) -> Result<Option<(usize, usize)>, Failure> {
    let marks = &marks[..marks.partition_point(|(i, _)| *i < rows.len())];
    let (main, tail) = marks.split_at(marks.partition_point(|(i, _)| *i < start));
    let days: Set<_> = tail.iter().map(|p| p.1).collect();
    if days.len() != tail.len() {
        return Ok(None);
    }
    let old: Vec<_> = main
        .iter()
        .copied()
        .filter(|p| days.contains(&p.1))
        .collect();
    let Some(&(lo, _)) = old.first() else {
        return Ok(None);
    };
    let hi = main
        .iter()
        .find(|(i, d)| *i > lo && !days.contains(d))
        .map_or(start, |p| p.0);
    if old.iter().map(|p| p.1).ne(tail.iter().map(|p| p.1)) || old.iter().any(|p| p.0 >= hi) {
        return Ok(None);
    }
    let weeks: Set<_> = days.iter().copied().map(monday).collect();
    if main
        .iter()
        .any(|(_, d)| !days.contains(d) && weeks.contains(&monday(*d)))
    {
        return Ok(None);
    }
    let layout = match groups::layout(rows, nums, min) {
        Ok(layout) => layout,
        Err(error) if error.kind == "SourceFormatChanged" => return Ok(None),
        Err(error) => return Err(error),
    };
    if layout.changes.range(lo..).any(|(_, s)| !s.moved.is_empty()) {
        return Ok(None);
    }
    let fill = |i: usize| {
        let end = marks.iter().find(|p| p.0 > i).map_or(rows.len(), |p| p.0);
        rows[i..end]
            .iter()
            .flat_map(|r| r.iter().skip(2))
            .filter(|v| !v.trim().is_empty())
            .count()
    };
    for ((o, _), (n, _)) in old.iter().zip(tail) {
        let now = fill(*n);
        if now < 12 && (now as f64) < 0.8 * fill(*o) as f64 {
            return Ok(None);
        }
    }
    Ok(Some((lo, hi)))
}
