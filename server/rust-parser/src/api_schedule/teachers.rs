use super::*;
use crate::{Set, groups::gid};
use indexmap::IndexMap;
use std::collections::HashMap;

fn identity(name: &str) -> (String, String) {
    let name = name.to_lowercase().replace('ё', "е");
    let mut parts = name
        .split(|c: char| c.is_whitespace() || c == '.')
        .filter(|p| !p.is_empty());
    (
        parts.next().unwrap_or("").into(),
        parts.filter_map(|p| p.chars().next()).collect(),
    )
}
fn short(name: &str) -> bool {
    let parts: Vec<_> = name
        .split(|c: char| c.is_whitespace() || c == '.')
        .filter(|p| !p.is_empty())
        .collect();
    parts.len() >= 2 && parts[1..].iter().all(|p| p.chars().count() == 1)
}
fn close(a: &str, b: &str) -> bool {
    let chars = |s: &str| {
        s.to_lowercase()
            .replace('ё', "е")
            .chars()
            .collect::<Vec<_>>()
    };
    let (a, b) = (chars(a), chars(b));
    let (a, b) = if a.len() > b.len() { (b, a) } else { (a, b) };
    if b.len() - a.len() > 1 {
        return false;
    }
    let i = a.iter().zip(&b).take_while(|(x, y)| x == y).count();
    i == a.len()
        || if a.len() == b.len() {
            a[i + 1..] == b[i + 1..]
        } else {
            a[i..] == b[i + 1..]
        }
}

struct Entry {
    groups: Set<String>,
    lesson: Lesson,
    col: usize,
}
#[derive(Default)]
struct Teacher {
    name: String,
    groups: Set<String>,
    days: Days<Vec<Entry>>,
}
#[derive(Default)]
pub(crate) struct Index {
    teachers: IndexMap<String, Teacher>,
    aliases: HashMap<String, String>,
}
impl Index {
    pub fn new(snapshot: &Snapshot) -> Self {
        let mut count = Map::new();
        for l in snapshot
            .schedule
            .values()
            .flat_map(|d| d.values())
            .flatten()
        {
            for name in &l.teachers {
                *count.entry(name.trim()).or_insert(0usize) += 1;
            }
        }
        let mut names: Vec<_> = count.into_iter().collect();
        names.sort_by_key(|(name, n)| (std::cmp::Reverse(*n), *name));
        let mut people: Map<_, Vec<&str>> = Map::new();
        let mut canonical = HashMap::new();
        for &(name, _) in names.iter().filter(|(n, _)| !short(n)) {
            let candidates = people.entry(identity(name)).or_default();
            if let Some(main) = candidates.iter().find(|other| close(name, other)) {
                canonical.insert(name, *main);
            } else {
                candidates.push(name);
            }
        }
        for (name, _) in names {
            if short(name)
                && let Some([main]) = people.get(&identity(name)).map(Vec::as_slice)
            {
                canonical.insert(name, *main);
            }
        }
        let mut index = Self::default();
        for (id, days) in &snapshot.schedule {
            let Some(group) = snapshot.groups.iter().find(|g| g.id == *id) else {
                continue;
            };
            for (day, lessons) in days {
                let col = snapshot
                    .day_columns
                    .get(id)
                    .and_then(|d| d.get(day))
                    .or_else(|| {
                        snapshot
                            .places
                            .get(day)?
                            .gid
                            .as_ref()
                            .and_then(|gid| snapshot.sheet_columns.get(gid))?
                            .get(id)
                    })
                    .copied()
                    .unwrap_or(group.column);
                for l in lessons {
                    for spelling in &l.teachers {
                        let name = spelling.trim();
                        if crate::re!(r"^(?:[А-ЯЁA-Z]{2,6}|[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:вич|вна|ична|инична|ич))$").is_match(name){continue;}
                        let main = canonical.get(name).copied().unwrap_or(name);
                        let tid = gid(main);
                        if tid.is_empty() {
                            continue;
                        }
                        if main != name {
                            index.aliases.insert(gid(name), tid.clone());
                        }
                        let teacher = index.teachers.entry(tid).or_insert_with(|| Teacher {
                            name: main.to_owned(),
                            ..Default::default()
                        });
                        teacher.groups.insert(id.clone());
                        let entries = teacher.days.entry(*day).or_default();
                        let same = entries.iter_mut().find(|e| {
                            let other = &e.lesson;
                            other.number == l.number
                                && other.cancelled == l.cancelled
                                && other.room == l.room
                                && other.url == l.url
                                && (other.online == l.online
                                    || l.url.as_ref().is_some_and(|url| !url.is_empty()))
                        });
                        if let Some(entry) = same {
                            entry.groups.insert(group.name.clone());
                            if l.subject.chars().count() > entry.lesson.subject.chars().count() {
                                entry.lesson = l.clone();
                            }
                        } else {
                            entries.push(Entry {
                                groups: Set::from([group.name.clone()]),
                                lesson: l.clone(),
                                col,
                            });
                        }
                    }
                }
            }
        }
        for t in index.teachers.values_mut() {
            for rows in t.days.values_mut() {
                rows.sort_by_key(|e| e.lesson.number);
                for row in rows {
                    let names = row.groups.clone();
                    row.groups.retain(|n| {
                        !crate::re!(r"^(.+?)\s*/\s*\d+$")
                            .captures(n)
                            .is_some_and(|c| names.contains(&c[1]))
                    });
                }
            }
        }
        index
    }

