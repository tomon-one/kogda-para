use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{self, BufReader},
    path::Path,
    sync::Mutex,
};

use indexmap::IndexMap;
use std::os::unix::fs::MetadataExt;
pub type Records = IndexMap<String, Value>;

#[derive(Default)]
pub struct Store(Mutex<Cache>);

#[derive(Default)]
struct Cache {
    records: Records,
    version: Option<(u64, i64, i64)>,
}
fn version(dir: &Path) -> io::Result<Option<(u64, i64, i64)>> {
    match dir.join("push.json").metadata() {
        Ok(meta) => Ok(Some((meta.ino(), meta.ctime(), meta.ctime_nsec()))),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

pub enum Subscription {
    New(Value),
    Updated,
    Superseded,
    Unknown,
    Full,
}

impl Store {
    fn open(&self, dir: &Path) -> io::Result<std::sync::MutexGuard<'_, Cache>> {
        let mut guard = self
            .0
            .lock()
            .map_err(|_| io::Error::other("хранилище недоступно"))?;
        let stamp = version(dir)?;
        if stamp != guard.version {
            #[derive(serde::Deserialize)]
            struct FileData {
                subs: Vec<Value>,
            }
            let subs = match File::open(dir.join("push.json")) {
                Ok(file) => serde_json::from_reader::<_, FileData>(BufReader::new(file))?.subs,
                Err(e) if e.kind() == io::ErrorKind::NotFound => vec![],
                Err(e) => return Err(e),
            };
            let mut records = Records::new();
            for record in subs {
                let key = record["endpoint"]
                    .as_str()
                    .ok_or_else(|| io::Error::other("нет адреса подписки"))?;
                records.insert(key.to_owned(), record);
            }
            *guard = Cache {
                records,
                version: stamp,
            };
        }
        Ok(guard)
    }
    pub fn snapshot(&self, dir: &Path) -> io::Result<Vec<Value>> {
        Ok(self.open(dir)?.records.values().cloned().collect())
    }

    pub fn current(&self, dir: &Path, sub: &Value) -> bool {
        self.open(dir)
            .ok()
            .is_some_and(|guard| matches_record(&guard.records, sub))
    }

    // При ошибке записи следующий запрос заново читает последнее сохранённое состояние.
    pub fn edit<T>(&self, dir: &Path, f: impl FnOnce(&mut Records) -> (T, bool)) -> io::Result<T> {
        let mut guard = self.open(dir)?;
        let records = &mut guard.records;
        let (result, changed) = f(records);
        if changed {
            #[derive(serde::Serialize)]
            struct Saved<'a> {
                subs: Vec<&'a Value>,
            }
            if let Err(e) = crate::storage::replace(&dir.join("push.json"), |out| {
                serde_json::to_writer(
                    out,
                    &Saved {
                        subs: records.values().collect(),
                    },
                )?;
                Ok(())
            }) {
                *guard = Cache::default();
                return Err(e);
            }
            guard.version = version(dir)?;
        }
        Ok(result)
    }

    pub fn change(&self, dir: &Path, old: &str, fresh: Option<&Value>) -> io::Result<bool> {
        self.edit(dir, |records| {
            let Some(mut record) = records.shift_remove(old) else {
                return (false, false);
            };
            if let Some(keys) = fresh {
                for key in ["endpoint", "p256dh", "auth"] {
                    record[key] = keys[key].clone();
                }
                // Страница могла уже подписаться с новым выбором до прихода move.
                records
                    .entry(keys["endpoint"].as_str().unwrap().to_owned())
                    .or_insert(record);
            }
            (true, true)
        })
    }

    pub fn subscribe(
        &self,
        dir: &Path,
        mut sub: Value,
        today: crate::Date,
        known: bool,
    ) -> io::Result<Subscription> {
        self.edit(dir, |records| {
            let endpoint = sub["endpoint"].as_str().unwrap().to_owned();
            let old = records.get(&endpoint);
            // Проверяем под той же блокировкой, что и запись. Старые клиенты
            // не передают номер изменения.
            if let Some(revision) = sub["revision"].as_u64()
                && let Some(previous) = old.and_then(|s| s["revision"].as_u64())
                && revision <= previous
            {
                return (Subscription::Superseded, false);
            }
            let same = old.is_some_and(|s| s["kind"] == sub["kind"] && s["id"] == sub["id"]);
            if !known && !same {
                return (Subscription::Unknown, false);
            }
            if sub["changes"] == false && sub["remind"] == 0 && sub["digest"] == 0 {
                return (
                    Subscription::Updated,
                    records.shift_remove(&endpoint).is_some(),
                );
            }
            sub["since"] = json!(today);
            let result = if let Some(old) = old {
                if !old["ok"].is_null() {
                    sub["ok"] = old["ok"].clone()
                }
                if same && !old["gone"].is_null() {
                    sub["gone"] = old["gone"].clone()
                }
                if let Some(ids) = old["extras_gone"].as_array() {
                    sub["extras_gone"] = json!(
                        ids.iter()
                            .filter(|id| id
                                .as_str()
                                .is_some_and(|id| sub["extras"].get(id).is_some()))
                            .collect::<Vec<_>>()
                    );
                }
                if old == &sub {
                    return (Subscription::Updated, false);
                }
                Subscription::Updated
            } else {
                if records.len() >= 20000 {
                    let Some((index, _)) = records
                        .values()
                        .enumerate()
                        .filter(|(_, s)| s["ok"].is_null())
                        .min_by_key(|(_, s)| s["since"].as_str().unwrap_or_default())
                    else {
                        return (Subscription::Full, false);
                    };
                    records.shift_remove_index(index);
                }
                Subscription::New(sub.clone())
            };
            records.insert(endpoint, sub);
            (result, true)
        })
    }
}

