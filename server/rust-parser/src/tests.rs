use super::*;
use chrono::NaiveDate;

#[test]
fn probe_keeps_a_partial_day_separate_from_published_dates() {
    let rows = [
        ",,Дисциплина Преподаватель А-1,,,Ауд.,Дисциплина Преподаватель А-2,,,Ауд.,Дисциплина Преподаватель А-3,,,Ауд.,Дисциплина Преподаватель А-4,,,Ауд.",
        "21.12.2026,1,Рисунок,,,,Право,,,,Право,,,,Право",
        ",9-00-10.30",
        "22.12.2026,1,Право,,,,Право",
        ",9-00-10.30",
        "23.12.2026,1,Право",
        ",9-00-10.30",
        "24.12.2026,1",
        ",9-00-10.30",
    ].map(|r| r.split(',').map(str::to_string).collect());
    let snap = schedule::parse(fixture_request(&rows), &mut Set::new()).unwrap();
    let [first, half, partial, empty] = snap.dates[..] else {
        panic!("ждали четыре дня")
    };
    assert_eq!(snap.probe(half), Some((first, half, 0)));
    assert_eq!(snap.probe(partial), Some((first, half, 1)));
    assert_eq!(snap.probe(empty), Some((first, half, 0)));
    let (busy, max) = snap.filling();
    assert_eq!(
        snap.published(Some(partial), &busy, max),
        &[first, half, partial]
    );
}

fn fixture_request(rows: &[Vec<String>]) -> Request {
    // Здесь только простые поля, без запятых и кавычек.
    let text = rows
        .iter()
        .map(|row| row.join(","))
        .collect::<Vec<_>>()
        .join("\n");
    Request {
        text,
        sheet_title: "расписание".into(),
        gid: Some("42".into()),
        around: None,
        previous: None,
        teacher_pairs: Days::new(),
        request_teacher_pairs: false,
        limits: Limits {
            min_groups: 1,
            min_dates: 1,
            min_lessons: 1,
            ..Default::default()
        },
    }
}

#[test]
fn lesson_links_keep_path_and_explicit_classroom() {
    let url = "https://example.invalid/j/Ab(c)?X=Y";
    for (open, close) in [("«", "»"), ("(", ")"), ("\"", "\""), ("", "")] {
        let link = format!("{open}{}{close}", url.replace("https", "Https"));
        let item = cells::lesson(1, "", &link, "").unwrap();
        assert_eq!(item.url.as_deref(), Some(url));
        assert!(item.online && item.room.is_none() && item.note.is_none());
        let item = cells::lesson(1, &link, "", "").unwrap();
        assert_eq!(item.subject, "Занятие онлайн");
        assert_eq!(item.url.as_deref(), Some(url));
    }
    for (room, expected) in [("269", Some("269")), ("0", None), ("1", None)] {
        let text = format!("Физика (Пр) преподаватель онлайн, студенты в кабинете {room}\n{url}");
        let item = cells::lesson(1, &text, "", "").unwrap();
        assert_eq!(item.subject, "Физика");
        assert_eq!(item.room.as_deref(), expected);
        assert!(!item.online && item.url.as_deref() == Some(url));
    }
}

#[test]
fn subgroup_markers_apply_to_one_side_regardless_of_case() {
    for (marker, cancelled) in [("отмена 279", true), ("онлайн 12", false)] {
        for (room, i) in [(format!("403/{marker}"), 1), (format!("{marker}/403"), 0)] {
            let items = cells::at(
                1,
                "Английский (Пр)/Немецкий (Пр)",
                &room,
                "Луч Л.Л./Факел Ф.Ф.",
            );
            assert_eq!(items.len(), 2);
            assert_eq!(items[i].cancelled, cancelled);
            assert_eq!(items[i].online, !cancelled);
            assert_eq!(
                items[i].room.as_deref(),
                Some(if cancelled { "279" } else { "12" })
            );
            let other = &items[1 - i];
            assert_eq!(other.room.as_deref(), Some("403"));
            assert!(!other.cancelled && !other.online);
        }
    }
}

#[test]
fn explicit_substitute_can_also_teach_the_original_subject() {
    let rows = [
        ",,Дисциплина Преподаватель А-1,,,Ауд.",
        "11.01.2027,1,Физика (Пр) ЗАМЕНА Химия (Лек),,,403",
        ",8.20-9.50,Кварц К.К./Пиксель П.П.",
        ",2,Физика (Пр),,,404",
        ",10.00-11.30,Пиксель П.П.",
        ",3,Физика (Пр) ЗАМЕНА Химия (Лек),,,403",
        ",11.50-13.20,Пиксель П.П.",
    ]
    .map(|r| r.split(',').map(str::to_string).collect());
    let snap = schedule::parse(fixture_request(&rows), &mut Set::new()).unwrap();
    let items = &snap.schedule["a-1"][&snap.dates[0]];
    assert_eq!(items[0].teachers, ["Пиксель П.П."]);
    assert!(items[2].teachers.is_empty());
}

