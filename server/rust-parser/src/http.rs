use crate::api_home::{Encoding, etag, matches};
use crate::http_schedule::{Target, encoding};
use axum::{
    Router,
    body::{Body, Bytes},
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode, Uri, header},
    response::Response,
    routing::{get, post},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use p256::elliptic_curve::sec1::ToEncodedPoint;
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    fs::File,
    io::Write,
    os::unix::fs::MetadataExt,
    path::{Path as Directory, PathBuf},
    sync::{Arc, Mutex, OnceLock},
};

type FileVersion = (u64, u64, i64, i64);
pub(crate) struct FileCache<T>(Mutex<Option<(FileVersion, Arc<T>)>>);

impl<T> Default for FileCache<T> {
    fn default() -> Self {
        Self(Mutex::new(None))
    }
}

impl<T> FileCache<T> {
    pub(crate) fn last(&self) -> Option<Arc<T>> {
        self.0.lock().ok()?.as_ref().map(|(_, view)| view.clone())
    }

    pub(crate) fn snapshot(
        &self,
        dir: &Directory,
        parse: impl Fn(File) -> Option<T>,
    ) -> Option<Arc<T>> {
        self.load(dir, &["snapshot.json", "snapshot.prev.json"], parse)
            .or_else(|| self.last())
    }

    pub(crate) fn load(
        &self,
        dir: &Directory,
        files: &[&str],
        parse: impl Fn(File) -> Option<T>,
    ) -> Option<Arc<T>> {
        let mut cached = self.0.lock().ok()?;
        for name in files {
            // Служба заменяет файл целиком. Версия и содержимое — из одного дескриптора.
            let Ok(file) = File::open(dir.join(name)) else {
                continue;
            };
            let Ok(info) = file.metadata() else { continue };
            let key = (info.dev(), info.ino(), info.ctime(), info.ctime_nsec());
            if let Some((old, view)) = cached.as_ref()
                && *old == key
            {
                return Some(view.clone());
            }
            if let Some(value) = parse(file) {
                let view = Arc::new(value);
                *cached = Some((key, view.clone()));
                return Some(view);
            }
        }
        None
    }
}

pub(crate) struct Config {
    pub(crate) schedule: crate::http_schedule::Schedule,
    pub(crate) default_days: u8,
    catalogs: crate::http_catalogs::Catalogs,
    images: Arc<tokio::sync::Mutex<crate::day_image::Cache>>,
    pub(crate) verifier: Option<crate::attestation::Verifier>,
    pub(crate) subscriptions: crate::push_store::Store,
    pub(crate) directory: PathBuf,
    pub(crate) public_key: Option<String>,
    pub(crate) sender: Option<crate::push::Sender>,
    pub(crate) min_build: i64,
    pub(crate) quiet_groups: crate::Set<String>,
}

pub(crate) fn json_body(status: StatusCode, bytes: Vec<u8>) -> Response {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json; charset=utf-8")
        .body(Body::from(bytes))
        .unwrap()
}

pub(crate) fn error(status: StatusCode, text: &str) -> Response {
    json_body(status, serde_json::to_vec(&json!({"error":text})).unwrap())
}

pub(crate) struct PreparedJson {
    raw: Bytes,
    tag: String,
    gzip: OnceLock<Bytes>,
}

impl PreparedJson {
    pub(crate) fn new(body: &Value) -> Self {
        let raw = serde_json::to_vec(body).unwrap();
        Self {
            tag: etag(&raw),
            raw: raw.into(),
            gzip: OnceLock::new(),
        }
    }

