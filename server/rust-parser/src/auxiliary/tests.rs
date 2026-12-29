use super::*;
use crate::{Group, Lesson, groups::gid};
use chrono::Duration;

fn time(hm: &str) -> LocalTime {
    format!("2026-12-21T{hm}:00+07:00").parse().unwrap()
}

fn sample() -> Snapshot {
    let day = time("10:00").date_naive();
    let mut snap = Snapshot {
        dates: vec![day],
        ..Default::default()
    };
    let id = gid("А-123/2");
    snap.groups.push(Group {
        id: id.clone(),
        name: "А-123/2".into(),
        column: 4,
    });
    snap.schedule.entry(id).or_default().insert(
        day,
        ["Биология", "Физика.", "Физика"]
            .into_iter()
            .enumerate()
            .map(|(i, subject)| Lesson {
                number: (i + 1) as u8,
                subject: subject.into(),
                teachers: vec!["Вектор Виктор Владимирович".into()],
                ..Default::default()
            })
            .collect(),
    );
    snap
}

#[test]
fn startup_night_retry_and_periodic_jobs_do_not_repeat() {
    let mut state = State::default();
    let hours = [6, 23];
    let none = [false; 4];
    assert_eq!(
        state.due(time("06:07"), hours, 2),
        [true, false, false, false]
    );
    assert_eq!(state.due(time("06:07"), hours, 30), none);
    assert_eq!(
        state.due(time("06:07"), hours, 35),
        [false, true, false, false]
    );
    assert_eq!(
        state.due(time("06:07"), hours, 45),
        [false, false, true, false]
    );
    assert_eq!(
        state.due(time("06:12"), hours, 360),
        [false, true, false, false]
    );
    assert_eq!(
        state.due(time("06:23"), hours, 960),
        [false, false, true, false]
    );
    assert_eq!(
        state.due(time("06:37"), hours, 1800),
        [false, false, false, true]
    );
    assert_eq!(state.due(time("06:53"), hours, 2760), none);
    state.calendar_failed = true;
    assert_eq!(state.due(time("07:37"), hours, 6000), none);
    assert_eq!(
        state.due(time("07:53"), hours, 6600),
        [false, false, true, false]
    );
    assert_eq!(
        state.due(time("09:37"), hours, 12600),
        [false, false, false, true]
    );
    let mut night = State::default();
    assert_eq!(night.due(time("03:07"), hours, 60), none);
    assert_eq!(night.due(time("06:00"), hours, 10800), none);
}

#[test]
fn last_exportable_tab_wins() {
    let tabs = serde_json::from_value(json!([
        {"title":"Пересдачи","gid":"1","hidden":false},
        {"title":"ПЕРЕСДАЧИ","gid":"2","hidden":false},
        {"title":"пересдачи","gid":"3","hidden":true},
        {"title":"пересдачи","gid":null,"hidden":false},
        {"title":"группы","gid":"4","hidden":false}
    ]))
    .unwrap();
    assert_eq!(last_visible(tabs, "пересдач").unwrap().1, "2");
}

#[test]
fn calendar_keeps_timestamp_and_reads_by_stable_id() {
    let dir = tempfile::tempdir().unwrap();
    let dir = dir.path();
    let snapshot = sample();
    let now = time("09:00");
    let csv = "месяц,декабрь,январь,\nдата,21-27,28-3,4-10\nА-123/1-2,::,ПП,??\nБ-2,=,,";
    let data = calendar_payload("График", csv.into(), &snapshot, now.date_naive()).unwrap();
    update(dir, "calendar.json", data.clone(), Some(now)).unwrap();
    update(dir, "calendar.json", data, Some(now + Duration::hours(2))).unwrap();
    let saved: Value = read(dir, "calendar.json").unwrap();
    assert_eq!(saved["updated"], "2026-12-21T02:00:00+00:00");
    let id = gid("А-123/2");
    assert_eq!(saved["groups"][&id]["2026-12-21"], "session");
    let marks = calendar(dir, &snapshot);
    assert!(!marks[&id].contains_key(&now.date_naive()));
    assert_eq!(marks[&id][&now.date_naive().succ_opt().unwrap()], "session");
    assert!(
        calendar_payload("График", "не тот лист".into(), &snapshot, now.date_naive()).is_none()
    );
}

