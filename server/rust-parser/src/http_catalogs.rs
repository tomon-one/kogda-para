use crate::http::{FileCache, PreparedJson};
use chrono::{DateTime, SecondsFormat, Utc};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{io::BufReader, path::Path, sync::Arc};

#[derive(Deserialize)]
struct StoredGroup {
    id: String,
    name: String,
}
#[derive(Deserialize)]
struct GroupList {
    groups: Vec<StoredGroup>,
}
#[derive(Deserialize)]
struct Published {
    generated: DateTime<Utc>,
    snapshot: GroupList,
}

#[derive(Default)]
pub(crate) struct Catalogs {
    groups: FileCache<PreparedJson>,
    exams: FileCache<PreparedJson>,
    retakes: FileCache<PreparedJson>,
}

impl Catalogs {
    pub(crate) fn load(&self, dir: &Path, path: &str) -> Option<Arc<PreparedJson>> {
        let (cache, name) = match path {
            "/groups" => return self.groups.snapshot(dir, groups),
            "/exams" => (&self.exams, "exams.json"),
            "/retakes" => (&self.retakes, "retakes.json"),
            _ => return None,
        };
        cache.load(dir, &[name], |file| {
            let body: Value = serde_json::from_reader(BufReader::new(file)).ok()?;
            body.is_object().then(|| PreparedJson::new(&body))
        })
    }
}

fn groups(file: std::fs::File) -> Option<PreparedJson> {
    // Лишние поля, в том числе весь массив пар, serde пропускает без выделения памяти.
    let view: Published = serde_json::from_reader(BufReader::new(file)).ok()?;
    let groups: Vec<_> = view
        .snapshot
        .groups
        .into_iter()
        .map(|g| json!({"id":g.id,"name":g.name}))
        .collect();
    Some(PreparedJson::new(&json!({
        "v": 1, "gen": view.generated.to_rfc3339_opts(SecondsFormat::Secs, true), "groups": groups
    })))
}

#[test]
fn concurrent_reads_share_one_reply_per_file_version() {
    let dir = tempfile::tempdir().unwrap();
    let catalogs = Catalogs::default();
    let load = || catalogs.load(dir.path(), "/exams").unwrap();
    let file = dir.path().join("exams.json");
    std::fs::write(&file, r#"{"rows":[1]}"#).unwrap();
    let first = std::thread::scope(|scope| {
        let reader = scope.spawn(load);
        let reply = load();
        assert!(Arc::ptr_eq(&reply, &reader.join().unwrap()));
        reply
    });
    let next = dir.path().join("next.json");
    std::fs::write(&next, r#"{"rows":[2]}"#).unwrap();
    std::fs::rename(next, file).unwrap();
    let second = load();
    assert!(!Arc::ptr_eq(&first, &second));
    assert!(Arc::ptr_eq(&second, &load()));
}