    pub(crate) fn response(&self, headers: &HeaderMap, cache: bool) -> Response {
        let tag = self.tag.as_str();
        if matches(
            headers
                .get(header::IF_NONE_MATCH)
                .and_then(|h| h.to_str().ok()),
            tag,
        ) {
            return Response::builder()
                .status(304)
                .header(header::ETAG, tag)
                .body(Body::empty())
                .unwrap();
        }
        let mut builder = Response::builder()
            .header(header::ETAG, tag)
            .header(header::CONTENT_TYPE, "application/json; charset=utf-8");
        if cache {
            builder = builder.header(header::CACHE_CONTROL, "public, no-cache");
        }
        if self.raw.len() >= 500 {
            builder = builder.header(header::VARY, "Accept-Encoding");
            if headers
                .get(header::ACCEPT_ENCODING)
                .and_then(|h| h.to_str().ok())
                .is_some_and(|s| matches!(encoding(s), Some(Encoding::Gzip)))
            {
                let gzip = self.gzip.get_or_init(|| {
                    let mut codec =
                        flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
                    codec.write_all(&self.raw).unwrap();
                    codec.finish().unwrap().into()
                });
                return builder
                    .header(header::CONTENT_ENCODING, "gzip")
                    .body(Body::from(gzip.clone()))
                    .unwrap();
            }
        }
        builder.body(Body::from(self.raw.clone())).unwrap()
    }
}

pub(crate) fn answer(headers: &HeaderMap, body: &Value, cache: bool) -> Response {
    PreparedJson::new(body).response(headers, cache)
}

async fn read(config: &Config, path: &str) -> Option<Value> {
    let bytes = tokio::fs::read(config.directory.join(path)).await.ok()?;
    serde_json::from_slice(&bytes).ok()
}

fn build_refusal(config: &Config, headers: &HeaderMap) -> Option<Response> {
    if let Some(raw) = headers.get("x-app-build").and_then(|h| h.to_str().ok())
        && !raw.is_empty()
        && raw.len() <= 9
        && raw.bytes().all(|b| b.is_ascii_digit())
        && raw.parse::<i64>().unwrap() < config.min_build
    {
        return Some(json_body(StatusCode::UPGRADE_REQUIRED, serde_json::to_vec(&json!({"error":"версия приложения больше не поддерживается","min":config.min_build})).unwrap()));
    }
    None
}

async fn catalog(State(config): State<Arc<Config>>, uri: Uri, headers: HeaderMap) -> Response {
    if let Some(response) = build_refusal(&config, &headers) {
        return response;
    }
    match tokio::task::spawn_blocking(move || {
        config
            .catalogs
            .load(&config.directory, uri.path())
            .map(|doc| doc.response(&headers, true))
    })
    .await
    {
        Ok(Some(response)) => response,
        _ => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "расписание ещё не загружено",
        ),
    }
}

