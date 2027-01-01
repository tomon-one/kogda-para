use crate::groups::{Section, base, gid, names};
use crate::*;

type Parsed = ByGroup<Vec<Lesson>>;
#[derive(Default, Clone)]
pub struct Choice {
    pub columns: ByGroup<usize>,
    pub new: ByGroup<(String, usize)>,
    pub why: String,
    pub main: Parsed,
    pub section: Parsed,
    pub subgroups: Parsed,
}
pub fn choice(s: &Section, row: &Row, groups: &[Group]) -> Choice {
    let mut result = Choice {
        why: s.why.clone(),
        ..Default::default()
    };
    let cols: Map<_, _> = groups.iter().map(|g| (g.id.clone(), g.column)).collect();
    let mut steps = Map::new();
    let mut unknown = vec![];
    for &c in &s.heads {
        let ids: Vec<_> = names(cell(row, c)).iter().map(|n| gid(n)).collect();
        let known: Vec<_> = ids.iter().filter(|id| cols.contains_key(*id)).collect();
        if let Some(first) = known.first() {
            steps.insert(c, c as isize - cols[*first] as isize);
            for id in known {
                result.columns.entry(id.clone()).or_insert(c);
            }
        } else if !ids.is_empty() {
            unknown.push(c)
        }
    }
    let digits = |id: &str| {
        re!(r"\d+")
            .find_iter(id)
            .map(|m| m.as_str().to_owned())
            .collect::<Vec<_>>()
    };
    for c in unknown {
        let ns = names(cell(row, c));
        let left = steps.range(..c).next_back();
        let right = steps.range(c + 1..).next();
        let mut placed = false;
        if let (Some((_, a)), Some((_, b))) = (left, right)
            && a == b
        {
            let numbers: Set<_> = ns.iter().map(|n| digits(&gid(n))).collect();
            for g in groups {
                if g.column as isize == c as isize - a && numbers.contains(&digits(&g.id)) {
                    result.columns.entry(g.id.clone()).or_insert(c);
                    placed = true;
                }
            }
        }
        if !placed {
            for n in ns {
                if let Some(parent) = base(&n)
                    && cols.contains_key(&parent)
                    && !result.columns.contains_key(&parent)
                    && !cols.contains_key(&gid(&n))
                {
                    result.new.entry(gid(&n)).or_insert((n, c));
                }
            }
        }
    }
    result
}
pub fn topic(s: &str) -> String {
    re!(r"[а-яёa-z]+")
        .find_iter(&s.to_lowercase())
        .take(2)
        .map(|m| m.as_str())
        .collect::<Vec<_>>()
        .join(" ")
}
pub(crate) fn same_subject(a: &str, b: &str) -> bool {
    let norm = |s: &str| {
        re!(r"[^\w]+")
            .replace_all(&s.to_lowercase().replace('ё', "е"), "")
            .into_owned()
    };
    let b = norm(b);
    let base = norm(&re!(r"\s*\([^()]*\)\s*$").replace(a, ""));
    !b.is_empty() && (norm(a).starts_with(&b) || (!base.is_empty() && b.starts_with(&base)))
}
// Для короткого дня лист преподавателей должен подтвердить хотя бы две трети занятых мест.
// Если есть совпадения и с другой шапкой, выбор остаётся неоднозначным.
const KNOWN_SHARE: f64 = 0.8;
const MIN_GAP: f64 = 0.2;

