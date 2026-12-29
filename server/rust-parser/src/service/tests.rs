use super::*;
use axum::{
    Router,
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    routing::get,
};
use serde_json::{Value, json};
use std::sync::{
    Mutex,
    atomic::{AtomicUsize, Ordering},
};

const SAMPLE: &str = ",,Дисциплина Преподаватель А-1,,,Ауд.,Дисциплина Преподаватель А-2,,,Ауд.\n21.12.2026,1,Рисунок,,,,Право\n,9-00-10.30\n22.12.2026,1,Право,,,,Право\n,9-00-10.30\n23.12.2026,1,Право,,,,Право\n,9-00-10.30";

async fn exercise(csv: String, groups: usize, limits: Limits) {
    let temp = tempfile::tempdir().unwrap();
    let dir = temp.path();
    let mut cfg = Settings::new(dir.into()).unwrap();
    cfg.gid = None;
    cfg.freeze = false;
    cfg.limits = limits;
    let hits = Arc::new(AtomicUsize::new(0));
    let exports = hits.clone();
    let payload = Arc::new(Mutex::new((StatusCode::OK, csv.clone())));
    let result = payload.clone();
    let gid = Arc::new(AtomicUsize::new(42));
    let index = gid.clone();
    let active = gid.clone();
    let app = Router::new()
        .route("/tabs", get(move |headers:HeaderMap| async move {
            assert_eq!(headers["x-goog-api-key"],"test");
            let tab = json!({"title":"расписание групп 01.-26.12","sheetId":index.load(Ordering::Relaxed)});
            axum::Json(json!({"sheets":[{"properties":tab}]}))
        }))
        .route("/export",get(move |headers:HeaderMap, uri:axum::http::Uri| async move {
            assert!(!headers.contains_key("x-goog-api-key"));
            exports.fetch_add(1,Ordering::Relaxed);
            if uri.query()!=Some(&format!("format=csv&gid={}",active.load(Ordering::Relaxed))){
                return StatusCode::NOT_FOUND.into_response();
            }
            result.lock().unwrap().clone().into_response()
        }));
    let socket = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let mut book = book(dir).unwrap();
    book.local(socket.local_addr().unwrap());
    let server = tokio::spawn(async move { axum::serve(socket, app).await.unwrap() });
    let at = "2026-12-22T06:00:00+07:00"
        .parse::<DateTime<FixedOffset>>()
        .unwrap();
    let mut job = Job::open(&cfg);
    let slot = lock(dir, "refresh.lock").unwrap().unwrap();
    job.poll(&cfg, &mut book, at).await.unwrap();
    assert!(job.last.is_none());
    drop(slot);
    job.poll(&cfg, &mut book, at).await.unwrap();
    let status = || read::<Value>(dir, "refresh-status.json").unwrap();
    assert_eq!(status()["status"], "ok", "{}", status());
    assert_eq!(job.snapshot.as_ref().unwrap().groups.len(), groups);
    let count = hits.load(Ordering::Relaxed);
    assert_eq!(count, 1);
    job.poll(&cfg, &mut book, at).await.unwrap();
    assert_eq!(hits.load(Ordering::Relaxed), count);
    let snapshot = || fs::read(dir.join("snapshot.json")).unwrap();
    let before = snapshot();
    let tick = |n| at + chrono::Duration::minutes(n);
    job.poll(&cfg, &mut book, tick(20)).await.unwrap();
    assert_eq!(snapshot(), before);
    assert_eq!(hits.load(Ordering::Relaxed), 2);
    payload.lock().unwrap().1 = "неверный лист".into();
    job.poll(&cfg, &mut book, tick(40)).await.unwrap();
    assert_eq!(status()["status"], "stale");
    assert_eq!(snapshot(), before);
    let mut restarted = Job::open(&cfg);
    assert!(!restarted.status.healthy());
    payload.lock().unwrap().1 = csv + "\n";
    restarted.poll(&cfg, &mut book, tick(60)).await.unwrap();
    assert_eq!(status()["status"], "ok");
    assert_eq!(fs::read(dir.join("snapshot.prev.json")).unwrap(), before);
    assert!(!dir.join("failing.json").exists());
    // Колледж заменил лист под тем же названием между проверками книги.
    gid.store(77, Ordering::Relaxed);
    let mut moved = source::Turn {
        cfg: &cfg,
        day: at.date_naive(),
        deadline: Instant::now() + Duration::from_secs(30),
        book: &mut book,
        tabs: None,
        canary: false,
    };
    restarted.refresh(&mut moved, false).await;
    let active = &restarted.snapshot.as_ref().unwrap().places[&at.date_naive()];
    assert_eq!(active.gid.as_deref(), Some("77"));
    assert_eq!(status()["status"], "ok");
    let accepted = snapshot();
    let mut turn = source::Turn {
        cfg: &cfg,
        day: at.date_naive(),
        deadline: Instant::now() + Duration::from_secs(30),
        book: &mut book,
        tabs: None,
        canary: true,
    };
    save(dir, "canary-alerts.json", &json!({"canary-holiday": utc()}));
    assert_eq!(canary::sheet(&mut turn).await.unwrap(), 0);
    assert_eq!(read::<Value>(dir, "canary-alerts.json").unwrap(), json!({}));
    turn.day = at.date_naive() + chrono::Days::new(2);
    assert_eq!(canary::sheet(&mut turn).await.unwrap(), 1);
    for (date, code) in [("2026-12-29", 0), ("2027-01-09", 0), ("2027-01-11", 1)] {
        turn.day = date.parse().unwrap();
        assert_eq!(canary::sheet(&mut turn).await.unwrap(), code, "{date}");
    }
    turn.day = at.date_naive();
    assert_eq!(snapshot(), accepted);
    turn.deadline = Instant::now();
    assert!(matches!(
        canary::sheet(&mut turn).await,
        Err(Issue::Download(Failure::Deadline))
    ));
    payload.lock().unwrap().0 = StatusCode::SERVICE_UNAVAILABLE;
    restarted.poll(&cfg, &mut book, tick(80)).await.unwrap();
    assert!(restarted.retry.is_some());
    assert_eq!(status()["status"], "ok");
    restarted.status.since = Some(utc() - chrono::Duration::minutes(31));
    payload.lock().unwrap().0 = StatusCode::TOO_MANY_REQUESTS;
    restarted.poll(&cfg, &mut book, tick(100)).await.unwrap();
    assert!(book.paused());
    assert_eq!(status()["status"], "stale");
    assert_eq!(snapshot(), accepted);
    fs::write(dir.join("snapshot.json"), b"{").unwrap();
    assert_eq!(Job::open(&cfg).snapshot.unwrap().groups.len(), groups);
    server.abort();
}

