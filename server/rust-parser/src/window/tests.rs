use super::*;
use crate::{Group, Lesson, Map, Place};
use chrono::Duration;

fn sample(n: usize, count: i64) -> Snapshot {
    let date: Date = "2026-12-14".parse().unwrap();
    let mut snap = Snapshot {
        dates: (0..count).map(|i| date + Duration::days(i)).collect(),
        ..Default::default()
    };
    for i in 0..n {
        let id = format!("g-{i}");
        snap.groups.push(Group {
            name: format!("Г-{i}"),
            id: id.clone(),
            column: i * 4,
        });
        let rows = snap.schedule.entry(id).or_default();
        for day in &snap.dates {
            rows.insert(
                *day,
                (1..=3)
                    .map(|number| Lesson {
                        number,
                        subject: format!("Предмет {i}"),
                        room: Some(format!("{}", i + 100)),
                        ..Default::default()
                    })
                    .collect(),
            );
        }
    }
    snap
}

#[test]
fn common_lecture_or_distant_draft_is_not_a_short_shift() {
    let mut current = sample(2, 2);
    let day = current.dates[1];
    for (id, rows) in &mut current.schedule {
        for ls in rows.values_mut() {
            for l in ls {
                l.subject = format!("{id} {}", l.number);
                l.teachers.push("Преподаватель".into());
            }
        }
    }
    let moved = current.schedule[0].remove(&day).unwrap();
    current.schedule[1].insert(day, moved.clone());
    let mut needed = Set::new();
    let earlier = day - Duration::days(15);
    assert!(!short_shift::check(&mut current, None, earlier, &Days::new(), &mut needed).unwrap());
    current.groups[0].name = "Г-10/1".into();
    current.groups[1].name = "Г-10/2".into();
    assert!(!short_shift::check(&mut current, None, day, &Days::new(), &mut needed).unwrap());
    current.groups[1].name = "Г-11/1".into();
    let first = current.dates[0];
    current.schedule[1].get_mut(&first).unwrap()[0] = moved[0].clone();
    assert!(!short_shift::check(&mut current, None, day, &Days::new(), &mut needed).unwrap());
    assert!(needed.is_empty() && current.unread.is_empty());
    assert_eq!(current.schedule[1][&day], moved);
}

#[test]
fn previous_columns_and_history_have_different_thresholds() {
    let before = sample(9, 1);
    let mut after = sample(9, 1);
    for i in 0..6 {
        after.schedule[i] = before.schedule[i + 1].clone();
        assert_eq!(
            shift::check(&after, Some(&before), None, false).is_err(),
            i >= 2
        );
        assert_eq!(
            shift::check(&after, Some(&before), None, true).is_err(),
            i >= 5
        );
    }
    assert!(
        matches!(shift::check(&after,Some(&before),None,false),Err(f) if f.kind=="ChangedAgainstPrevious")
    );
}

#[test]
fn vertical_shift_in_one_column_warns_and_two_refuse() {
    let before = sample(4, 3);
    let mut after = sample(4, 3);
    for day in after.schedule[0].values_mut() {
        for l in day {
            l.number += 1;
        }
    }
    assert_eq!(
        shift::check(&after, Some(&before), None, false)
            .unwrap()
            .len(),
        1
    );
    for day in after.schedule[1].values_mut() {
        for l in day {
            l.number += 1;
        }
    }
    assert!(shift::check(&after, Some(&before), None, false).is_err());
    after.groups[1].column = after.groups[0].column;
    assert_eq!(
        shift::check(&after, Some(&before), None, false)
            .unwrap()
            .len(),
        1
    );
}

