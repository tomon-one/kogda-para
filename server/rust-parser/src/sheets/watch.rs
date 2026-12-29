use super::candidate;
use crate::{Map, Set, storage};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    fs, io,
    path::{Path, PathBuf},
};

type Retry = Map<String, u64>;

#[derive(Deserialize)]
pub(super) struct Request {
    directory: PathBuf,
    titles: Vec<(String, bool)>,
    seen: Option<Set<String>>,
    retry: Option<Retry>,
}

struct State {
    titles: Set<String>,
    fresh: Set<String>,
    retry: Retry,
}

fn save(path: &Path, value: &impl Serialize) -> io::Result<()> {
    storage::replace(path, |out| Ok(serde_json::to_writer(out, value)?))
}

impl Request {
    pub(super) fn run(self) -> Value {
        let names = self.directory.join("seen_titles.json");
        let pending = self.directory.join("retry_titles.json");
        let seen = self
            .seen
            .or_else(|| serde_json::from_slice(&fs::read(&names).ok()?).ok());
        let (retry, dirty) = if let Some(retry) = self.retry {
            (retry, true)
        } else {
            let entries: Map<String, Value> = fs::read(&pending)
                .ok()
                .and_then(|b| serde_json::from_slice(&b).ok())
                .unwrap_or_default();
            let count = entries.len();
            let retry: Retry = entries
                .into_iter()
                .filter_map(|(name, n)| Some((name, n.as_u64()?)))
                .collect();
            let dirty = count != retry.len();
            (retry, dirty)
        };
        let state = watch(self.titles, seen.as_ref(), retry.clone());
        // Сначала очередь, затем знакомые имена. После обрыва посреди поиска
        // незаполненная вкладка всё равно попадёт на следующую проверку.
        let saved = (|| -> io::Result<()> {
            if dirty || state.retry != retry {
                save(&pending, &state.retry)?;
            }
            if dirty || seen.as_ref() != Some(&state.titles) {
                save(&names, &state.titles)?;
            }
            Ok(())
        })();
        json!({"titles":state.titles,"retry":state.retry,"fresh":state.fresh,
            "error":saved.err().map(|e|e.to_string())})
    }
}

pub(super) fn accepted(directory: &Path, mut retry: Retry) -> Value {
    let count = retry.len();
    let known: Map<String, Value> = fs::read(directory.join("sheet_index.json"))
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default();
    retry.retain(|name, _| !known.get(name).is_some_and(Value::is_object));
    let error = if retry.len() != count {
        save(&directory.join("retry_titles.json"), &retry).err()
    } else {
        None
    };
    json!({"retry":retry,"error":error.map(|e|e.to_string())})
}

fn watch(titles: Vec<(String, bool)>, seen: Option<&Set<String>>, mut retry: Retry) -> State {
    let titles: Set<_> = titles
        .into_iter()
        .filter(|(name, hidden)| candidate(name, *hidden))
        .map(|(name, _)| name)
        .collect();
    let mut fresh = Set::new();
    if let Some(seen) = seen {
        retry.retain(|name, _| titles.contains(name));
        for name in &titles {
            // Пустой лист проверяем каждые полчаса первые шесть часов, затем раз в два часа.
            let pending = retry.get(name).is_some_and(|&n| n <= 12 || n % 4 == 0);
            if !seen.contains(name) || pending {
                fresh.insert(name.clone());
                if name.to_lowercase().contains("групп") {
                    retry.entry(name.clone()).or_default();
                }
            }
        }
        for n in retry.values_mut() {
            *n = n.saturating_add(1);
        }
    }
    State {
        titles,
        fresh,
        retry,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn watch_only_retries_visible_group_sheets() {
        let name = "Расписание ГРУПП".to_owned();
        let other = "График".to_owned();
        let hidden = "График групп".to_owned();
        let titles = vec![
            (name.clone(), false),
            (other.clone(), false),
            (hidden.clone(), true),
        ];
        let seen = Set::from([name.clone()]);
        let retry = Map::from([(name.clone(), 13), (hidden, 2)]);
        let result = watch(titles.clone(), Some(&seen), retry);
        assert_eq!(json!(result.fresh), json!([other]));
        assert_eq!(json!(result.retry), json!({&name:14}));
        let due = watch(titles, Some(&seen), Map::from([(name.clone(), 16)]));
        assert_eq!(json!(due.fresh), json!([other, name]));
    }
}
