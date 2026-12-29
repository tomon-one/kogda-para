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