#[test]
fn retakes_expire_and_ambiguous_teachers_are_not_guessed() {
    let day = time("10:00").date_naive();
    let mut snapshot = sample();
    let csv =
        "График пересдач декабрь 2026 г.,,,\nФИО,Дата,Время,Кабинет\nВектор В.В.,21.12,16.00,200";
    let tab = Some(("пересдачи", csv));
    let payload = retakes::payload(tab, day, Some(&snapshot)).unwrap();
    let row = &payload["rows"][0];
    assert_eq!(row["teacher_id"], gid("Вектор Виктор Владимирович"));
    assert_eq!(row["subjects"], json!(["Физика", "Биология"]));
    assert_eq!(row["slots"][0]["from"], "2026-12-21");
    assert_eq!(row["slots"][0]["to"], "2026-12-21");
    snapshot.schedule[0].get_mut(&day).unwrap()[0]
        .teachers
        .push("Вектор Вадим Валерьевич".into());
    let another = retakes::payload(tab, day, Some(&snapshot)).unwrap();
    assert!(another["rows"][0]["teacher_id"].is_null());
    let later = day + Duration::days(33);
    assert_eq!(
        retakes::payload(tab, later, None).unwrap(),
        retakes::payload(None, later, None).unwrap()
    );
    assert!(retakes::payload(Some(("пересдачи", "пусто")), day, None).is_err());
}

#[test]
fn links_include_subgroups_and_full_teacher_and_skip_legacy_or_old_events() {
    let day = time("10:00").date_naive();
    let snapshot = sample();
    let csv = "Группа,21.12.2026,\n,Предмет,Аудитория\nА-123 и Б-555,Физика,9-20\n,Вектор В.В.,https://example.org/a.\n,https://example.org/a,";
    let data = exams::payload(Some(csv.into()), day, Some(&snapshot)).unwrap();
    let row = &data["rows"][0]["events"][0];
    assert_eq!(row["links"], json!(["https://example.org/a"]));
    let empty = json!({"v":1,"rows":[]});
    let found = new_links(&empty, &data, day);
    assert_eq!(found.len(), 1);
    let link = &found[0];
    assert_eq!(link.day, day);
    assert_eq!(link.time, "09:20");
    assert_eq!(link.title, "Физика");
    for name in ["А-123", "А-123/2", "Б-555"] {
        assert!(link.audience.contains(&format!("group:{}", gid(name))));
    }
    for name in ["Вектор В.В.", "Вектор Виктор Владимирович"] {
        assert!(link.audience.contains(&format!("teacher:{}", gid(name))));
    }
    let mut old = data.clone();
    old["rows"][0].as_object_mut().unwrap().remove("events");
    assert!(new_links(&old, &data, day).is_empty());
    let next = exams::payload(Some(csv.replace("org/a", "org/b")), day, Some(&snapshot)).unwrap();
    assert_eq!(new_links(&data, &next, day).len(), 1);
    assert!(new_links(&data, &next, day.succ_opt().unwrap()).is_empty());
    assert_eq!(
        exams::payload(Some(csv.into()), day.succ_opt().unwrap(), None).unwrap(),
        empty
    );
    assert!(exams::payload(Some("пусто".into()), day, None).is_err());
}

