use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{self, BufReader, Write},
    path::Path,
    sync::Mutex,
};
use tempfile::NamedTempFile;

pub struct Store(Mutex<()>);

impl Store {
    pub fn new() -> Self {
        Self(Mutex::new(()))
    }
    // Изменение видно следующему запросу только после успешной атомарной записи.
    pub fn change(&self, dir: &Path, old: &str, fresh: Option<&Value>) -> io::Result<bool> {
        let _guard = self
            .0
            .lock()
            .map_err(|_| io::Error::other("хранилище недоступно"))?;
        let path = dir.join("push.json");
        let mut data: Value = match File::open(&path) {
            Ok(file) => serde_json::from_reader(BufReader::new(file))?,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(false),
            Err(e) => return Err(e),
        };
        let subs = data
            .get_mut("subs")
            .and_then(Value::as_array_mut)
            .ok_or_else(|| io::Error::other("нет массива подписок"))?;
        let Some(i) = subs
            .iter()
            .position(|v| v["endpoint"].as_str() == Some(old))
        else {
            return Ok(false);
        };
        let mut record = subs.remove(i);
        if let Some(keys) = fresh {
            subs.retain(|v| v["endpoint"] != keys["endpoint"]);
            for key in ["endpoint", "p256dh", "auth"] {
                record[key] = keys[key].clone();
            }
            subs.push(record);
        }
        let mut tmp = NamedTempFile::new_in(dir)?;
        serde_json::to_writer(&mut tmp, &data)?;
        tmp.flush()?;
        tmp.as_file().sync_all()?;
        tmp.persist(path)?;
        Ok(true)
    }
}

pub fn keys(body: &Value) -> Result<Value, &'static str> {
    let endpoint = body["endpoint"].as_str().ok_or("нужен endpoint")?;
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
