use crate::api_home::{etag, matches};
use axum::{
    Router,
    body::Body,
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode, header},
    response::Response,
    routing::{get, post},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use p256::elliptic_curve::sec1::ToEncodedPoint;
use serde_json::{Value, json};
use std::{collections::HashMap, io::Write, path::PathBuf, sync::Arc};

pub(crate) struct Config {
    schedule: crate::http_schedule::Schedule,
    pub(crate) default_days: u8,
    groups: crate::http_groups::Groups,
    subscriptions: crate::push_store::Store,
    pub(crate) directory: PathBuf,
    public_key: Option<String>,
    pub(crate) min_build: i64,
}

fn json_body(status: StatusCode, bytes: Vec<u8>) -> Response {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json; charset=utf-8")
        .body(Body::from(bytes))
        .unwrap()
}

pub(crate) fn error(status: StatusCode, text: &str) -> Response {
    json_body(status, serde_json::to_vec(&json!({"error":text})).unwrap())
}

fn answer(headers: &HeaderMap, body: &Value, cache: bool) -> Response {
    let raw = serde_json::to_vec(&body).unwrap();
    let tag = etag(&raw);
    if matches(
        headers
            .get(header::IF_NONE_MATCH)
            .and_then(|h| h.to_str().ok()),
        &tag,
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
    if raw.len() >= 500 {
        builder = builder.header(header::VARY, "Accept-Encoding");
        if headers
            .get(header::ACCEPT_ENCODING)
            .and_then(|h| h.to_str().ok())
            .is_some_and(|s| s.contains("gzip"))
        {
            let mut codec =
                flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
            codec.write_all(&raw).unwrap();
            return builder
                .header(header::CONTENT_ENCODING, "gzip")
                .body(Body::from(codec.finish().unwrap()))
                .unwrap();
        }
    }
    builder.body(Body::from(raw)).unwrap()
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

async fn groups(State(config): State<Arc<Config>>, headers: HeaderMap) -> Response {
    if let Some(response) = build_refusal(&config, &headers) {
        return response;
    }
    match tokio::task::spawn_blocking(move || config.groups.load(&config.directory)).await {
        Ok(Ok(body)) => answer(&headers, &body, true),
        _ => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "расписание ещё не загружено",
        ),
    }
}

async fn schedule(
    State(config): State<Arc<Config>>,
    Path(group): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Response {
    schedule_response(config, group, query, headers, false).await
}

async fn home(
    State(config): State<Arc<Config>>,
    Path(group): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Response {
    schedule_response(config, group, query, headers, true).await
}

async fn schedule_response(
    config: Arc<Config>,
    group: String,
    query: HashMap<String, String>,
    headers: HeaderMap,
    home: bool,
) -> Response {
    if let Some(response) = build_refusal(&config, &headers) {
        return response;
    }
    tokio::task::spawn_blocking(move || {
        config
            .schedule
            .response(&config, group, query, headers, home)
    })
    .await
    .unwrap_or_else(|_| {
        error(
            StatusCode::INTERNAL_SERVER_ERROR,
            "не удалось собрать расписание",
        )
    })
}

async fn retakes(State(config): State<Arc<Config>>, headers: HeaderMap) -> Response {
    if let Some(response) = build_refusal(&config, &headers) {
        return response;
    }
    match read(&config, "retakes.json").await {
        Some(body) if body.is_object() => answer(&headers, &body, true),
        _ => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "расписание ещё не загружено",
        ),
    }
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
    let public_key = std::env::var("WHENSCLASS_VAPID_KEY")
        .ok()
        .and_then(|s| URL_SAFE_NO_PAD.decode(s.trim().trim_end_matches('=')).ok())
        .and_then(|b| p256::SecretKey::from_slice(&b).ok())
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
    let app = Router::new()
        .route("/v1/schedule/{group}", get(schedule))
        .route("/v2/home/{group}", get(home))
        .route("/v1/app", get(release))
        .route("/v1/groups", get(groups))
        .route("/v1/retakes", get(retakes))
        .route("/v1/push/key", get(push_key))
        .route("/v1/push/move", post(move_sub))
        .route("/v1/push/remove", post(remove))
        .layer(axum::extract::DefaultBodyLimit::max(4096))
        .with_state(Arc::new(Config {
            subscriptions: crate::push_store::Store::new(),
            groups: Default::default(),
            schedule: Default::default(),
            default_days,
            directory,
            public_key,
            min_build,
        }));
    let listener = tokio::net::UnixListener::bind(socket)?;
    axum::serve(listener, app).await
}