    fn candidates(&self, name: &str) -> impl Iterator<Item = (&str, &Teacher)> {
        let key = identity(name);
        self.teachers
            .iter()
            .filter(move |(_, t)| {
                !key.0.is_empty()
                    && !key.1.is_empty()
                    && !t.days.is_empty()
                    && identity(&t.name) == key
            })
            .map(|(id, t)| (id.as_str(), t))
    }

    pub(crate) fn names(&self) -> impl Iterator<Item = (&str, &str)> {
        self.teachers
            .iter()
            .map(|(id, t)| (id.as_str(), t.name.as_str()))
    }

    pub(crate) fn resolve(&self, name: &str) -> Option<&str> {
        let id = gid(name);
        let id = self.aliases.get(&id).unwrap_or(&id);
        self.teachers
            .get_key_value(id)
            .map(|(id, _)| id.as_str())
            .or_else(|| self.exam_teacher(name))
    }

    pub(crate) fn exam_teacher(&self, name: &str) -> Option<&str> {
        if self.teachers.contains_key(&gid(name)) {
            return None;
        }
        let mut candidates = self.candidates(name);
        if !short(name) {
            return candidates
                .find(|(_, t)| close(name, &t.name))
                .map(|(id, _)| id);
        }
        let mut full = candidates.filter(|(_, t)| !short(&t.name));
        let (id, _) = full.next()?;
        full.next().is_none().then_some(id)
    }

    pub(crate) fn retake(&self, name: &str) -> (Option<&str>, Vec<&str>) {
        let mut candidates = self.candidates(name);
        let Some((id, t)) = candidates.next().filter(|_| candidates.next().is_none()) else {
            return (None, Vec::new());
        };
        let mut counts = IndexMap::new();
        for entry in t.days.values().flatten() {
            let subject = entry.lesson.subject.trim_matches([' ', '.', ',', ';']);
            *counts.entry(subject).or_insert(0usize) += 1;
        }
        counts.sort_by(|_, a, _, b| b.cmp(a));
        (Some(id), counts.into_keys().take(3).collect())
    }

    pub fn list(&self, generated: &str) -> Value {
        let mut names: Vec<_> = self.teachers.iter().collect();
        names.sort_by_key(|(_, teacher)| &teacher.name);
        let teachers: Vec<_> = names
            .into_iter()
            .map(|(id, t)| json!({"id":id,"name":t.name}))
            .collect();
        json!({"v":1, "gen":generated, "teachers": teachers})
    }

