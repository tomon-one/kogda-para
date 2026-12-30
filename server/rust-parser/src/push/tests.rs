use super::*;
use crate::{push::subscribe, push_store, service::write_json};
use axum::{extract::State, http::StatusCode};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use chrono::Duration as Delta;
use p256::elliptic_curve::sec1::ToEncodedPoint;

fn at(hour: u32, minute: u32) -> NaiveDateTime {
    Date::from_ymd_opt(2026, 9, 29)
        .unwrap()
        .and_hms_opt(hour, minute, 0)
        .unwrap()
}

fn sub() -> Value {
    json!({"endpoint":"https://fcm.googleapis.com/fcm/send/testing","kind":"group","id":"a","changes":true,"extras":{},"remind":20,"digest":1200,"site":"tested"})
}

fn payload(rows: Value) -> Payload {
    serde_json::from_value(json!({"gn":"А","days":[{"d":at(0,0).date(),"l":rows}]})).unwrap()
}

fn snapshot(dir: &Path, room: &str) {
    let day = at(0, 0).date().to_string();
    write_json(dir,"snapshot.json",&json!({
        "generated":"2026-09-28T15:00:00Z",
        "snapshot":{"dates":[day],"groups":[{"id":"a","name":"А","column":4}],
        "schedule":{"a":{(day):[{"number":1,"subject":"Физика","teachers":["Вектор В. В."],"room":room,"online":false,"cancelled":false}]}}}
    })).unwrap();
}