#[test]
fn common_link_and_number_do_not_merge_online_and_classroom() {
    let rows = [
        ",,Дисциплина Преподаватель А-1,,,Ауд.,Дисциплина Преподаватель А-2,,,Ауд.",
        "11.01.2027,1,Рисунок,,,онлайн 55 https://example.invalid/j,Рисунок,,,55 https://example.invalid/j",
        ",8.20-9.50,Факел Ф.Ф.,,,,Факел Ф.Ф.",
    ].map(|r| r.split(',').map(str::to_string).collect());
    let snap = schedule::parse(fixture_request(&rows), &mut Set::new()).unwrap();
    let index = api_schedule::teachers::Index::new(&snap);
    let mut ctx = api_schedule::Context::from_snapshot(snap, String::new(), String::new());
    let (busy, fullest) = ctx.prepare();
    let query = serde_json::from_value(serde_json::json!({
        "group": "fakel-f-f", "today": "2027-01-11", "start": "2027-01-11", "days": 1, "marks": true
    }))
    .unwrap();
    let response = index.answer(&ctx, &query, &busy, fullest, || None);
    let items = response["days"][0]["l"].as_array().unwrap();
    assert_eq!(items.len(), 2);
    assert_eq!(items[0]["gr"], "А-1");
    assert_eq!(items[0]["o"], 1);
    assert_eq!(items[1]["gr"], "А-2");
    assert!(items[1].get("o").is_none());
}

#[test]
fn old_and_new_bells_can_coexist_in_the_same_export() {
    let mut rows = vec![vec![
        "".into(),
        "".into(),
        "Дисциплина Преподаватель А-1".into(),
        "".into(),
        "".into(),
        "Ауд.".into(),
    ]];
    for (date, times) in [
        ("31.12.2026", vec!["9-00-10.30"]),
        (
            "04.01.2027",
            vec![
                "8.20 – 9.50",
                "10:00–11:30",
                "11.50–13.20",
                "13.30–15.00",
                "15.20–16.50",
                "17.00–18.30",
                "18.40 — 20.10",
            ],
        ),
    ] {
        for (i, time) in times.iter().enumerate() {
            rows.push(vec![
                if i == 0 { date.into() } else { String::new() },
                (i + 1).to_string(),
                "Рисунок".into(),
            ]);
            rows.push(vec![String::new(), time.to_string()]);
        }
    }
    let snap = schedule::parse(fixture_request(&rows), &mut Set::new()).unwrap();
    let old = snap.dates[0];
    let new = snap.dates[1];
    assert_eq!(snap.bells[&old][&1], ["09:00", "10:30"]);
    assert_eq!(snap.bells[&new][&7], ["18:40", "20:10"]);
    assert_eq!(snap.schedule["a-1"][&new].last().unwrap().number, 7);
    assert_eq!(snap.places[&new].row, 4);
    assert_eq!(input::date("٠٤.٠١.٢٠٢٧").unwrap(), Some(new));
}

#[test]
fn disputed_short_day_requires_exclusive_teacher_evidence() {
    let day = NaiveDate::from_ymd_opt(2026, 12, 26).unwrap();
    let n = 31;
    let width = 2 + n * 4;
    let mut head = vec![String::new(); width];
    let mut labels = vec![String::new(); width];
    let mut staff = vec![String::new(); width];
    let mut names = vec![String::new(); width];
    let mut lessons = vec![String::new(); width];
    lessons[0] = "26.12.2026".into();
    lessons[1] = "1".into();
    for i in 0..n {
        let c = 2 + i * 4;
        head[c] = format!("Дисциплина Преподаватель Г-{i}");
        head[c + 3] = "Ауд.".into();
        labels[c] = "Дисциплина".into();
        staff[c] = "Преподаватель".into();
        names[c] = format!("Г-{}", (i + 1) % n);
        lessons[c] = format!("Предмет {i:02}");
    }
    let rows = vec![head, labels, staff, names, lessons];
    for (count, contradiction, expected_unread) in [(23, false, 0), (20, false, n), (23, true, n)] {
        let mut req = fixture_request(&rows);
        req.limits.min_lessons = 0;
        let mut evidence: Vec<_> = (0..count)
            .map(|i| TeacherPair {
                group: format!("Г-{}", i + 1),
                number: 1,
                subject: format!("Предмет {i:02} (Пр)"),
            })
            .collect();
        if contradiction {
            evidence[0].subject = "Предмет 01".into();
        }
        req.teacher_pairs.insert(day, evidence);
        let snap =
            schedule::parse(req, &mut Set::new()).unwrap_or_else(|e| panic!("{}", e.message));
        assert_eq!(snap.unread.len(), expected_unread);
        if expected_unread == 0 {
            assert_eq!(snap.schedule["g-1"][&day][0].subject, "Предмет 00");
        }
    }
}

#[test]
fn csv_preserves_sheet_positions_and_rejects_malformed_input() {
    let rows = input::read_csv("\u{feff}\r\n\"Строка 1\r\nСтрока 2\",\"А\"\"Б\"\n").unwrap();
    assert!(rows[0].is_empty());
    assert_eq!(rows[1], ["Строка 1\r\nСтрока 2", "А\"Б"]);
    assert_eq!(input::read_csv("А\rБ").unwrap_err().kind, "Error");
    let last = "я".repeat(131_072);
    assert!(input::read_csv(&last).is_ok());
    assert_eq!(
        input::read_csv(&(last + "я")).unwrap_err().message,
        "field larger than field limit (131072)"
    );
}

#[test]
fn repeated_header_without_a_group_id_preserves_the_refusal() {
    let rows = [
        ["", "", "Дисциплина Преподаватель А", "", "", "Ауд."],
        ["", "", "Дисциплина", "", "", ""],
        ["", "", "Преподаватель", "", "", ""],
        ["", "", "(А)", "", "", ""],
        ["26.12.26", "1", "ОБЖ", "", "", ""],
    ]
    .into_iter()
    .map(|r| r.into_iter().map(String::from).collect())
    .collect::<Vec<_>>();
    let err = schedule::parse(fixture_request(&rows), &mut Set::new())
        .err()
        .unwrap();
    assert_eq!(err.kind, "ValueError");
    assert_eq!(err.message, "группа '' не даёт непустого идентификатора");
}
