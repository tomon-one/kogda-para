use crate::*;

pub fn gid(s: &str) -> String {
    const SLUGS: [&str; 32] = [
        "a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
        "t", "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya",
    ];
    let mut out = String::new();
    for c in s.to_lowercase().chars() {
        match c {
            'а'..='я' => out.push_str(SLUGS[(c as usize) - ('а' as usize)]),
            'ё' => out.push('e'),
            c if c.is_ascii_alphanumeric() => out.push(c),
            _ if !out.is_empty() && !out.ends_with('-') => out.push('-'),
            _ => {}
        }
    }
    out.trim_end_matches('-').into()
}

pub fn names(s: &str) -> Vec<String> {
    let out: Vec<_> = re!(r"\s+и\s+")
        .split(s.trim())
        .filter(|p| !gid(p).is_empty())
        .map(|p| p.trim().to_owned())
        .collect();
    if out.len() > 4 { vec![] } else { out }
}
pub fn base(s: &str) -> Option<String> {
    let m = re!(r"^(.+?)\s*/\s*\d+$").captures(s)?;
    let b = gid(&m[1]);
    (!b.is_empty()).then_some(b)
}
pub fn distance(a: &str, b: &str) -> usize {
    let b: Vec<_> = b.chars().collect();
    let mut costs: Vec<usize> = (0..=b.len()).collect();
    for (i, x) in a.chars().enumerate() {
        let mut prev = costs[0];
        costs[0] = i + 1;
        for (j, &y) in b.iter().enumerate() {
            let old = costs[j + 1];
            costs[j + 1] = (old + 1).min(costs[j] + 1).min(prev + usize::from(x != y));
            prev = old;
        }
    }
    costs[b.len()]
}
fn near(s: &str, w: &str) -> bool {
    if s == w || s.chars().count().abs_diff(w.chars().count()) > 2 {
        return s == w;
    }
    let mapped: String = s
        .chars()
        .map(|c| {
            "aceopxykABCEHKMOPTXY"
                .chars()
                .zip("асеорхукАВСЕНКМОРТХУ".chars())
                .find(|(k, _)| *k == c)
                .map_or(c, |(_, v)| v)
        })
        .collect();
    let mapped = mapped.to_lowercase();
    mapped == w || distance(&mapped, w) <= 2
}
fn block(s: &str) -> (bool, Vec<String>) {
    let s = s.trim();
    let (first, s) = s.split_once(char::is_whitespace).unwrap_or((s, ""));
    if !near(first, "дисциплина") {
        return (false, vec![]);
    }
    let s = s.trim_start();
    let (second, s) = s.split_once(char::is_whitespace).unwrap_or((s, ""));
    (
        true,
        if !s.is_empty() && near(second, "преподаватель") {
            names(&s.replace('\u{a0}', " "))
        } else {
            vec![]
        },
    )
}
fn columns(row: &Row) -> Map<usize, Vec<String>> {
    row.iter()
        .enumerate()
        .filter_map(|(i, c)| {
            let n = block(c).1;
            (!n.is_empty()).then_some((i, n))
        })
        .collect()
}
fn word(s: &str) -> bool {
    matches!(s.trim(), "Дисциплина" | "Преподаватель")
}
fn list<'a>(s: impl IntoIterator<Item = &'a String>) -> String {
    format!(
        "[{}]",
        s.into_iter()
            .map(|v| quoted(v))
            .collect::<Vec<_>>()
            .join(", ")
    )
}

#[derive(Default, Clone)]
pub struct Section {
    pub moved: Set<usize>,
    pub why: String,
    pub heads: Vec<usize>,
    pub names_row: usize,
}
pub struct Layout {
    pub groups: Vec<Group>,
    pub skip: Set<usize>,
    pub changes: Map<usize, Section>,
    pub unnamed: Map<usize, usize>,
}

fn check_repeated(
    row: &Row,
    heads: &[usize],
    groups: &[Group],
    adopt: &mut Map<usize, Vec<String>>,
    line: usize,
) -> Result<Section, Failure> {
    let mut at = Map::<usize, Set<String>>::new();
    let mut col_of = Map::new();
    for g in groups {
        at.entry(g.column).or_default().insert(g.id.clone());
        col_of.insert(g.id.clone(), g.column);
    }
    let mut strangers = vec![];
    let mut renamed = vec![];
    let mut split = Set::new();
    let mut here = Map::new();
    for &col in heads {
        let ns = names(cell(row, col));
        if ns.is_empty() {
            continue;
        }
        let ids: Set<String> = ns.iter().map(|n| gid(n)).collect();
        let mut forms = ids.clone();
        for name in &ns {
            let previous_form = re!(r"\([^)]*\)").replace_all(name, "");
            let id = gid(&previous_form);
            if id.is_empty() {
                return Err(Failure {
                    kind: "ValueError",
                    message: format!(
                        "группа {} не даёт непустого идентификатора",
                        quoted(&previous_form)
                    ),
                    starts: None,
                });
            }
            forms.insert(id);
        }
        let other = forms
            .iter()
            .find(|id| col_of.get(*id).is_some_and(|&c| c != col))
            .cloned();
        here.insert(col, forms);
        if let Some(other) = other {
            strangers.push((col, ns, other));
            continue;
        }
        let Some(known) = at.get(&col) else {
            adopt.entry(col).or_insert(ns);
            continue;
        };
        if known != &ids {
            if ns
                .iter()
                .all(|n| base(n).is_some_and(|b| known.contains(&b)))
            {
                split.insert(col);
            } else {
                renamed.push(col)
            }
        }
    }
    let mut moved = split.clone();
    let mut why = String::new();
    if strangers.len() >= 2
        || strangers
            .iter()
            .any(|(_, _, id)| here.get(&col_of[id]).is_none_or(|s| !s.contains(id)))
    {
        let (col, ns, id) = &strangers[0];
        let there = at.get(col).map_or_else(
            || "здесь в главном заголовке пусто".into(),
            |ns| format!("здесь же {}", list(ns)),
        );
        why = format!(
            "повторный заголовок в строке {line} листа: в колонке {} стоит {}, а по главному заголовку {} живёт в колонке {}, {there}; таких колонок {}",
            letters(*col),
            list(ns),
            quoted(id),
            letters(col_of[id]),
            strangers.len()
        );
        moved.extend(renamed.into_iter().filter(|c| c >= col));
        for (c, ns, _) in strangers {
            moved.insert(c);
            moved.extend(ns.iter().filter_map(|n| col_of.get(&gid(n)).copied()));
        }
        moved.extend(
            at.keys()
                .filter(|&&c| names(cell(row, c)).is_empty())
                .copied(),
        );
    } else {
        for (col, names, _) in &strangers {
            eprintln!(
                "повторный заголовок: {} в колонке {} считаю опечаткой",
                list(names),
                letters(*col)
            );
        }
        for col in renamed {
            eprintln!(
                "повторный заголовок: группа в колонке {} переименована",
                letters(col)
            );
        }
    }
    if why.is_empty()
        && let Some(&col) = split.first()
    {
        why = format!(
            "повторный заголовок в строке {line} листа: в колонке {} подгруппы {} вместо {}",
            letters(col),
            list(&names(cell(row, col))),
            list(&at[&col])
        );
    }
    Ok(Section {
        moved,
        why,
        heads: heads.to_vec(),
        names_row: 0,
    })
}