#[tokio::test]
async fn api_validates_endpoint_choice_and_persists_atomically() {
    let dir = tempfile::tempdir().unwrap();
    let config = Arc::new(Config::for_push_test(dir.path().into()));
    let call = |sub: &Value| subscribe(State(config.clone()), sub.to_string().into());
    let mut body = sub();
    let key = p256::SecretKey::random(&mut p256::elliptic_curve::rand_core::OsRng);
    body["keys"] = json!({"p256dh":B64.encode(key.public_key().to_encoded_point(false)),"auth":B64.encode([17;16])});
    assert_eq!(call(&body).await.status(), StatusCode::SERVICE_UNAVAILABLE);
    snapshot(dir.path(), "211");
    for key in [
        "changes", "digest", "remind", "endpoint", "extras", "id", "site", "keys",
    ] {
        let mut bad = body.clone();
        bad[key] = Value::Null;
        assert_eq!(call(&bad).await.status(), StatusCode::UNPROCESSABLE_ENTITY);
    }
    for endpoint in [
        "https://example.org/",
        "http://fcm.googleapis.com/",
        "https://fcm.googleapis.com:8000/",
        "https://fcm.googleapis.com@localhost/",
        "https://web.push.apple.com.example.org",
        "https://example.org\\web.push.apple.com/",
    ] {
        assert!(push_store::allowed(endpoint).is_err());
    }
    body["id"] = json!("missing");
    assert_eq!(call(&body).await.status(), StatusCode::NOT_FOUND);
    body["id"] = json!("a");
    assert_eq!(call(&body).await.status(), StatusCode::NO_CONTENT);
    assert_eq!(call(&body).await.status(), StatusCode::NO_CONTENT);
    let restored = push_store::Store::default().snapshot(dir.path()).unwrap();
    assert_eq!(restored.len(), 1);
    assert_eq!(restored[0]["p256dh"], body["keys"]["p256dh"]);
    assert_eq!(restored[0]["digest"], 1200);
    for bad in [json!(-1), json!(1.5), json!(9_007_199_254_740_992_u64)] {
        body["revision"] = bad;
        assert_eq!(call(&body).await.status(), StatusCode::UNPROCESSABLE_ENTITY);
    }
    body["revision"] = json!(2);
    body["remind"] = json!(45);
    assert_eq!(call(&body).await.status(), StatusCode::NO_CONTENT);
    body["remind"] = json!(20);
    for older in [1, 2] {
        body["revision"] = json!(older);
        assert_eq!(call(&body).await.status(), StatusCode::CONFLICT);
    }
    let restored = push_store::Store::default().snapshot(dir.path()).unwrap();
    assert_eq!(restored[0]["remind"], 45);
    body.as_object_mut().unwrap().shift_remove("revision");
    body["changes"] = json!(false);
    body["digest"] = json!(0);
    body["remind"] = json!(0);
    assert_eq!(call(&body).await.status(), StatusCode::NO_CONTENT);
    assert!(!config.subscriptions.current(dir.path(), &restored[0]));
    let file = dir.path().join("push.json");
    std::fs::write(&file, b"{").unwrap();
    assert_eq!(call(&body).await.status(), StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(std::fs::read(file).unwrap(), b"{");
}

#[test]
fn delayed_move_and_subscribe_keep_new_selection() {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let store = push_store::Store::default();
    let mut first = sub();
    first["revision"] = json!(1);
    let mut latest = first.clone();
    latest["endpoint"] = json!("https://web.push.apple.com/fake");
    latest["kind"] = json!("teacher");
    latest["revision"] = json!(3);
    for record in [&first, &latest] {
        store
            .subscribe(dir, record.clone(), at(0, 0).date(), true)
            .unwrap();
    }
    store
        .change(dir, first["endpoint"].as_str().unwrap(), Some(&latest))
        .unwrap();
    first["endpoint"] = latest["endpoint"].clone();
    first["revision"] = json!(2);
    store.subscribe(dir, first, at(0, 0).date(), true).unwrap();
    let saved = push_store::Store::default().snapshot(dir).unwrap();
    assert_eq!(saved.len(), 1);
    assert_eq!(saved[0]["kind"], "teacher");
    assert_eq!(saved[0]["revision"], 3);
}

#[test]
fn same_subscription_keeps_delivery_and_missing_flags() {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let record = sub();
    let mut old = record.clone();
    old["ok"] = json!("2026-09-21");
    old["gone"] = json!("2026-09-25");
    old["extras_gone"] = json!(["b", "c"]);
    write_json(dir, "push.json", &json!({"subs":[old]})).unwrap();
    let store = push_store::Store::default();
    let mut changed = record.clone();
    changed["extras"] = json!({"b":"Б"});
    store
        .subscribe(dir, changed, at(0, 0).date(), false)
        .unwrap();
    let saved = store.snapshot(dir).unwrap();
    assert_eq!(saved[0]["ok"], old["ok"]);
    assert_eq!(saved[0]["gone"], old["gone"]);
    assert_eq!(saved[0]["extras_gone"], json!(["b"]));
    let mut moved = record.clone();
    moved["endpoint"] = json!("https://web.push.apple.com/fake");
    assert!(
        store
            .change(dir, old["endpoint"].as_str().unwrap(), Some(&moved))
            .unwrap()
    );
    assert!(!store.current(dir, &saved[0]));
    assert_eq!(store.snapshot(dir).unwrap()[0]["ok"], old["ok"]);
}

#[test]
fn changes_and_teacher_rows() {
    let old = payload(
        json!([{"n":1,"s":"Физика","r":"301"},{"n":2,"s":"История"},{"n":3,"s":"Химия"},{"n":4,"s":"Обествознание"}]),
    );
    let new = payload(
        json!([{"n":1,"s":"Физика","r":"352"},{"n":2,"s":"История","x":1},{"n":3,"s":"Биология","c":"текст; вместо: Химия"},{"n":4,"s":"Обществознание"}]),
    );
    let today = at(0, 0).date();
    let lines = changes::lines(&old, &new, today);
    assert_eq!(
        lines,
        vec![
            (today, "вт, 29 сентября: 1 пара переехала в каб. 352".into()),
            (today, "вт, 29 сентября: отменили 2 пару: История".into()),
            (
                today,
                "вт, 29 сентября: замена 3 пары: Химия → Биология".into()
            )
        ]
    );
    let mut old = payload(json!([{"n":1,"s":"Физика","gr":"А, Б, В"}]));
    old.kind = "teacher".into();
    let mut new = payload(json!([{"n":1,"s":"Физика","gr":"А/1, А/2"}]));
    new.kind = "teacher".into();
    assert_eq!(
        changes::lines(&old, &new, today),
        vec![(
            today,
            "вт, 29 сентября: убрали 1 пару (Б, В): Физика".into()
        )]
    );
    new.days[0].un = "missing".into();
    new.days[0].ug.insert("Б".into());
    assert_eq!(
        changes::lines(&old, &new, today),
        vec![(today, "вт, 29 сентября: убрали 1 пару (В): Физика".into())]
    );
}

#[test]
fn alarms_do_not_overlap_and_survive_restart() {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let old = payload(
        json!([{"n":1,"s":"Право","u":"https://my.mts-link.ru/example","o":1,"r":"12"},{"n":2,"s":"Физика"},{"n":4,"s":"Биология","u":"https://example.org"}]),
    );
    let mut jobs = vec![];
    let time = at(8, 41);
    let mut reminders = Reminders::load(dir, time);
    let mut record = sub();
    record["changes"] = json!(false);
    reminders.collect([&record], None, &old, time, &mut jobs);
    reminders.save(dir, time);
    assert_eq!(jobs.len(), 1);
    let msg = &jobs[0].payload["notification"];
    assert_eq!(msg["data"]["who"], "group:a");
    assert_eq!(msg["title"], "09:00 — Право");
    assert_eq!(msg["body"], "Онлайн, комната 12. 1 пара");
    assert_eq!(msg["data"]["join"], "https://my.mts-link.ru/example");
    assert_eq!(jobs[0].deadline, Some(at(9, 0)));
    jobs.clear();
    let mut after = Reminders::load(dir, time);
    after.collect([&record], None, &old, time, &mut jobs);
    assert!(jobs.is_empty());
    let cancelled = payload(json!([{"n":1,"s":"Право","x":1}]));
    after.collect([&record], Some(&old), &cancelled, at(8, 45), &mut jobs);
    assert_eq!(
        jobs.pop().unwrap().payload["notification"]["title"],
        "Пару отменили — Право"
    );
    after.collect([&record], None, &old, at(10, 20), &mut jobs);
    assert!(jobs.is_empty());
    after.collect([&record], None, &old, at(14, 0), &mut jobs);
    assert_eq!(jobs.len(), 1);
    assert!(
        jobs[0].payload["notification"]["data"]
            .get("join")
            .is_none()
    );
}

#[test]
fn digest_uses_the_earliest_bell_and_skips_unread_rows() {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let mut classes =
        payload(json!([{"n":1,"s":"Право"},{"n":2,"s":"Физика","sn":"Физ.","o":1,"r":"2"}]));
    classes.days[0].d = at(0, 0).date() + Delta::days(1);
    classes.days[0].bl = Map::from([
        (1, ["10:00".into(), "11:30".into()]),
        (2, ["08:20".into(), "09:50".into()]),
    ]);
    let mut jobs = vec![];
    let time = at(20, 0);
    let mut reminders = Reminders::load(dir, time);
    classes.days[0].un = "missing".into();
    reminders.collect([&sub()], None, &classes, time, &mut jobs);
    assert!(jobs.is_empty());
    classes.days[0].un.clear();
    reminders.collect([&sub()], None, &classes, time, &mut jobs);
    assert_eq!(jobs.len(), 1);
    assert_eq!(jobs[0].payload["notification"]["data"]["who"], "group:a");
    assert_eq!(
        jobs[0].payload["notification"]["title"],
        "ср, 30 сентября · к 2-й паре"
    );
    assert_eq!(
        jobs[0].payload["notification"]["body"],
        "Физ., 08:20, онлайн · 2"
    );
    reminders.save(dir, time);
    Reminders::load(dir, time).collect([&sub()], None, &classes, time, &mut jobs);
    assert_eq!(jobs.len(), 1);
}

#[test]
fn snapshot_and_exam_updates_respect_quiet_hours_and_audience() {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let config = Config::for_push_test(dir.into());
    let mut record = sub();
    record["remind"] = json!(0);
    record["digest"] = json!(0);
    write_json(dir, "push.json", &json!({"subs":[record]})).unwrap();
    write_json(dir, "exams.json", &json!({"rows":[]})).unwrap();
    snapshot(dir, "101");
    let mut worker = Worker::new(dir, at(6, 25));
    assert!(worker.tick(&config, at(6, 25)).unwrap().jobs.is_empty());
    snapshot(dir, "220");
    assert!(worker.tick(&config, at(6, 26)).unwrap().jobs.is_empty());
    assert_eq!(load_held(dir).len(), 1);
    let mut worker = Worker::new(dir, at(7, 0));
    let jobs = worker.tick(&config, at(7, 0)).unwrap().jobs;
    assert_eq!(jobs.len(), 1);
    assert_eq!(
        jobs[0].payload["notification"]["body"],
        "вт, 29 сентября: 1 пара переехала в каб. 220"
    );
    assert!(load_held(dir).is_empty());
    let event = json!({"time":"12:30","title":"Физика","links":["https://example.org"],"audience":["group:a","teacher:test"]});
    let row = json!({"group":"А","date":at(0,0).date(),"events":[event],"parts":[{"text":"Физика","place":"12:30"}]});
    write_json(dir, "exams.json", &json!({"rows":[row]})).unwrap();
    let jobs = worker.tick(&config, at(7, 0)).unwrap().jobs;
    assert_eq!(jobs.len(), 1);
    let notification = &jobs[0].payload["notification"];
    assert_eq!(notification["title"], "Ссылка на экзамен");
    assert!(
        notification["navigate"]
            .as_str()
            .unwrap()
            .ends_with("/tested/#exams")
    );
    assert_eq!(notification["data"]["who"], "group:a");
    assert!(worker.tick(&config, at(7, 1)).unwrap().jobs.is_empty());
}

#[test]
fn missing_groups_wait_an_hour_and_recovery_clears_the_flags() {
    let today = at(0, 0).date();
    let mut record = sub();
    record["extras"] = json!({"b":"Б","c":"В"});
    let mut jobs = vec![];
    let mut missing = Map::from([(("group".into(), "a".into()), Instant::now())]);
    assert_eq!(
        missing_notices(&missing, &mut record, today, &mut jobs),
        (true, false)
    );
    let earlier = Instant::now() - Duration::from_secs(3601);
    for id in ["a", "b", "c"] {
        missing.insert(("group".into(), id.into()), earlier);
    }
    assert_eq!(
        missing_notices(&missing, &mut record, today, &mut jobs),
        (true, true)
    );
    assert_eq!(jobs.len(), 2);
    assert_eq!(record["extras_gone"], json!(["b", "c"]));
    assert_eq!(
        jobs[1].payload["notification"]["navigate"],
        format!("{}/tested/?gone=1&who=group%3Aa", messages::origin())
    );
    jobs.clear();
    assert_eq!(
        missing_notices(&missing, &mut record, today, &mut jobs),
        (true, false)
    );
    assert!(jobs.is_empty());
    let mut expired = record.clone();
    assert_eq!(
        missing_notices(&missing, &mut expired, today + Delta::days(14), &mut jobs),
        (false, true)
    );
    assert_eq!(
        missing_notices(&Map::new(), &mut record, today, &mut jobs),
        (true, true)
    );
    assert_eq!(record["extras_gone"], json!([]));
    assert!(record.get("gone").is_none());
}

#[test]
fn the_push_window_excludes_neighbour_and_vertical_shifts() {
    let today = at(0, 0).date();
    let mut old = crate::Snapshot {
        dates: (0..4).map(|offset| today + Delta::days(offset)).collect(),
        ..Default::default()
    };
    for column in 0..4 {
        let id = format!("g{column}");
        old.groups.push(crate::Group {
            column,
            name: id.clone(),
            id: id.clone(),
        });
        let rows: Vec<_> = (1..=2)
            .map(|number| crate::Lesson {
                number,
                subject: format!("Предмет {column} {number}"),
                room: Some("201".into()),
                ..Default::default()
            })
            .collect();
        old.schedule.insert(
            id,
            old.dates.iter().map(|&day| (day, rows.clone())).collect(),
        );
    }
    let mut new = old.clone();
    for day in [today + Delta::days(2), today] {
        new.schedule["g0"].insert(day, old.schedule["g1"][&day].clone());
        new.schedule["g1"].insert(day, old.schedule["g2"][&day].clone());
        let found = shift::suspects(&new, &old, today);
        if day == today {
            assert_eq!(found, Set::from(["g0".into(), "g1".into()]))
        } else {
            assert!(found.is_empty())
        }
    }
    let mut vertical = old.clone();
    for item in vertical.schedule["g3"].values_mut().flatten() {
        item.number += 1;
    }
    assert_eq!(
        shift::suspects(&vertical, &old, today),
        Set::from(["g3".into()])
    );
}

#[test]
fn changes_fit_one_message_and_keep_days_aligned() {
    let today = at(0, 0).date();
    let lines = (0..8)
        .map(|i| {
            (
                today + Delta::days(i / 4),
                format!("{} \n {}", i, "Я".repeat(900)),
            )
        })
        .collect();
    let job = messages::changes(&sub(), &lines, at(12, 0));
    assert!(job.payload.to_string().len() <= 3000);
    let note = &job.payload["notification"];
    let rows = note["body"].as_str().unwrap();
    assert_eq!(
        rows.lines().count(),
        note["data"]["days"].as_array().unwrap().len()
    );
    assert!(rows.starts_with("0 Я"));
    assert_eq!(job.ttl, 36 * 3600);
}

#[test]
fn new_bells_and_parallel_classes_share_one_notification() {
    let mut classes = payload(json!([
        {"n":1,"s":"Язык, немецкий","r":"55/1"},
        {"n":1,"s":"Язык, английский","r":"467"},
        {"n":1,"s":"Физика","x":1}
    ]));
    classes.days[0]
        .bl
        .insert(1, ["08:20".into(), "09:50".into()]);
    let tmp = tempfile::tempdir().unwrap();
    let time = at(8, 0);
    let mut reminders = Reminders::load(tmp.path(), time);
    let mut jobs = vec![];
    let second = json!({"remind":20,"endpoint":"https://fcm.googleapis.com/fcm/send/testing2"});
    reminders.collect([&sub(), &second], None, &classes, time, &mut jobs);
    assert_eq!(jobs.len(), 2);
    let message = &jobs[0].payload["notification"];
    assert_eq!(message["title"], "08:20 — Язык: немецкий / английский");
    assert!(
        message["body"]
            .as_str()
            .unwrap()
            .contains("Отменена — Физика")
    );
    assert_eq!(jobs[1].deadline, Some(at(8, 20)));
}
