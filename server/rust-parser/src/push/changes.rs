use super::{Day, Lesson, Lines, Payload, messages::day_label};
use crate::{Date, Set};
use indexmap::IndexMap;

const MAX_LINES: usize = 8;
fn normalize(a: &str) -> String {
    a.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

fn same(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    let (a1, b1) = (normalize(a), normalize(b));
    let mark = crate::re!(r" (зачет|зачёт|зачеты|экзамен)$");
    if a1 == b1 || mark.replace(&a1, "") == mark.replace(&b1, "") {
        return true;
    }
    let head = normalize(a.split('/').next().unwrap_or_default());
    if !head.is_empty() && head == normalize(b.split('/').next().unwrap_or_default()) {
        return true;
    }
    let a: Vec<_> = a1.chars().collect();
    let b: Vec<_> = b1.chars().collect();
    if a.len().min(b.len()) < 8 || a.len().max(b.len()) > 200 || a.len().abs_diff(b.len()) > 2 {
        return false;
    }
    let mut row: Vec<_> = (0..=b.len()).collect();
    for (i, x) in a.iter().enumerate() {
        let mut prev = std::mem::replace(&mut row[0], i + 1);
        for (j, y) in b.iter().enumerate() {
            let val = (row[j + 1] + 1)
                .min(row[j] + 1)
                .min(prev + usize::from(x != y));
            prev = std::mem::replace(&mut row[j + 1], val);
        }
    }
    row[b.len()] <= 2
}

fn instead(lesson: &Lesson) -> Option<&str> {
    lesson
        .c
        .split(';')
        .find_map(|s| s.trim().strip_prefix("вместо: "))
        .map(str::trim)
        .filter(|s| !s.is_empty())
}

fn parts(groups: &str) -> impl Iterator<Item = &str> {
    groups.split(',').map(str::trim).filter(|s| !s.is_empty())
}

fn related(a: &str, b: &str) -> bool {
    a == b
        || a.strip_prefix(b).is_some_and(|tail| tail.starts_with('/'))
        || b.strip_prefix(a).is_some_and(|tail| tail.starts_with('/'))
}

fn rows(day: &Day, n: u8, teacher: bool, unknown: &Set<&str>) -> Vec<Lesson> {
    let mut out = vec![];
    for lesson in day.l.iter().filter(|l| l.n == n) {
        if teacher && !lesson.gr.is_empty() {
            for name in parts(&lesson.gr).filter(|s| !unknown.contains(s)) {
                out.push(Lesson {
                    gr: name.into(),
                    ..lesson.clone()
                });
            }
        } else {
            out.push(lesson.clone())
        }
    }
    out
}

fn combine(lines: Vec<String>, groups: Set<&str>) -> Vec<String> {
    let mut merged = IndexMap::<String, Vec<&str>>::new();
    let mut names: Vec<_> = groups.into_iter().filter(|s| !s.is_empty()).collect();
    names.sort_by_key(|s| std::cmp::Reverse(s.len()));
    for text in lines {
        if let Some(name) = names.iter().find(|s| text.contains(&format!(" ({s})"))) {
            let slot = text.replacen(&format!(" ({name})"), " (\0)", 1);
            merged.entry(slot).or_default().push(name);
        } else {
            merged.entry(text).or_default();
        }
    }
    merged
        .into_iter()
        .map(|(slot, names)| slot.replace('\0', &names.join(", ")))
        .collect()
}

fn compare(was: &[Lesson], now: &[Lesson], n: u8, own: Option<&str>) -> Vec<String> {
    let mut lines = vec![];
    let mine = |l: &Lesson| own.is_some_and(|name| l.gr.is_empty() || l.gr == name);
    let whose = |l: &Lesson| {
        if mine(l) || l.gr.is_empty() {
            String::new()
        } else {
            format!(" ({})", l.gr)
        }
    };
    let several = [was, now]
        .into_iter()
        .any(|rows| rows.iter().filter(|l| mine(l)).count() > 1);
    let named = |l: &Lesson| {
        if several && !l.t.is_empty() && was.iter().chain(now).any(|x| x.s == l.s && x.t != l.t) {
            format!("{}, {}", l.s, l.t[0])
        } else {
            l.s.clone()
        }
    };
    let overlap = |a: &Lesson, b: &Lesson| {
        let first = if a.gr.is_empty() {
            own.unwrap_or_default()
        } else {
            &a.gr
        };
        let second = if b.gr.is_empty() {
            own.unwrap_or_default()
        } else {
            &b.gr
        };
        parts(first).any(|g| parts(second).any(|h| related(g, h)))
    };
    let mut unmatched: Vec<_> = was.iter().collect();
    let mut replaced = Set::new();
    for (i, l) in now.iter().enumerate() {
        let Some(old) = instead(l) else { continue };
        if l.x != 0 || was.iter().any(|x| x.s == l.s) {
            continue;
        }
        let kept = |a: &Lesson| {
            now.iter()
                .any(|b| instead(b).is_none() && a.s == b.s && a.t == b.t && a.r == b.r)
        };
        let index = unmatched
            .iter()
            .position(|x| x.s == old && !kept(x))
            .or_else(|| unmatched.iter().position(|x| x.s == old))
            .or_else(|| unmatched.iter().position(|x| same(&x.s, old)));
        if let Some(index) = index {
            replaced.insert(i);
            let before = unmatched.remove(index);
            lines.push(format!(
                "замена {n} пары{}: {} → {}",
                whose(l),
                named(before),
                l.s
            ));
        }
    }
    for (i, l) in now.iter().enumerate() {
        if replaced.contains(&i) {
            continue;
        }
        let source = |x: &&Lesson| x.s == l.s && overlap(x, l);
        let index = unmatched
            .iter()
            .enumerate()
            .filter(|(_, x)| x.s == l.s && (x.gr == l.gr || (mine(l) && mine(x))))
            .min_by_key(|(_, x)| (x.t != l.t, x.r != l.r))
            .map(|(i, _)| i)
            .or_else(|| unmatched.iter().position(source))
            .or_else(|| unmatched.iter().position(|x| own.is_some() && x.s == l.s))
            .or_else(|| {
                unmatched
                    .iter()
                    .position(|x| x.t == l.t && overlap(x, l) && same(&x.s, &l.s))
            });
        let Some(index) = index else {
            let before = was
                .iter()
                .find(source)
                .or_else(|| was.iter().find(|x| own.is_some() && x.s == l.s));
            let action = match (before, l.x != 0) {
                (Some(x), cancelled) if (x.x != 0) == cancelled => continue,
                (_, true) => format!("отменили {n} пару"),
                (Some(_), false) => format!("вернули {n} пару"),
                (None, false) => format!("добавилась {n} пара"),
            };
            lines.push(format!("{action}{}: {}", whose(l), l.s));
            continue;
        };
        let prev = unmatched.remove(index);
        let label = if several && mine(prev) {
            format!(" ({})", named(prev))
        } else {
            whose(prev)
        };
        if prev.x != l.x {
            let action = if l.x == 0 {
                "вернули"
            } else {
                "отменили"
            };
            lines.push(format!("{action} {n} пару{}: {}", whose(l), named(prev)));
        } else if l.online() != prev.online() {
            let state = if l.online() {
                "стала онлайн"
            } else {
                "снова очная"
            };
            lines.push(format!("{n} пара{label} {state}"));
        } else if !l.t.is_empty() && l.t != prev.t {
            lines.push(format!(
                "у {n} пары{label} другой преподаватель: {}",
                l.t.join(", ")
            ));
        }
        if l.x == 0 && !l.r.is_empty() && l.r != prev.r {
            if l.online() {
                lines.push(format!("у {n} пары{label} онлайн-комната {}", l.r));
            } else {
                let place = l.room();
                let prep = if place.starts_with("каб.") {
                    " в"
                } else {
                    ":"
                };
                lines.push(format!("{n} пара{label} переехала{prep} {place}"));
            }
        }
        if l.u != prev.u {
            if l.u.is_empty() {
                lines.push(format!("у {n} пары{label} убрали ссылку"));
            } else {
                let verb = if prev.u.is_empty() {
                    "появилась"
                } else {
                    "сменилась"
                };
                let mut line = format!("у {n} пары{label} {verb} ссылка");
                if !l.webinar() {
                    let url = url::Url::parse(&l.u.replace('\\', "/")).ok();
                    let host = url
                        .as_ref()
                        .and_then(|u| u.host_str())
                        .unwrap_or("неизвестный");
                    line.push_str(&format!(" — чужой адрес: {host}"));
                }
                lines.push(line);
            }
        }
    }
    for gone in unmatched {
        if own.is_none() && !gone.gr.is_empty() {
            if now.iter().any(|x| same(&x.s, &gone.s) && overlap(x, gone)) {
                continue;
            }
        } else if now.iter().any(|x| x.s == gone.s && x.gr != gone.gr) {
            continue;
        }
        lines.push(format!("убрали {n} пару{}: {}", whose(gone), named(gone)));
    }
    if own.is_none() {
        combine(
            lines,
            was.iter().chain(now).map(|l| l.gr.as_str()).collect(),
        )
    } else {
        lines
    }
}

pub(super) fn lines(old: &Payload, new: &Payload, today: Date) -> Lines {
    let teacher = new.kind == "teacher";
    let mut out = vec![];
    for day in &new.days {
        if day.d != today && Some(day.d) != today.succ_opt() {
            continue;
        }
        let Some(before) = old.days.iter().find(|d| d.d == day.d) else {
            continue;
        };
        let missing: Vec<_> = [before, day]
            .into_iter()
            .filter(|d| d.un == "missing")
            .collect();
        if missing.iter().any(|d| !teacher || d.ug.is_empty()) {
            continue;
        }
        let unknown = missing
            .iter()
            .flat_map(|d| d.ug.iter().map(String::as_str))
            .collect();
        let numbers = before
            .l
            .iter()
            .chain(&day.l)
            .map(|l| l.n)
            .collect::<Set<_>>();
        let label = day_label(day.d);
        for n in numbers {
            let was = rows(before, n, teacher, &unknown);
            let now = rows(day, n, teacher, &unknown);
            for line in compare(&was, &now, n, (!teacher).then_some(new.gn.as_str())) {
                out.push((day.d, format!("{label}: {line}")));
                if out.len() >= MAX_LINES {
                    return out;
                }
            }
        }
    }
    out
}

pub(super) fn merge(held: &mut Lines, mut fresh: Lines) {
    held.retain(|line| !fresh.contains(line));
    held.append(&mut fresh);
    held.sort_by_key(|(day, _)| *day);
    while held.len() > MAX_LINES {
        let last = held.last().unwrap().0;
        held.remove(held.partition_point(|(d, _)| *d < last));
    }
}