pub fn layout(rows: &[Row], numbers: &[usize], min: usize) -> Result<Layout, Failure> {
    let mut main = None;
    for row in rows {
        let cols = columns(row);
        if cols.len() >= min {
            main = Some((row, cols));
            break;
        }
    }
    let (row, cols) =
        main.ok_or_else(|| format!("не нашёл строку заголовка минимум с {min} группами"))?;
    let starts: Vec<_> = cols.keys().copied().collect();
    let steps: Set<_> = starts.windows(2).map(|p| p[1] - p[0]).collect();
    if steps.iter().any(|v| v % 4 != 0) {
        return Err(format!(
            "блоки групп идут с шагом {:?}, ожидался 4",
            steps.into_iter().collect::<Vec<_>>()
        )
        .into());
    }
    let mut counts = Map::<String, usize>::new();
    let mut groups = vec![];
    for (&col, ns) in &cols {
        let mark = cell(row, col + 3).trim();
        if !mark.to_lowercase().starts_with("ауд") {
            return Err(format!(
                "в колонке {} ожидалась «Ауд.», а там {}",
                letters(col + 3),
                quoted(mark)
            )
            .into());
        }
        for n in ns {
            *counts.entry(gid(n)).or_default() += 1;
        }
    }
    let mut blocks: Set<_> = row
        .iter()
        .enumerate()
        .filter(|(_, v)| block(v).0)
        .map(|(i, _)| i)
        .collect();
    if let Some(&first) = blocks.first() {
        for c in (first % 4..row.len().saturating_sub(3)).step_by(4) {
            if cell(row, c + 3).trim().to_lowercase().starts_with("ауд")
                && blocks.range(c.saturating_sub(3)..=c + 3).next().is_none()
            {
                blocks.insert(c);
            }
        }
    }
    for (column, ns) in cols {
        for name in ns {
            let id = gid(&name);
            if counts[&id] == 1 {
                groups.push(Group { name, id, column });
                blocks.remove(&column);
            }
        }
    }
    let mut skip = Set::new();
    let mut changes = Map::new();
    let mut adopt = Map::new();
    for (i, row) in rows.iter().enumerate() {
        let cols = columns(row);
        if !cols.is_empty() {
            skip.insert(i);
            if cols.len() >= min && cols.keys().ne(starts.iter()) {
                return Err(format!(
                    "повторный заголовок в строке {} листа задаёт другие колонки",
                    numbers[i]
                )
                .into());
            }
            continue;
        }
        if skip.contains(&i) {
            continue;
        }
        let heads: Vec<_> = row
            .iter()
            .enumerate()
            .filter(|(_, v)| word(v))
            .map(|(col, _)| col)
            .collect();
        if heads.len() < min {
            continue;
        }
        let Some(k) = (i + 1..(i + 5).min(rows.len()))
            .find(|&j| !heads.iter().any(|&c| word(cell(&rows[j], c))))
        else {
            continue;
        };
        if !(i..k).any(|j| {
            heads
                .iter()
                .any(|&c| cell(&rows[j], c).trim() == "Преподаватель")
        }) {
            continue;
        }
        let mut section = check_repeated(&rows[k], &heads, &groups, &mut adopt, numbers[i])?;
        section.names_row = k;
        changes.insert(i, section);
        skip.extend(i..=k);
    }
    let mut known: Set<_> = groups.iter().map(|g| g.id.clone()).collect();
    for (col, ns) in adopt {
        if !blocks.remove(&col) {
            eprintln!(
                "повторный заголовок: в колонке {} считаю блок безымянным",
                letters(col)
            );
            continue;
        }
        for name in ns {
            let id = gid(&name);
            if !known.contains(&id) && base(&name).is_none_or(|b| !known.contains(&b)) {
                known.insert(id.clone());
                groups.push(Group {
                    name,
                    id,
                    column: col,
                });
            }
        }
    }
    groups.sort_by_key(|g| g.column);
    Ok(Layout {
        groups,
        skip,
        changes,
        unnamed: blocks.into_iter().map(|col| (col, 0)).collect(),
    })
}