async fn report(
    State(config): State<Arc<Config>>,
    uri: Uri,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Response {
    if uri.path() != "/healthz"
        && let Some(response) = build_refusal(&config, &headers)
    {
        return response;
    }
    tokio::task::spawn_blocking(move || {
        config.schedule.report(
            &config,
            uri.path(),
            query.get("date").map(String::as_str),
            &headers,
        )
    })
    .await
    .unwrap_or_else(|_| {
        error(
            StatusCode::INTERNAL_SERVER_ERROR,
            "не удалось собрать ответ",
        )
    })
}

async fn day_image(
    State(config): State<Arc<Config>>,
    Path((group, file)): Path<(String, String)>,
    headers: HeaderMap,
) -> Response {
    // Одна растеризация за раз, чтобы параллельные запросы укладывались в память службы.
    let mut images = config.images.clone().lock_owned().await;
    tokio::task::spawn_blocking(move || {
        config
            .schedule
            .image(&config.directory, group, &file, &headers, &mut images)
    })
    .await
    .unwrap_or_else(|_| error(StatusCode::SERVICE_UNAVAILABLE, "картинка дня недоступна"))
}

async fn teacher(
    State(config): State<Arc<Config>>,
    Path(id): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Response {
    schedule_response(config, id, query, headers, Target::Teacher).await
}

async fn schedule(
    State(config): State<Arc<Config>>,
    Path(group): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Response {
    schedule_response(config, group, query, headers, Target::Group).await
}

async fn home(
    State(config): State<Arc<Config>>,
    Path(group): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Response {
    schedule_response(config, group, query, headers, Target::Home).await
}

async fn schedule_response(
    config: Arc<Config>,
    group: String,
    query: HashMap<String, String>,
    headers: HeaderMap,
    target: Target,
) -> Response {
    if let Some(response) = build_refusal(&config, &headers) {
        return response;
    }
    tokio::task::spawn_blocking(move || {
        config
            .schedule
            .response(&config, group, query, headers, target)
    })
    .await
    .unwrap_or_else(|_| {
        error(
            StatusCode::INTERNAL_SERVER_ERROR,
            "не удалось собрать расписание",
        )
    })
}

async fn release(
    State(config): State<Arc<Config>>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let path = match params.get("channel").map(String::as_str).unwrap_or("main") {
        "main" => "apk/latest.json",
        "tested" => "apk/latest-tested.json",
        _ => return error(StatusCode::NOT_FOUND, "нет такого канала"),
    };
    let Some(data) = read(&config, path).await.filter(|v| {
        v["versionCode"]
            .as_i64()
            .is_some_and(|code| (1..=i64::from(i32::MAX)).contains(&code))
            && ["versionName", "file"]
                .iter()
                .all(|key| v[*key].as_str().is_some_and(|value| !value.is_empty()))
    }) else {
        return error(StatusCode::NOT_FOUND, "сборка не выложена");
    };
    let host = headers
        .get(header::HOST)
        .and_then(|h| h.to_str().ok())
        .unwrap_or("localhost");
    let scheme = if host.starts_with("127.") {
        "http"
    } else {
        "https"
    };
    let Some(file) = data["file"].as_str() else {
        return error(StatusCode::NOT_FOUND, "сборка не выложена");
    };
    let mut body = json!({"v":1,"versionCode":data["versionCode"],"versionName":data["versionName"],"url":format!("{scheme}://{host}/download/{file}")});
    for key in ["size", "notes"] {
        if let Some(value) = data
            .get(key)
            .filter(|v| !v.is_null() && v.as_u64() != Some(0) && v.as_str() != Some(""))
        {
            body[key] = value.clone();
        }
    }
    answer(&headers, &body, false)
}

async fn push_key(State(config): State<Arc<Config>>, headers: HeaderMap) -> Response {
    match &config.public_key {
        Some(key) => answer(&headers, &json!({"v":1,"key":key,"extraGone":true}), false),
        None => error(StatusCode::NOT_FOUND, "уведомления сайта не настроены"),
    }
}

async fn change_subscription(config: Arc<Config>, old: String, fresh: Option<Value>) -> Response {
    let moving = fresh.is_some();
    match tokio::task::spawn_blocking(move || {
        config
            .subscriptions
            .change(&config.directory, &old, fresh.as_ref())
    })
    .await
    {
        Ok(Ok(false)) if moving => error(StatusCode::NOT_FOUND, "прежней подписки нет"),
        Ok(Ok(_)) => Response::builder().status(204).body(Body::empty()).unwrap(),
        _ => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "хранилище подписок недоступно",
        ),
    }
}

async fn remove(State(config): State<Arc<Config>>, body: axum::body::Bytes) -> Response {
    let data: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let Some(endpoint) = data["endpoint"].as_str() else {
        return error(StatusCode::UNPROCESSABLE_ENTITY, "нужен endpoint");
    };
    change_subscription(config, endpoint.to_owned(), None).await
}

async fn move_sub(State(config): State<Arc<Config>>, body: axum::body::Bytes) -> Response {
    if config.public_key.is_none() {
        return error(StatusCode::NOT_FOUND, "уведомления сайта не настроены");
    }
    let data: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let Some(old) = data["old"].as_str() else {
        return error(
            StatusCode::UNPROCESSABLE_ENTITY,
            "нужны old, endpoint и keys",
        );
    };
    match crate::push_store::keys(&data) {
        Ok(keys) => change_subscription(config, old.to_owned(), Some(keys)).await,
        Err(message) => error(StatusCode::UNPROCESSABLE_ENTITY, message),
    }
}

#[tokio::main]
pub async fn serve(socket: PathBuf, directory: PathBuf) -> std::io::Result<()> {
    let (listener, _path) = crate::service::listener(socket)?;
    listen(listener, directory, false).await
}

pub(crate) async fn listen(
    listener: tokio::net::UnixListener,
    directory: PathBuf,
    deliver: bool,
) -> std::io::Result<()> {
    let secret = std::env::var("WHENSCLASS_VAPID_KEY")
        .ok()
        .and_then(|s| URL_SAFE_NO_PAD.decode(s.trim().trim_end_matches('=')).ok())
        .and_then(|b| p256::SecretKey::from_slice(&b).ok());
    let public_key = secret
        .as_ref()
        .map(|k| URL_SAFE_NO_PAD.encode(k.public_key().to_encoded_point(false).as_bytes()));
    let min_build = std::env::var("WHENSCLASS_MIN_BUILD")
        .unwrap_or_else(|_| "0".into())
        .parse()
        .map_err(|_| std::io::Error::other("неверный WHENSCLASS_MIN_BUILD"))?;
    let default_days = std::env::var("WHENSCLASS_DEFAULT_DAYS")
        .unwrap_or_else(|_| "3".into())
        .parse()
        .ok()
        .filter(|n| (1..=14).contains(n))
        .ok_or_else(|| std::io::Error::other("неверный WHENSCLASS_DEFAULT_DAYS"))?;
    let quiet_groups = serde_json::from_str(
        &std::env::var("WHENSCLASS_QUIET_GROUPS")
            .unwrap_or_else(|_| r#"["ld-1126","ld-926-1","pk-926","s-926"]"#.into()),
    )
    .map_err(|_| std::io::Error::other("неверный WHENSCLASS_QUIET_GROUPS"))?;
    let api = Router::new()
        .route("/schedule/{group}", get(schedule))
        .route("/day-image/{group}/{file}", get(day_image))
        .route("/teacher/{id}", get(teacher))
        .route("/teachers", get(report))
        .route("/rooms", get(report))
        .route("/meta", get(report))
        .route("/app", get(release))
        .route("/groups", get(catalog))
        .route("/retakes", get(catalog))
        .route("/exams", get(catalog))
        .route("/push/subscribe", post(crate::push::subscribe))
        .route("/push/key", get(push_key))
        .route("/push/move", post(move_sub))
        .route("/push/remove", post(remove));
    let config = Arc::new(Config {
        sender: secret
            .filter(|_| deliver)
            .map(crate::push::Sender::new)
            .transpose()?,
        subscriptions: crate::push_store::Store::default(),
        catalogs: Default::default(),
        images: Default::default(),
        verifier: crate::attestation::Verifier::from_env(),
        schedule: Default::default(),
        default_days,
        directory,
        public_key,
        min_build,
        quiet_groups,
    });
    let app = Router::new()
        .route("/healthz", get(report))
        .route(
            "/v2/attestation/challenge",
            post(crate::attestation::challenge),
        )
        .route(
            "/v2/attestation/complete",
            post(crate::attestation::complete),
        )
        .nest("/v1", api.clone())
        .nest("/v2", api.route("/home/{group}", get(home)))
        .layer(axum::extract::DefaultBodyLimit::max(4096))
        .with_state(config.clone());
    let sending = config.sender.is_some();
    tokio::select! {
        result=axum::serve(listener,app)=>result,
        _=crate::push::run(config),if sending=>Err(std::io::Error::other("остановилась служба Web Push"))
    }
}

#[cfg(test)]
impl Config {
    pub(crate) fn for_push_test(directory: PathBuf) -> Self {
        Self {
            sender: None,
            subscriptions: Default::default(),
            catalogs: Default::default(),
            images: Default::default(),
            verifier: None,
            schedule: Default::default(),
            default_days: 3,
            directory,
            public_key: Some("test".into()),
            min_build: 0,
            quiet_groups: Default::default(),
        }
    }
}