#[tokio::test]
async fn local_book_keeps_last_valid_files_and_recovers() {
    use axum::{Router, extract::Query, http::StatusCode, routing::get};
    use std::sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    };

    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let revision = Arc::new(AtomicUsize::new(0));
    let version = revision.clone();
    let app=Router::new()
        .route("/tabs",get(||async {
            axum::Json(json!({"sheets":[
                {"properties":{"title":"График пересдач","sheetId":1}},
                {"properties":{"title":"График промежуточной аттестации","sheetId":2}},
                {"properties":{"title":"Календарный график","sheetId":3}},
                {"properties":{"title":"Преподаватели 21.-26.12","sheetId":4}}
            ]}))
        }))
        .route("/export",get(move|Query(query):Query<crate::Map<String,String>>|async move{
            let version=version.load(Ordering::Relaxed);
            let text=match (query["gid"].as_str(),version) {
                ("1",1)=>return (StatusCode::SERVICE_UNAVAILABLE,String::new()),
                ("2"|"3",1)=>"неверный лист".into(),
                ("1",_)=>format!("График пересдач декабрь 2026 г.,,,\nФИО,Дата,Время,Кабинет\nВектор В.В.,21.12,16.00,20{version}"),
                ("2",_)=>format!("Группа,21.12.2026,\n,Предмет,Аудитория\nА-123,Физика,9-20\n,Вектор В.В.,https://example.org/{version}"),
                ("3",_)=>"месяц,декабрь,январь,\nдата,21-27,28-3,4-10\nА-123/1-2,::,ПП,".into(),
                ("4",_)=>"Преподаватель,Пара,Время,21.12.2026\nЛектор,1,,Биология\n,,,А-123/2\n,2,,Физика\n,,,А-123/2".into(),
                _=>unreachable!()
            };
            (StatusCode::OK,text)
        }));
    let socket = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let mut book = Book::new(dir).unwrap();
    book.local(socket.local_addr().unwrap());
    let server = tokio::spawn(async move { axum::serve(socket, app).await.unwrap() });
    let snapshot = sample();
    let day = snapshot.dates[0];
    let mut state = State::default();
    let file = |name| read::<Value>(dir, name).unwrap();
    let all = || ["retakes.json", "exams.json", "calendar.json"].map(file);
    let hours = [6, 23];
    state
        .tick(
            dir,
            &mut book,
            Some(&snapshot),
            true,
            time("06:00"),
            hours,
            46,
        )
        .await;
    let before = all();
    assert_eq!(before[0]["rows"][0]["room"], "200");
    assert_eq!(
        before[1]["rows"][0]["events"][0]["links"][0],
        "https://example.org/0"
    );
    assert_eq!(before[2]["sheet"], "Календарный график");
    revision.store(1, Ordering::Relaxed);
    for at in ["06:07", "06:12", "06:23"] {
        state
            .tick(dir, &mut book, Some(&snapshot), true, time(at), hours, 120)
            .await;
    }
    assert_eq!(all(), before);
    assert!(state.calendar_failed);
    assert!(state.network_since.is_some());
    let requested = crate::Set::from([day]);
    let pairs = evidence(&mut book, day, &requested, deadline())
        .await
        .unwrap();
    assert_eq!(pairs[&day].len(), 2);
    save(dir, "crosscheck.json", &json!([["А-123/2", day]])).unwrap();
    state
        .tick(
            dir,
            &mut book,
            Some(&snapshot),
            false,
            time("06:37"),
            hours,
            120,
        )
        .await;
    assert_eq!(file("crosscheck.json"), json!([["А-123/2", day]]));
    revision.store(2, Ordering::Relaxed);
    for at in ["06:53", "07:07", "07:12", "09:37"] {
        state
            .tick(dir, &mut book, Some(&snapshot), true, time(at), hours, 120)
            .await;
    }
    assert_eq!(file("crosscheck.json"), json!([]));
    assert!(!state.calendar_failed);
    assert!(state.network_since.is_none());
    let after = all();
    assert_eq!(after[0]["rows"][0]["room"], "202");
    assert_eq!(new_links(&before[1], &after[1], day).len(), 1);
    assert_eq!(after[2], before[2]);
    server.abort();
}