pub fn matches_record(records: &Records, sub: &Value) -> bool {
    let Some(current) = sub["endpoint"]
        .as_str()
        .and_then(|endpoint| records.get(endpoint))
    else {
        return false;
    };
    [
        "p256dh", "auth", "kind", "id", "changes", "remind", "digest", "site", "extras", "gone",
    ]
    .iter()
    .all(|&k| current[k] == sub[k])
}

pub fn parse(body: &Value) -> Result<Value, &'static str> {
    let mut record = keys(body)?;
    let kind = body["kind"].as_str().unwrap_or_default();
    let id = body["id"].as_str().unwrap_or_default();
    if !matches!(kind, "group" | "teacher") || id.is_empty() || id.chars().count() > 200 {
        return Err("чьё расписание — kind group|teacher и id");
    }
    let valid = |text: &str| {
        !text.trim().is_empty()
            && text.chars().count() <= 200
            && !crate::re!(r"[\p{C}\p{Zl}\p{Zp}]").is_match(text)
    };
    let extras = body.get("extras").cloned().unwrap_or_else(|| json!({}));
    let extras = extras
        .as_object()
        .filter(|m| m.len() <= 5 && (m.is_empty() || kind == "group"))
        .ok_or("extras — до пяти добавленных групп студента")?;
    if extras
        .iter()
        .any(|(key, name)| key == id || !valid(key) || !name.as_str().is_some_and(valid))
    {
        return Err("extras — id и названия добавленных групп");
    }
    let number = |key: &str| body.get(key).map_or(Some(0), Value::as_u64);
    let remind = number("remind")
        .filter(|n| matches!(n, 0 | 10..=240))
        .ok_or("remind — 0 или от 10 до 240 минут")?;
    let changes = body
        .get("changes")
        .map_or(Some(false), Value::as_bool)
        .ok_or("changes — true или false")?;
    let digest = number("digest")
        .filter(|n| matches!(n, 0 | 960..=1439))
        .ok_or("digest — 0 или от 960 до 1439 минут дня")?;
    let site = body
        .get("site")
        .map_or(Some("main"), Value::as_str)
        .filter(|s| matches!(*s, "main" | "tested"))
        .ok_or("site — main или tested")?;
    record["id"] = json!(id);
    record["kind"] = json!(kind);
    record["changes"] = json!(changes);
    record["remind"] = json!(remind);
    record["digest"] = json!(digest);
    record["extras"] = json!(extras);
    record["site"] = json!(site);
    if let Some(revision) = body.get("revision") {
        let revision = revision
            .as_u64()
            .filter(|n| (1..=9_007_199_254_740_991).contains(n))
            .ok_or("revision — положительное целое в пределах точности JavaScript")?;
        record["revision"] = json!(revision);
    }
    Ok(record)
}

pub fn allowed(endpoint: &str) -> Result<url::Url, &'static str> {
    let bad = "адрес подписки не от службы рассылки браузера";
    if endpoint.len() > 1024 || !endpoint.bytes().all(|c| c.is_ascii_graphic() && c != b'\\') {
        return Err(bad);
    }
    let url = url::Url::parse(endpoint).map_err(|_| bad)?;
    let host = url.host_str().ok_or(bad)?;
    if url.scheme() != "https"
        || url.port_or_known_default() != Some(443)
        || !url.username().is_empty()
        || url.password().is_some()
        || !(matches!(
            host,
            "fcm.googleapis.com" | "updates.push.services.mozilla.com" | "web.push.apple.com"
        ) || host.ends_with(".notify.windows.com")
            || host.ends_with(".push.apple.com"))
    {
        return Err(bad);
    }
    Ok(url)
}

pub fn keys(body: &Value) -> Result<Value, &'static str> {
    let endpoint = body["endpoint"].as_str().ok_or("нужен endpoint")?;
    allowed(endpoint)?;
    let decode = |field: &str| {
        URL_SAFE_NO_PAD
            .decode(
                body["keys"][field]
                    .as_str()
                    .unwrap_or("")
                    .trim_end_matches('='),
            )
            .map_err(|_| "ключи подписки — не base64url")
    };
    let point = decode("p256dh")?;
    let auth = decode("auth")?;
    if point.len() != 65 || point[0] != 4 || auth.len() != 16 {
        return Err("ключи подписки не той длины");
    }
    p256::PublicKey::from_sec1_bytes(&point)
        .map_err(|_| "ключ подписки — не точка кривой P-256")?;
    Ok(
        json!({"endpoint":endpoint,"p256dh":URL_SAFE_NO_PAD.encode(point),"auth":URL_SAFE_NO_PAD.encode(auth)}),
    )
}
