use chrono::{DateTime, SecondsFormat, Utc};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{self, BufReader},
    os::unix::fs::MetadataExt,
    path::Path,
    sync::{Arc, Mutex},
};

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

struct Cached {
    inode: u64,
    changed: (i64, i64),
    body: Arc<Value>,
}

#[derive(Default)]
pub struct Groups(Mutex<Option<Cached>>);
impl Groups {
    pub fn load(&self, dir: &Path) -> io::Result<Arc<Value>> {
        let mut cached = self
            .0
            .lock()
            .map_err(|_| io::Error::other("кэш недоступен"))?;
        for path in ["snapshot.json", "snapshot.prev.json"] {
            let Ok(file) = File::open(dir.join(path)) else {
                continue;
            };
            let meta = file.metadata()?;
            let changed = (meta.ctime(), meta.ctime_nsec());
            if let Some(old) = cached.as_ref()
                && old.inode == meta.ino()
                && old.changed == changed
            {
                return Ok(old.body.clone());
            }
            // Лишние поля, в том числе весь массив пар, serde пропускает без выделения памяти.
            let Ok(view) = serde_json::from_reader::<_, Published>(BufReader::new(file)) else {
                continue;
            };
            let groups: Vec<_> = view
                .snapshot
                .groups
                .into_iter()
                .map(|g| json!({"id":g.id,"name":g.name}))
                .collect();
            let body = Arc::new(
                json!({"v":1,"gen":view.generated.to_rfc3339_opts(SecondsFormat::Secs,true),"groups":groups}),
            );
            *cached = Some(Cached {
                inode: meta.ino(),
                changed,
                body: body.clone(),
            });
            return Ok(body);
        }
        cached
            .as_ref()
            .map(|s| s.body.clone())
            .ok_or_else(|| io::Error::other("нет снимка"))
    }
}
