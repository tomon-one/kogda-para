mod book;
mod lookup;
pub(crate) use book::Book;
pub(crate) use lookup::{Search, Tab};

use reqwest::{Client, header::CONTENT_TYPE, redirect::Policy};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::io::{self, Write};
use std::path::PathBuf;
use std::process::Stdio;
use std::time::{Duration, SystemTime};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWriteExt};
use tokio::process::Command;
use tokio::time::{Instant, timeout, timeout_at};

// Статическая сборка использует ring и встроенные корни независимо от хранилища сертификатов ОС.
pub(crate) fn client_builder() -> reqwest::ClientBuilder {
    let roots = rustls::RootCertStore::from_iter(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let provider = rustls::crypto::ring::default_provider();
    let mut tls = rustls::ClientConfig::builder_with_provider(provider.into())
        .with_safe_default_protocol_versions()
        .expect("ring поддерживает стандартные версии TLS")
        .with_root_certificates(roots)
        .with_no_client_auth();
    tls.alpn_protocols = vec![b"http/1.1".to_vec()];
    Client::builder().tls_backend_preconfigured(tls)
}

// null — лист уже прочитан при поиске. Для остальных передаются gid и прежний хеш.
type WindowSheet = Option<(String, Option<String>)>;

#[derive(Clone, Deserialize)]
pub(crate) struct Request {
    url: String,
    user_agent: String,
    gid: Option<String>,
    key: Option<String>,
    if_digest: Option<String>,
    window: Option<Vec<WindowSheet>>,
    lookup: Option<lookup::Search>,
    #[serde(default)]
    retried: bool,
    exit: Option<Exit>,
    budget: f64,
    http_timeout: f64,
    max_chars: usize,
    pause_file: Option<PathBuf>,
}

#[derive(Clone, Deserialize)]
struct Exit {
    address: String,
    identity: String,
    known_hosts: String,
}

// В ответ не попадают URL, заголовки, stderr ssh и текст ошибки HTTP-клиента.
#[derive(Serialize, Deserialize, Debug, Clone, Copy)]
#[serde(tag = "error", rename_all = "snake_case")]
pub(crate) enum Failure {
    Http { status: u16 },
    Network,
    Timeout,
    Deadline,
    Closed,
    TooLarge,
    Invalid,
}

impl Failure {
    pub(crate) fn is_network(&self) -> bool {
        matches!(
            self,
            Self::Network
                | Self::Timeout
                | Self::Deadline
                | Self::Http {
                    status: 429 | 500..=599
                }
        )
    }
}

impl From<reqwest::Error> for Failure {
    fn from(error: reqwest::Error) -> Self {
        if error.is_timeout() {
            Self::Timeout
        } else if error.is_builder() || error.is_redirect() {
            Self::Invalid
        } else {
            Self::Network
        }
    }
}

// При переполнении одного канала не ждём EOF второго: ssh может застрять на записи.
async fn read_pipe(
    pipe: impl AsyncRead + Unpin,
    limit: usize,
    overflow: Failure,
) -> Result<Vec<u8>, Failure> {
    let mut bytes = Vec::new();
    pipe.take(limit.saturating_add(1) as u64)
        .read_to_end(&mut bytes)
        .await
        .map_err(|_| Failure::Network)?;
    if bytes.len() > limit {
        return Err(overflow);
    }
    Ok(bytes)
}

impl Request {
    fn byte_limit(&self) -> usize {
        self.max_chars.saturating_mul(4)
    }

    fn client(&self) -> Result<Client, Failure> {
        // Экспорт отправляет на googleusercontent. Заголовок с ключом не пересылаем.
        let redirects = if self.key.is_some() {
            Policy::none()
        } else {
            Policy::limited(20)
        };
        let limit = seconds(self.http_timeout)?;
        Ok(client_builder()
            .user_agent(&self.user_agent)
            .https_only(self.url.starts_with("https://"))
            .redirect(redirects)
            .connect_timeout(limit)
            .read_timeout(limit)
            .build()?)
    }

    async fn direct(&self, client: &Client) -> Result<Vec<u8>, Failure> {
        let get = client.get(&self.url);
        let mut response = match (&self.gid, &self.key) {
            (Some(gid), None) => get.query(&[("format", "csv"), ("gid", gid)]),
            (None, Some(key)) => get
                .query(&[("fields", "sheets.properties(sheetId,title,hidden)")])
                .header("X-Goog-Api-Key", key.as_bytes()),
            _ => return Err(Failure::Invalid),
        }
        .send()
        .await?;
        if !response.status().is_success() {
            return Err(Failure::Http {
                status: response.status().as_u16(),
            });
        }
        if self.gid.is_some()
            && response
                .headers()
                .get(CONTENT_TYPE)
                .and_then(|v| v.to_str().ok())
                .is_some_and(|s| s.to_ascii_lowercase().contains("html"))
        {
            return Err(Failure::Closed);
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await? {
            if bytes.len().saturating_add(chunk.len()) > self.byte_limit() {
                return Err(Failure::TooLarge);
            }
            bytes.extend_from_slice(&chunk);
        }
        Ok(bytes)
    }

    async fn via_exit(&self, exit: &Exit) -> Result<Vec<u8>, Failure> {
        let (target, port) = exit.address.rsplit_once(':').ok_or(Failure::Network)?;
        if target.is_empty() || target.starts_with('-') || port.parse::<u16>().is_err() {
            return Err(Failure::Network);
        }
        let mut ssh = Command::new("ssh");
        ssh.kill_on_drop(true)
            .env_clear()
            .env("PATH", std::env::var_os("PATH").unwrap_or_default())
            .args(["-F", "/dev/null", "-p", port, "-i", &exit.identity])
            .args([
                "-o",
                "BatchMode=yes",
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "StrictHostKeyChecking=yes",
            ])
            .arg("-o")
            .arg(format!("UserKnownHostsFile={}", exit.known_hosts))
            .args([
                "-o",
                "GlobalKnownHostsFile=/dev/null",
                "-o",
                "ConnectTimeout=15",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ServerAliveCountMax=2",
                "-o",
                "LogLevel=ERROR",
            ])
            .arg(target)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(gid) = &self.gid {
            if gid.is_empty() || !gid.bytes().all(|c| c.is_ascii_digit()) {
                return Err(Failure::Network);
            }
            ssh.args(["csv", gid]);
        } else {
            ssh.arg("sheets");
        }
        let mut child = ssh.spawn().map_err(|_| Failure::Network)?;
        let mut stdin = child.stdin.take().unwrap();
        if let Some(key) = &self.key {
            stdin
                .write_all(format!("{key}\n").as_bytes())
                .await
                .map_err(|_| Failure::Network)?;
        }
        drop(stdin);
        let (bytes, errors) = tokio::try_join!(
            read_pipe(
                child.stdout.take().unwrap(),
                self.byte_limit(),
                Failure::TooLarge
            ),
            read_pipe(child.stderr.take().unwrap(), 4096, Failure::Network)
        )?;
        let result = child.wait().await.map_err(|_| Failure::Network)?;
        if result.success() {
            return Ok(bytes);
        }
        // wc-fetch использует curl -f. Ответ Google сохраняет код и через exit.
        if result.code() == Some(22)
            && let Some(m) = crate::re!(r"returned error: ([0-9]{3})")
                .captures(&String::from_utf8_lossy(&errors))
            && let Ok(status) = m[1].parse()
        {
            return Err(Failure::Http { status });
        }
        Err(Failure::Network)
    }

    async fn download(&self, client: &Client) -> Result<(Vec<u8>, bool), Failure> {
        match self.direct(client).await {
            Ok(bytes) => Ok((bytes, false)),
            Err(error @ (Failure::Network | Failure::Timeout)) => {
                let Some(exit) = &self.exit else {
                    return Err(error);
                };
                let fallback = self.via_exit(exit);
                match timeout(
                    seconds(self.http_timeout)? + Duration::from_secs(60),
                    fallback,
                )
                .await
                {
                    Ok(Ok(bytes)) => Ok((bytes, true)),
                    Ok(Err(f @ (Failure::Http { .. } | Failure::TooLarge))) => Err(f),
                    _ => Err(error),
                }
            }
            Err(error) => Err(error),
        }
    }
}

fn sheets(text: &str) -> Result<Vec<u8>, Failure> {
    let data: Value = serde_json::from_str(text).map_err(|_| Failure::Invalid)?;
    let sheets = data["sheets"].as_array().ok_or(Failure::Invalid)?;
    let entries: Vec<_> = sheets
        .iter()
        .map(|sheet| {
            let p = &sheet["properties"];
            json!({
                "title": p["title"].as_str().unwrap_or_default(),
                "gid": p["sheetId"].as_u64().map(|id| id.to_string()),
                "hidden": p["hidden"].as_bool().unwrap_or(false)
            })
        })
        .collect();
    serde_json::to_vec(&entries).map_err(|_| Failure::Invalid)
}

fn seconds(value: f64) -> Result<Duration, Failure> {
    Duration::try_from_secs_f64(value).map_err(|_| Failure::Invalid)
}

async fn fetch(
    req: &Request,
    client: &Client,
    deadline: Instant,
) -> Result<(Vec<u8>, bool), Failure> {
    if Instant::now() >= deadline {
        return Err(Failure::Deadline);
    }
    let (bytes, fallback) = timeout_at(deadline, req.download(client))
        .await
        .map_err(|_| Failure::Deadline)??;
    let text = std::str::from_utf8(&bytes).map_err(|_| Failure::Invalid)?;
    if text.chars().count() > req.max_chars {
        return Err(Failure::TooLarge);
    }
    let text = text.trim_start_matches('\u{feff}');
    if req.key.is_some() {
        return Ok((sheets(text)?, fallback));
    }
    if crate::re!(r"(?i)^\s*<(?:!doctype|html)").is_match(text) {
        return Err(Failure::Closed);
    }
    let offset = bytes.len() - text.len();
    let mut bytes = bytes;
    bytes.drain(..offset);
    Ok((bytes, fallback))
}

const PAUSE_MS: i64 = 30 * 60 * 1000;

fn report(req: &Request, error: Failure) -> Value {
    if !matches!(error, Failure::Http { status: 429 }) {
        return json!(error);
    }
    // Даже без записи на диск текущий процесс выдержит паузу.
    let until =
        chrono::DateTime::<chrono::Utc>::from(SystemTime::now()).timestamp_millis() + PAUSE_MS;
    let saved = req
        .pause_file
        .as_ref()
        .is_some_and(|path| crate::storage::replace(path, |out| writeln!(out, "{until}")).is_ok());
    json!({"error":"http","status":429,"retry_ms":PAUSE_MS,"saved":saved})
}

// До последнего листа нельзя выбросить даже совпавший CSV: при правке
// соседней недели разбору нужны обе версии из одного захода.
async fn window(
    req: &mut Request,
    client: &Client,
    sheets: Vec<WindowSheet>,
    deadline: Instant,
    out: &mut impl Write,
) -> io::Result<()> {
    if sheets.is_empty()
        || sheets.iter().flatten().any(|(gid, _)| gid.is_empty())
        || req.key.is_some()
        || req.gid.is_some()
    {
        return writeln!(out, "{}", json!(Failure::Invalid));
    }
    let count = sheets.len();
    let mut items = Vec::new();
    let mut bodies = Vec::new();
    let mut unchanged = true;
    for sheet in sheets {
        let Some((gid, known)) = sheet else {
            items.push(Value::Null);
            unchanged = false;
            continue;
        };
        req.gid = Some(gid);
        // Между запросами канарейка могла первой получить 429.
        if !items.is_empty()
            && let Some(pause) = pause(req)
        {
            items.resize(count, pause);
            unchanged = false;
            break;
        }
        match fetch(req, client, deadline).await {
            Ok((bytes, fallback)) => {
                let digest = crate::hex(&Sha256::digest(&bytes));
                unchanged &= known.as_ref() == Some(&digest);
                items.push(json!({"length":bytes.len(),"digest":digest,"fallback":fallback}));
                bodies.push(bytes);
            }
            Err(error) => {
                if !req.retried && matches!(error, Failure::Http { status: 400 | 404 }) {
                    return writeln!(out, "{}", json!({"rescan":items.len(),"cause":error}));
                }
                if items.is_empty()
                    || matches!(
                        error,
                        Failure::Closed | Failure::Invalid | Failure::Deadline
                    )
                {
                    let mut failure = report(req, error);
                    failure["index"] = json!(items.len());
                    return writeln!(out, "{}", failure);
                }
                unchanged = false;
                let paused = matches!(error, Failure::Http { status: 429 });
                items.push(report(req, error));
                if paused {
                    items.resize(count, json!({"error":"paused"}));
                    break;
                }
            }
        }
    }
    writeln!(out, "{}", json!({"items":items, "unchanged":unchanged}))?;
    if !unchanged {
        for bytes in bodies {
            out.write_all(&bytes)?;
        }
    }
    Ok(())
}

fn pause(req: &Request) -> Option<Value> {
    if let Some(path) = &req.pause_file
        && let Ok(raw) = std::fs::read_to_string(path)
        && let Ok(until) = raw.trim().parse::<i64>()
    {
        let left = until.saturating_sub(
            chrono::DateTime::<chrono::Utc>::from(SystemTime::now()).timestamp_millis(),
        );
        if (1..=PAUSE_MS).contains(&left) {
            return Some(json!({"error":"paused", "retry_ms":left}));
        }
    }
    None
}

pub(crate) fn run(mut req: Request, out: &mut impl Write) -> io::Result<()> {
    if let Some(pause) = pause(&req) {
        return writeln!(out, "{}", pause);
    }
    let Some(deadline) = seconds(req.budget)
        .ok()
        .and_then(|d| Instant::now().checked_add(d))
    else {
        return writeln!(out, "{}", json!(Failure::Invalid));
    };
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let client = match req.client() {
        Ok(client) => client,
        Err(error) => return writeln!(out, "{}", report(&req, error)),
    };
    if let Some(search) = req.lookup.take() {
        let result = runtime.block_on(search.run(&mut req, &client, deadline, out));
        runtime.shutdown_background();
        return result;
    }
    if let Some(sheets) = req.window.take() {
        let result = runtime.block_on(window(&mut req, &client, sheets, deadline, out));
        runtime.shutdown_background();
        return result;
    }
    let result = runtime.block_on(fetch(&req, &client, deadline));
    runtime.shutdown_background();
    match result {
        Ok((bytes, fallback)) => {
            if req.gid.is_some()
                && req
                    .if_digest
                    .is_some_and(|known| known == crate::hex(&Sha256::digest(&bytes)))
            {
                return writeln!(out, "{}", json!({"fallback": fallback, "unchanged": true}));
            }
            writeln!(out, "{}", json!({"fallback": fallback}))?;
            out.write_all(&bytes)
        }
        Err(error) => writeln!(out, "{}", report(&req, error)),
    }
}