#[derive(Clone, Copy, PartialEq)]
enum Verdict {
    Main,
    Section,
    Unknown,
}
fn teachers(d: &Choice, pairs: &[TeacherPair], min_lessons: usize) -> Verdict {
    let mut repeated = d.section.clone();
    repeated.extend(d.subgroups.clone());
    let candidates: Set<_> = d
        .main
        .keys()
        .chain(repeated.keys())
        .filter(|id| d.main.get(*id) != repeated.get(*id))
        .collect();
    let mut evidence = Set::new();
    for p in pairs {
        for n in names(&p.group) {
            let id = gid(&n);
            if candidates.contains(&id) {
                evidence.insert((id, p.number, &p.subject));
            }
        }
    }
    if evidence.is_empty() {
        return Verdict::Unknown;
    }
    let matches = |parsed: &Parsed| {
        evidence
            .iter()
            .filter(|(id, n, s)| {
                parsed.get(id).is_some_and(|ls| {
                    ls.iter()
                        .any(|l| u64::from(l.number) == *n && same_subject(s, &l.subject))
                })
            })
            .count()
    };
    let total = evidence.len();
    let main = matches(&d.main);
    let other = matches(&repeated);
    if total < min_lessons {
        let slots = evidence
            .iter()
            .map(|(id, n, _)| (id, n))
            .collect::<Set<_>>()
            .len();
        if slots >= min_lessons / 2 {
            for (v, parsed, hits, contrary) in [
                (Verdict::Main, &d.main, main, other),
                (Verdict::Section, &repeated, other, main),
            ] {
                let occupied = candidates
                    .iter()
                    .flat_map(|id| {
                        parsed
                            .get(*id)
                            .into_iter()
                            .flatten()
                            .map(move |l| (id, l.number))
                    })
                    .collect::<Set<_>>()
                    .len();
                if occupied < min_lessons
                    && hits == total
                    && contrary == 0
                    && 3 * slots >= 2 * occupied
                {
                    return v;
                }
            }
        }
    } else {
        let m = main as f64 / total as f64;
        let s = other as f64 / total as f64;
        if s >= 0.95 && s - m >= MIN_GAP {
            return Verdict::Section;
        }
        if m >= 0.95 && m - s >= MIN_GAP {
            return Verdict::Main;
        }
    }
    Verdict::Unknown
}

