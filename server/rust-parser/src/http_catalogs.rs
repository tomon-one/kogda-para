use crate::http::{FileCache, PreparedJson};
use serde_json::Value;
use std::{io::BufReader, path::Path, sync::Arc};

#[derive(Default)]
pub(crate) struct Catalogs {
    exams: FileCache<PreparedJson>,
    retakes: FileCache<PreparedJson>,
}

impl Catalogs {
    pub(crate) fn load(&self, dir: &Path, path: &str) -> Option<Arc<PreparedJson>> {
        let (cache, name) = match path {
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
