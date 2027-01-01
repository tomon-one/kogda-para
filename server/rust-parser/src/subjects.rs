use crate::{Map, Snapshot};
use std::sync::LazyLock;

static NAMES: LazyLock<Map<String, String>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../src/whensclass/domain/short_names.json")).unwrap()
});

pub fn for_snapshot(snapshot: &Snapshot) -> Map<String, String> {
    let names: crate::Set<_> = snapshot
        .schedule
        .values()
        .flat_map(|days| days.values())
        .flatten()
        .map(|lesson| &lesson.subject)
        .collect();
    names
        .into_iter()
        .filter_map(|name| shorten(name).map(|short| (name.clone(), short)))
        .collect()
}

// Как в SequenceMatcher, после самого длинного совпадения сравниваются фрагменты слева и справа.
fn matching(a: &[char], b: &[char]) -> usize {
    let mut previous = vec![0; b.len() + 1];
    let (mut length, mut end_a, mut end_b) = (0, 0, 0);
    for (i, ch) in a.iter().enumerate() {
        let mut diagonal = 0;
        for (j, other) in b.iter().enumerate() {
            let count = if ch == other { diagonal + 1 } else { 0 };
            diagonal = previous[j + 1];
            previous[j + 1] = count;
            if count > length {
                (length, end_a, end_b) = (count, i + 1, j + 1);
            }
        }
    }
    if length == 0 {
        return 0;
    }
    length
        + matching(&a[..end_a - length], &b[..end_b - length])
        + matching(&a[end_a..], &b[end_b..])
}

fn lookup(text: &str) -> Option<&'static String> {
    if let Some(short) = NAMES.get(text) {
        return Some(short);
    }
    let b: Vec<_> = text.chars().collect();
    if b.len() < 12 {
        return None;
    }
    if let Some((_, short)) = NAMES
        .iter()
        .filter(|(k, _)| text.starts_with(k.as_str()) && k.chars().count() >= 12)
        .max_by_key(|(k, _)| k.len())
    {
        return Some(short);
    }
    let mut best = 0.88;
    let mut found = None;
    for (key, short) in NAMES.iter() {
        let a: Vec<_> = key.chars().collect();
        let size = (a.len() + b.len()) as f64;
        if 2.0 * a.len().min(b.len()) as f64 / size < best {
            continue;
        }
        let ratio = 2.0 * matching(&a, &b) as f64 / size;
        if ratio >= best {
            best = ratio;
            found = Some(short);
        }
    }
    found
}

fn shorten(name: &str) -> Option<String> {
    let mark = crate::re!(r"(?i)\s+зач[её]ты?\s*$");
    let unmarked = mark.replace(name, "");
    let suffix = crate::re!(r"(?i)\s*\((пр|оп|спт|лаб)\)?\s*$").find(&unmarked);
    let base = suffix
        .map_or(unmarked.as_ref(), |m| &unmarked[..m.start()])
        .trim();
    let cleaned = crate::re!(r"(?i)\b(преподавател[а-я]*|студент[а-я]*|кабинет[а-я]*|онлайн|заболел[а-я]*|омена|замена|группа|явка|обязательна)\b.*$").replace(base,"");
    let cleaned = cleaned.trim_matches([' ', '.', ',', ';', ':']);
    let subject = mark.replace(cleaned, "");
    let marked = mark.is_match(name) || subject != cleaned;
    let cleaned = subject.as_ref();
    let key = cleaned
        .to_lowercase()
        .replace('ё', "е")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let mut result = lookup(&key)
        .cloned()
        .or_else(|| {
            crate::re!(r#"(?i)(?:по профессии|в должности)\s+[«"“]([^»"”]+)[»"”]"#)
                .captures(cleaned)
                .map(|c| c[1].trim().to_owned())
                .filter(|s| s.chars().count() <= 26)
        })
        .or_else(|| {
            if !cleaned.is_empty() && cleaned != base {
                Some(cleaned.to_owned())
            } else if base != name.trim() {
                Some(base.to_owned())
            } else {
                None
            }
        })?;
    if result == name.trim() {
        return None;
    }
    if let Some(s) = suffix
        .map(|m| m.as_str().trim())
        .filter(|s| s.ends_with(')'))
    {
        result.push(' ');
        result.push_str(s);
    }
    if marked {
        result.push_str(" (зачёт)");
    }
    Some(result)
}

#[test]
fn credit_survives_an_attendance_note() {
    assert_eq!(
        shorten("Безопасность жизнедеятельности ЗАЧЁТ, явка обязательна").as_deref(),
        Some("БЖД (зачёт)")
    );
}