fn insert_group(snapshot: &mut Snapshot, g: Group, added: &mut ByGroup<Group>) {
    let parent = base(&g.name);
    let at = snapshot
        .groups
        .iter()
        .rposition(|r| Some(&r.id) == parent.as_ref() || added.contains_key(&r.id))
        .map_or(snapshot.groups.len(), |i| i + 1);
    added.insert(g.id.clone(), g.clone());
    snapshot.groups.insert(at, g);
}
pub fn settle<'a>(
    snapshot: &mut Snapshot,
    doubt: Days<Choice>,
    previous: Option<&Snapshot>,
    min_lessons: usize,
    mut pairs: impl FnMut(Date) -> &'a [TeacherPair],
) {
    let Some(&first) = doubt.keys().next() else {
        return;
    };
    let mut known = Map::<String, Set<String>>::new();
    for (source, old) in previous
        .into_iter()
        .map(|p| (p, true))
        .chain(std::iter::once((&*snapshot, false)))
    {
        for (id, by) in &source.schedule {
            let set = known.entry(id.clone()).or_default();
            for (day, ls) in by {
                if !old || *day < first {
                    set.extend(ls.iter().map(|l| topic(&l.subject)));
                }
            }
        }
    }
    let share = |parsed: &Parsed| {
        let mut total = 0;
        let mut hits = 0;
        for (id, ls) in parsed {
            total += ls.len();
            hits += ls
                .iter()
                .filter(|l| {
                    known
                        .get(id)
                        .is_some_and(|s| s.contains(&topic(&l.subject)))
                })
                .count();
        }
        (
            total,
            if total > 0 {
                hits as f64 / total as f64
            } else {
                0.0
            },
        )
    };
    let mut was_main = false;
    let mut unknown = false;
    let mut added = ByGroup::new();
    let mut own = ByGroup::<Set<Date>>::new();
    let mut why = vec![];
    let mut absent = IndexMap::<(String, String), Vec<Date>>::new();
    for (day, d) in doubt {
        let (nm, m) = share(&d.main);
        let (ns, s) = share(&d.section);
        let others = snapshot.schedule.iter().any(|(id, by)| {
            !d.main.contains_key(id) && by.get(&day).is_some_and(|v| !v.is_empty())
        });
        if nm == 0 && ns == 0 && !others && d.subgroups.values().all(Vec::is_empty) {
            for id in d.main.keys() {
                snapshot.schedule[id].remove(&day);
            }
            continue;
        }
        let v = if nm >= min_lessons && m >= KNOWN_SHARE && m - s >= MIN_GAP {
            Verdict::Main
        } else if ns >= min_lessons && s >= KNOWN_SHARE && s - m >= MIN_GAP && !was_main {
            Verdict::Section
        } else {
            teachers(&d, pairs(day), min_lessons)
        };
        was_main |= v == Verdict::Main;
        unknown |= v == Verdict::Unknown;
        for id in d.main.keys() {
            snapshot.schedule[id].remove(&day);
            if v == Verdict::Main || (v == Verdict::Section && d.columns.contains_key(id)) {
                let ls = if v == Verdict::Main {
                    &d.main[id]
                } else {
                    &d.section[id]
                };
                if !ls.is_empty() {
                    snapshot.schedule[id].insert(day, ls.clone());
                }
                if v == Verdict::Section
                    && snapshot
                        .groups
                        .iter()
                        .find(|g| &g.id == id)
                        .is_some_and(|g| g.column != d.columns[id])
                {
                    snapshot
                        .day_columns
                        .entry(id.clone())
                        .or_default()
                        .insert(day, d.columns[id]);
                }
            } else {
                snapshot
                    .unread
                    .entry(id.clone())
                    .or_default()
                    .insert(day, false);
                if v == Verdict::Section {
                    absent
                        .entry((id.clone(), d.why.clone()))
                        .or_default()
                        .push(day);
                } else if !why.contains(&d.why) {
                    why.push(d.why.clone());
                }
            }
        }
        if v == Verdict::Section {
            for (id, (name, column)) in d.new {
                let ls = d.subgroups.get(&id).cloned().unwrap_or_default();
                if !added.contains_key(&id) {
                    if ls.is_empty() {
                        continue;
                    }
                    insert_group(
                        snapshot,
                        Group {
                            name,
                            id: id.clone(),
                            column,
                        },
                        &mut added,
                    );
                }
                own.entry(id.clone()).or_default().insert(day);
                if !ls.is_empty() {
                    snapshot
                        .schedule
                        .entry(id.clone())
                        .or_default()
                        .insert(day, ls);
                }
                if added[&id].column != column {
                    snapshot
                        .day_columns
                        .entry(id)
                        .or_default()
                        .insert(day, column);
                }
            }
        }
    }
    if unknown && let Some(prev) = previous {
        for g in &prev.groups {
            if !snapshot.groups.iter().any(|r| r.id == g.id)
                && base(&g.name).is_some_and(|b| snapshot.groups.iter().any(|r| r.id == b))
            {
                insert_group(snapshot, g.clone(), &mut added);
            }
        }
    }
    for (id, g) in added {
        let parent = base(&g.name).unwrap();
        let column = snapshot
            .groups
            .iter()
            .find(|g| g.id == parent)
            .map_or(g.column, |r| r.column);
        let shared = |d: &Date| own.get(&id).is_none_or(|days| !days.contains(d));
        for (day, ls) in snapshot.schedule.get(&parent).cloned().unwrap_or_default() {
            if shared(&day) {
                snapshot
                    .schedule
                    .entry(id.clone())
                    .or_default()
                    .insert(day, ls);
                let col = snapshot
                    .day_columns
                    .get(&parent)
                    .and_then(|b| b.get(&day))
                    .copied()
                    .unwrap_or(column);
                snapshot
                    .day_columns
                    .entry(id.clone())
                    .or_default()
                    .insert(day, col);
            }
        }
        for (day, mark) in snapshot.unread.get(&parent).cloned().unwrap_or_default() {
            if shared(&day) {
                snapshot
                    .unread
                    .entry(id.clone())
                    .or_default()
                    .insert(day, mark);
            }
        }
    }
    for ((id, why), days) in absent {
        let name = snapshot
            .groups
            .iter()
            .find(|r| r.id == id)
            .map_or(id.as_str(), |r| &r.name);
        snapshot.unread_why.push(format!(
            "{name} {}–{}: группы нет в повторном заголовке, по которому прочитаны эти дни ({why})",
            days[0].format("%d.%m"),
            days.last().unwrap().format("%d.%m")
        ));
    }
    snapshot.unread_why.extend(why);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lesson(subject: &str) -> Lesson {
        Lesson {
            number: 1,
            subject: subject.into(),
            ..Default::default()
        }
    }

    #[test]
    fn empty_disputed_day_is_unread_only_if_other_groups_have_lessons() {
        let day = Date::from_ymd_opt(2026, 11, 4).unwrap();
        let other_day = day.succ_opt().unwrap();
        let pair = lesson("Физика");
        for has_other_groups in [false, true] {
            let mut snapshot = Snapshot::default();
            snapshot.schedule.insert(
                "a-1".into(),
                Days::from([(day, vec![pair.clone()]), (other_day, vec![pair.clone()])]),
            );
            if has_other_groups {
                snapshot
                    .schedule
                    .insert("b-1".into(), Days::from([(day, vec![pair.clone()])]));
            }
            let candidates = |pairs: Vec<Lesson>| Choice {
                main: Parsed::from([("a-1".into(), pairs.clone())]),
                section: Parsed::from([("a-1".into(), pairs)]),
                columns: ByGroup::from([("a-1".into(), 4)]),
                ..Default::default()
            };
            let doubt = Days::from([
                (day, candidates(vec![])),
                (other_day, candidates(vec![pair.clone()])),
            ]);
            settle(&mut snapshot, doubt, None, 40, |_| &[]);
            assert!(!snapshot.schedule["a-1"].contains_key(&day));
            assert_eq!(snapshot.unread["a-1"].contains_key(&day), has_other_groups);
            assert!(snapshot.unread["a-1"].contains_key(&other_day));
        }
    }

    #[test]
    fn full_disputed_day_needs_strong_agreement_with_teacher_sheet() {
        let day = Date::from_ymd_opt(2026, 12, 19).unwrap();
        let groups: Vec<_> = (0..40)
            .map(|i| Group {
                id: format!("g-{i}"),
                name: format!("Г-{i}"),
                column: i * 4,
            })
            .collect();
        let choice = Choice {
            columns: groups
                .iter()
                .map(|g| (g.id.clone(), g.column + 4))
                .collect(),
            main: groups
                .iter()
                .map(|g| (g.id.clone(), vec![lesson("Физика")]))
                .collect(),
            section: groups
                .iter()
                .map(|g| (g.id.clone(), vec![lesson("Математика")]))
                .collect(),
            ..Default::default()
        };
        let pairs: Vec<_> = groups
            .iter()
            .map(|g| TeacherPair {
                number: 1,
                subject: "Математика (Пр)".into(),
                group: g.name.clone(),
            })
            .collect();
        for count in [39, 40] {
            let mut snapshot = Snapshot {
                groups: groups.clone(),
                schedule: groups.iter().map(|g| (g.id.clone(), Days::new())).collect(),
                ..Default::default()
            };
            settle(
                &mut snapshot,
                Days::from([(day, choice.clone())]),
                None,
                40,
                |_| &pairs[..count],
            );
            if count == 39 {
                assert_eq!(snapshot.unread.len(), 40);
            } else {
                assert!(snapshot.unread.is_empty());
                assert_eq!(snapshot.day_columns["g-0"][&day], 4);
                assert_eq!(snapshot.schedule["g-0"][&day][0].subject, "Математика");
            }
        }
    }
}
