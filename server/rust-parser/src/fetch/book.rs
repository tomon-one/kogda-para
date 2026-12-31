use super::{
    Client, Duration, Exit, Failure, Instant, Request, Tab, fetch, lookup::Search, pause, report,
};
use crate::{Map, alerts};
use std::{
    path::{Path, PathBuf},
    sync::{
        Arc,
        atomic::{AtomicI64, Ordering},
    },
};
use tokio::sync::Mutex;

#[derive(Default)]
struct List {
    tabs: Vec<Tab>,
    at: Option<Instant>,
    failures: usize,
}

#[derive(Clone)]
pub(crate) struct Book {
    dir: PathBuf,
    csv: Request,
    api: Request,
    csv_client: Client,
    api_client: Client,
    shared: Arc<Mutex<List>>,
    paused: Arc<AtomicI64>,
    pub(crate) stale: Option<Failure>,
}

fn setting(name: &str) -> Option<String> {
    std::env::var(format!("WHENSCLASS_{name}"))
        .ok()
        .filter(|s| !s.is_empty())
}

impl Book {
    pub(crate) fn new(dir: &Path) -> Result<Self, Failure> {
        let id = setting("SPREADSHEET_ID")
            .unwrap_or_else(|| "1FiMov0r4UUDKT6A56NWMImpoUakDC2YDevgaOpJQ7Qc".into());
        if !id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
        {
            return Err(Failure::Invalid);
        }
        let csv = Request {
            url: format!("https://docs.google.com/spreadsheets/d/{id}/export"),
            user_agent: setting("USER_AGENT")
                .unwrap_or_else(|| "WhensClass/0.1 (NGOK schedule widget; student project)".into()),
            gid: None,
            key: None,
            if_digest: None,
            window: None,
            lookup: None,
            retried: false,
            budget: 120.,
            http_timeout: setting("HTTP_TIMEOUT")
                .map_or(Ok(60.), |s| s.parse())
                .map_err(|_| Failure::Invalid)?,
            max_chars: 20_000_000,
            pause_file: Some(dir.join("sheets-pause.json")),
            exit: setting("EXIT_SSH").map(|address| Exit {
                address,
                identity: setting("EXIT_KEY").unwrap_or_else(|| "/etc/whensclass/exit_key".into()),
                known_hosts: setting("EXIT_KNOWN_HOSTS")
                    .unwrap_or_else(|| "/etc/whensclass/exit_known_hosts".into()),
            }),
        };
        let api = Request {
            url: format!("https://sheets.googleapis.com/v4/spreadsheets/{id}"),
            key: setting("SHEETS_API_KEY"),
            ..csv.clone()
        };
        Ok(Self {
            dir: dir.into(),
            api_client: api.client()?,
            csv_client: csv.client()?,
            csv,
            api,
            shared: Default::default(),
            paused: Default::default(),
            stale: None,
        })
    }

    pub(crate) fn paused(&self) -> bool {
        self.paused.load(Ordering::Relaxed) > crate::service::utc().timestamp_millis()
            || pause(&self.csv).is_some()
    }

    #[cfg(test)]
    pub(crate) fn local(&mut self, host: std::net::SocketAddr) {
        assert!(host.ip().is_loopback());
        self.csv.url = format!("http://{host}/export");
        self.api.url = format!("http://{host}/tabs");
        self.api.key = Some("test".into());
        self.api.exit = None;
        self.csv.exit = None;
        self.csv_client = super::client_builder().no_proxy().build().unwrap();
        self.api_client = self.csv_client.clone();
    }

    fn request(&self) -> Result<Request, Failure> {
        if self.paused() {
            return Err(Failure::Http { status: 429 });
        }
        Ok(self.csv.clone())
    }

    fn cooldown(&self) {
        self.paused.store(
            crate::service::utc().timestamp_millis() + super::PAUSE_MS,
            Ordering::Relaxed,
        );
    }

    async fn get(
        &self,
        req: &Request,
        client: &Client,
        deadline: Instant,
    ) -> Result<Vec<u8>, Failure> {
        match fetch(req, client, deadline).await {
            Err(e @ Failure::Http { status: 429 }) => {
                self.cooldown();
                report(req, e);
                Err(e)
            }
            Ok((data, fallback)) => {
                if fallback {
                    eprintln!("книга прочитана резервным путём");
                }
                Ok(data)
            }
            Err(e) => Err(e),
        }
    }

    pub(crate) async fn list(
        &mut self,
        deadline: Instant,
        max_age: u64,
    ) -> Result<Vec<Tab>, Failure> {
        self.stale = None;
        let mut list = super::timeout_at(deadline, self.shared.lock())
            .await
            .map_err(|_| Failure::Deadline)?;
        if list
            .at
            .is_some_and(|t| t.elapsed() < Duration::from_secs(max_age))
        {
            return Ok(list.tabs.clone());
        }
        let result = async {
            if self.api.key.is_none() {
                return Err(Failure::Invalid);
            }
            if self.paused() {
                return Err(Failure::Http { status: 429 });
            }
            let data = self.get(&self.api, &self.api_client, deadline).await?;
            serde_json::from_slice::<Vec<Tab>>(&data).map_err(|_| Failure::Invalid)
        }
        .await;
        match result {
            Ok(tabs) => {
                let recovered = list.failures >= 2;
                *list = List {
                    tabs: tabs.clone(),
                    at: Some(Instant::now()),
                    failures: 0,
                };
                drop(list);
                if recovered {
                    alerts::forget(&self.dir, "key");
                    alerts::notify(&self.dir, "key-ok", "Sheets API снова отвечает.", true).await;
                }
                Ok(tabs)
            }
            Err(Failure::Deadline) => Err(Failure::Deadline),
            Err(error) => {
                if matches!(
                    error,
                    Failure::Http {
                        status: 400 | 401 | 403
                    }
                ) {
                    list.failures += 1;
                } else {
                    list.failures = 0;
                }
                let warn = list.failures >= 2;
                let fallback = list
                    .at
                    .filter(|at| at.elapsed() < Duration::from_secs(21600))
                    .map(|_| list.tabs.clone());
                drop(list);
                if warn {
                    alerts::notify(
                        &self.dir,
                        "key",
                        "Sheets API повторно отказал в доступе. Проверьте ключ и доступ к таблице.",
                        false,
                    )
                    .await;
                }
                self.stale = Some(error);
                fallback.ok_or(error)
            }
        }
    }

    pub(crate) async fn csv(&self, gid: &str, deadline: Instant) -> Result<String, Failure> {
        let req = Request {
            gid: Some(gid.into()),
            ..self.request()?
        };
        let bytes = self.get(&req, &self.csv_client, deadline).await?;
        String::from_utf8(bytes).map_err(|_| Failure::Invalid)
    }

    pub(crate) async fn search(
        &self,
        query: Search,
        deadline: Instant,
    ) -> Result<(serde_json::Value, Map<String, String>), Failure> {
        let mut req = self.request()?;
        let (meta, texts) = query
            .resolve(&mut req, &self.csv_client, deadline)
            .await
            .map_err(|_| Failure::Invalid)?;
        if meta["status"] == 429 {
            self.cooldown();
        }
        Ok((meta, texts))
    }
}