#[tokio::test]
async fn only_changes_from_the_usual_bells_for_that_day_are_announced() {
    let temp = tempfile::tempdir().unwrap();
    let cfg = Settings::new(temp.path().into()).unwrap();
    let before = "2026-12-28".parse().unwrap();
    let day = "2027-01-11".parse().unwrap();
    assert_eq!(TIMETABLE.bells_on(before)[&1][0], "09:00");
    let mut snapshot = Snapshot::default();
    snapshot
        .bells
        .insert(before, TIMETABLE.bells_on(before).clone());
    let grid = TIMETABLE.bells_on(day);
    assert_eq!(grid.len(), 7);
    assert_eq!(grid[&1][0], "08:20");
    assert_eq!(grid[&7][1], "20:10");
    snapshot.bells.insert(day, grid.clone());
    let mut status = status::Status::default();
    let result = crate::window::ResultSet::default();
    status
        .accepted(&cfg, before, None, &snapshot, &result)
        .await;
    assert!(!status.pending.contains_key("bells"));
    let mut short = snapshot.clone();
    short.bells.get_mut(&day).unwrap().get_mut(&1).unwrap()[1] = "09:20".into();
    status
        .accepted(&cfg, before, Some(&snapshot), &short, &result)
        .await;
    assert!(status.pending["bells"].contains("08:20–09:20"));
}

#[tokio::test]
async fn poll_reuses_exports_and_keeps_previous_after_restart() {
    exercise(
        SAMPLE.into(),
        2,
        Limits {
            min_groups: 2,
            min_lessons: 1,
            min_dates: 1,
            ..Limits::default()
        },
    )
    .await;
}

#[test]
fn one_writer_per_state_directory() {
    let temp = tempfile::tempdir().unwrap();
    let owner = lock(temp.path(), "service.lock").unwrap().unwrap();
    assert!(lock(temp.path(), "service.lock").unwrap().is_none());
    drop(owner);
    assert!(lock(temp.path(), "service.lock").unwrap().is_some());
}