    pub fn answer(
        &self,
        ctx: &Context,
        q: &Query,
        busy: &Days<usize>,
        fullest: usize,
        seen: impl FnOnce() -> Option<String>,
    ) -> Value {
        let mut id = self.aliases.get(&q.group).unwrap_or(&q.group).as_str();
        let mut retired = Teacher::default();
        let teacher = if let Some(t) = self.teachers.get(id) {
            t
        } else {
            let Some(name) = seen() else {
                return Value::Null;
            };
            let twins: Vec<_> = self
                .teachers
                .iter()
                .filter(|(_, t)| identity(&t.name) == identity(&name) && t.name != name)
                .collect();
            let found = if short(&name) {
                let full: Vec<_> = twins
                    .iter()
                    .copied()
                    .filter(|(_, t)| !short(&t.name))
                    .collect();
                if full.len() == 1 { Some(full[0]) } else { None }
            } else {
                twins.iter().copied().find(|(_, t)| close(&name, &t.name))
            };
            if let Some((tid, t)) = found {
                id = tid;
                t
            } else if twins.is_empty() {
                retired.name = name;
                &retired
            } else {
                return Value::Null;
            }
        };
        let sheet = ctx.sheet(q.today, busy, fullest);
        let monday = q.today - Duration::days(q.today.weekday().num_days_from_monday().into());
        let current: Vec<_> = teacher
            .groups
            .iter()
            .filter(|g| {
                ctx.snapshot
                    .schedule
                    .get(*g)
                    .is_some_and(|days| days.range(monday..).any(|(_, ls)| !ls.is_empty()))
            })
            .collect();
        let groups = if current.is_empty() {
            teacher.groups.iter().collect()
        } else {
            current
        };
        let done = sheet
            .iter()
            .rev()
            .find(|d| busy.get(d).copied().unwrap_or(0) * 10 >= fullest * 9)
            .copied();
        let end = if groups.is_empty() {
            sheet.last().copied()
        } else {
            let edge = groups
                .iter()
                .map(|g| {
                    ctx.edge(g, q.today, q.marks, sheet)
                        .map(|d| Some(d).max(done).unwrap())
                })
                .min()
                .flatten();
            sheet
                .last()
                .map(|last| edge.unwrap_or(Date::MIN).max(q.today.min(*last)))
        };
        let covered = if teacher.groups.is_empty() {
            sheet
        } else {
            &ctx.snapshot.dates[..ctx.snapshot.dates.partition_point(|d| Some(*d) <= end)]
        };
        let window = (0..q.days).map(|i| q.start + Duration::days(i.into()));
        let gid = window.clone().find_map(|day| {
            ctx.snapshot
                .places
                .get(&day)?
                .gid
                .as_deref()
                .filter(|g| !g.is_empty())
        });
        let mut days = Vec::new();
        for d in window.filter(|day| covered.binary_search(day).is_ok()) {
            let mut rows = Vec::new();
            for entry in teacher.days.get(&d).into_iter().flatten() {
                let mut row = ctx.lesson(&entry.lesson, None);
                row["gr"] = json!(entry.groups.iter().cloned().collect::<Vec<_>>().join(", "));
                row.as_object_mut().unwrap().shift_remove("t");
                row["col"] = json!(letters(entry.col));
                rows.push(row);
            }
            let mut day = json!({"d":d,"l":rows});
            if let Some(place) = ctx
                .snapshot
                .places
                .get(&d)
                .filter(|p| gid.is_some() && p.gid.as_deref() == gid)
            {
                day["row"] = json!(place.row);
            }
            if let Some(grid) = ctx.own_bells(d) {
                day["bl"] = json!(grid);
            }
            if !q.marks {
                days.push(day);
                continue;
            }
            let mut kept = Vec::new();
            let mut missing = Vec::new();
            for group in &teacher.groups {
                let Some(&known) = ctx.snapshot.unread.get(group).and_then(|m| m.get(&d)) else {
                    continue;
                };
                let Some(g) = ctx.snapshot.groups.iter().find(|g| g.id == *group) else {
                    continue;
                };
                let has = |rows: &Vec<Entry>| rows.iter().any(|e| e.groups.contains(&g.name));
                if known
                    && ctx
                        .snapshot
                        .schedule
                        .get(group)
                        .and_then(|m| m.get(&d))
                        .is_some_and(|l| !l.is_empty())
                {
                    if teacher.days.get(&d).is_some_and(has) {
                        kept.push(&g.name);
                    }
                } else if teacher.days.iter().any(|(other, rows)| {
                    (other.iso_week() == d.iso_week() || other.weekday() == d.weekday())
                        && has(rows)
                }) {
                    missing.push(&g.name);
                }
            }
            if !missing.is_empty() {
                day["un"] = json!("missing");
                day["ug"] = json!(missing);
                if !kept.is_empty() {
                    day["uk"] = json!(kept);
                }
            } else if !kept.is_empty() {
                day["un"] = json!("kept");
                day["ug"] = json!(kept);
            }
            days.push(day);
        }
        let mut body = json!({"v":1,"g":id,"gn":teacher.name,"kind":"teacher","gen":ctx.generated,"src":ctx.snapshot.sheet_title,"days":days});
        if let Some(g) = gid {
            body["src_url"] = json!(format!("{}#gid={g}", ctx.source_url));
        }
        if let (Some(a), Some(b)) = (covered.first(), covered.last()) {
            body["cov"] = json!([a, b]);
        }
        body["bells"] = json!(ctx.bells);
        body
    }
}