#[test]
fn erased_days_require_a_date_and_calendar_does_not_cancel_exams() {
    let mut old = sample(30, 4);
    let mut current = sample(30, 4);
    let today = old.dates[0];
    let day = old.dates[1];
    for days in current.schedule.values_mut().take(12) {
        days.retain(|d, _| *d == today);
    }
    let calendar = ByGroup::from([("g-0".into(), Days::from([(day, "session".into())]))]);
    let review = gates::review(&old, &current, today, false, &calendar).unwrap();
    assert_eq!(review.losses.len(), 2);
    assert_eq!(
        gates::emptied(&old, &current, today, false, &calendar).len(),
        12
    );
    for kind in ["Экзамен", "Экз", "Экз."] {
        old.schedule[0].get_mut(&day).unwrap()[0].kind = Some(kind.into());
        assert_eq!(
            gates::review(&old, &current, today, false, &calendar)
                .unwrap()
                .losses
                .len(),
            3
        );
    }
    current.dates.remove(1);
    assert!(gates::review(&old, &current, today, false, &calendar).is_err());
    current.dates.push(day);
    for days in current.schedule.values_mut() {
        days.clear();
    }
    let review = gates::review(&old, &current, today, false, &calendar).unwrap();
    assert_eq!(review.empty, old.dates[1..]);
    assert_eq!(review.losses.len(), 4);
}

#[test]
fn lessons_on_new_dates_prevent_an_empty_tail_alert() {
    let old = sample(1, 3);
    let mut current = sample(1, 4);
    let today = old.dates[0];
    current.schedule[0].retain(|day, _| !old.dates.contains(day));
    assert!(gates::emptied(&old, &current, today, false, &ByGroup::new()).is_empty());
    current.schedule[0].clear();
    assert_eq!(
        gates::emptied(&old, &current, today, false, &ByGroup::new()),
        vec![("Г-0".into(), today, 3)]
    );
}

#[test]
fn retyped_day_needs_distinct_positive_evidence() {
    let mut old = sample(42, 1);
    let mut new = sample(42, 1);
    let day = old.dates[0];
    old.places.insert(
        day,
        Place {
            gid: Some("1".into()),
            row: 1,
        },
    );
    new.places.insert(
        day,
        Place {
            gid: Some("1".into()),
            row: 3,
        },
    );
    for days in old.schedule.values_mut() {
        for l in days.get_mut(&day).unwrap() {
            l.subject = "Физика".into();
        }
    }
    for days in new.schedule.values_mut().take(12) {
        days.clear();
    }
    let check = |row, evidence| {
        let mut review = gates::review(&old, &new, day, false, &ByGroup::new()).unwrap();
        let mut needed = Set::new();
        let first = Map::from([("1".into(), Days::from([(day, row)]))]);
        review.check_retyped(&old, &new, &first, &evidence, &mut needed);
        (review.losses.len(), needed.contains(&day))
    };
    assert_eq!(check(1, Days::new()), (1, true));
    assert_eq!(check(2, Days::new()), (1, false));
    let pairs = |groups: usize| {
        (12..12 + groups)
            .flat_map(|i| {
                (1..=2).map(move |number| TeacherPair {
                    number,
                    subject: format!("Предмет {i}"),
                    group: format!("Г-{i}"),
                })
            })
            .collect::<Vec<_>>()
    };
    let duplicates = (0..4).flat_map(|_| pairs(10)).collect();
    assert_eq!(check(1, Days::from([(day, duplicates)])), (1, false));
    assert_eq!(check(1, Days::from([(day, pairs(30))])), (0, false));
    let mut conflict = pairs(30);
    conflict.push(TeacherPair {
        number: 1,
        subject: "Физика".into(),
        group: "Г-0".into(),
    });
    assert_eq!(check(1, Days::from([(day, conflict)])), (1, false));
}

#[test]
fn merged_day_retains_source_bells_and_unread_together() {
    let mut a = sample(1, 3);
    let mut b = sample(1, 3);
    let day = a.dates[1];
    a.schedule[0].remove(&day);
    a.unread.insert("g-0".into(), Days::from([(day, false)]));
    b.places.insert(
        day,
        Place {
            gid: Some("2".into()),
            row: 4,
        },
    );
    b.bells
        .insert(day, Map::from([(1, ["08:20".into(), "09:50".into()])]));
    b.unread.insert("g-0".into(), Days::from([(day, true)]));
    merge::merge(&mut a, b, true).unwrap();
    let part = merge::retain(&a, "второй".into(), "2".into()).unwrap();
    assert_eq!(part.dates, vec![day]);
    assert_eq!(part.schedule[0][&day].len(), 3);
    assert_eq!(part.bells[&day][&1][0], "08:20");
    assert!(part.unread[0][&day]);
}

#[test]
fn partially_filled_day_requires_one_consistent_source() {
    let mut first = sample(2, 1);
    let mut second = first.clone();
    let day = first.dates[0];
    first.schedule[0].clear();
    first
        .bells
        .insert(day, Map::from([(1, ["09:00".into(), "10:30".into()])]));
    second
        .bells
        .insert(day, Map::from([(1, ["08:20".into(), "09:50".into()])]));
    second.places.insert(
        day,
        Place {
            gid: Some("2".into()),
            row: 2,
        },
    );
    let mut conflict = second.clone();
    conflict.schedule[1].get_mut(&day).unwrap()[0].room = Some("402".into());
    assert!(merge::merge(&mut first, conflict, true).is_err());
    merge::merge(&mut first, second, true).unwrap();
    assert_eq!(first.places[&day].gid.as_deref(), Some("2"));
    assert_eq!(first.bells[&day][&1][0], "08:20");
    assert_eq!(first.schedule[0][&day].len(), 3);
}

#[test]
fn empty_frame_does_not_replace_todays_sheet_or_hide_its_loss() {
    let mut old = sample(2, 2);
    let today = old.dates[1];
    old.places.insert(
        today,
        Place {
            gid: Some("2".into()),
            row: 2,
        },
    );
    let header = ",,Дисциплина Преподаватель Г-0,,,Ауд.,Дисциплина Преподаватель Г-1,,,Ауд.";
    let mut request: Window = serde_json::from_value(serde_json::json!({
        "today":today, "checked":"2026-12-15T00:00:00Z", "previous":old,
        "limits":{"min_groups":2,"min_lessons":1,"min_dates":2},
        "sheets":[{"title":"первый","gid":"1",
            "text":format!("{header}\n14.12.2026,1,Право,,,,Право\n,9-00-10.30\n15.12.2026,1\n,9-00-10.30")}],
        "unavailable":[{"title":"второй","gid":"2"}],
        "accepting":false,"cleared_since":{},"calendar":{},"teacher_pairs":{}
    })).unwrap();
    assert!(matches!(
        evaluate(request.clone()).decision,
        Decision::FetchFailed { index: 0 }
    ));
    let mut partial = request.clone();
    partial.sheets[0].text = partial.sheets[0]
        .text
        .replace("15.12.2026,1", "15.12.2026,1,Право");
    assert!(matches!(
        evaluate(partial).decision,
        Decision::FetchFailed { index: 0 }
    ));
    request.unavailable.clear();
    request.sheets.push(Sheet {
        title: "второй".into(),
        gid: Some("2".into()),
        text: "нет заголовка".into(),
    });
    assert!(
        matches!(evaluate(request.clone()).decision, Decision::Rejected {title:Some(t),..} if t == "второй")
    );
    request.sheets[1].text = format!("{header}\n16.12.2026,1,Право,,,,Право\n,9-00-10.30");
    assert!(
        matches!(evaluate(request.clone()).decision, Decision::Rejected {error,..} if error.kind=="SheetNotFound")
    );
    request.sheets.remove(0);
    assert!(
        matches!(evaluate(request.clone()).decision, Decision::Rejected {error,..} if error.kind=="SheetNotFound")
    );
    request.previous.as_mut().unwrap().dates.pop();
    assert!(matches!(evaluate(request).decision, Decision::Pending));
}

#[test]
fn missing_day_must_not_become_known_after_repeated_refresh() {
    let mut previous = sample(2, 1);
    let mut new = sample(2, 1);
    let day = previous.dates[0];
    previous
        .unread
        .insert("g-0".into(), Days::from([(day, false)]));
    for g in &new.groups {
        new.unread.insert(g.id.clone(), Days::from([(day, false)]));
    }
    for days in new.schedule.values_mut() {
        days.clear();
    }
    gates::restore(&mut new, Some(&previous));
    assert!(!new.unread[0][&day]);
    assert!(new.schedule[0].is_empty());
    assert!(new.unread[1][&day]);
    assert_eq!(new.schedule[1], previous.schedule[1]);
}
