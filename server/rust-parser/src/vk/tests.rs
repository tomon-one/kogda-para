use super::*;
use crate::{Group, Lesson, Snapshot, service::write_json, storage::Stored};
use std::{fs, path::Path};

fn now() -> DateTime<Utc> {
    "2027-01-18T01:15:00Z".parse().unwrap()
}

fn sample() -> Snapshot {
    let day = now().date_naive();
    let mut snap = Snapshot {
        sheet_title: "Лист".into(),
        dates: vec![day, day.succ_opt().unwrap()],
        ..Default::default()
    };
    for (i, (group, name)) in [
        ("ТА-1/1", "Вектор Алиса Борисовна"),
        ("ТА-1/2", "Вектор Антон Викторович"),
        ("ТС-2/1", "Атлас К.К."),
        ("ТС-2/3", "Орбита О.О."),
    ]
    .iter()
    .enumerate()
    {
        let id = crate::groups::gid(group);
        snap.groups.push(Group {
            id: id.clone(),
            name: group.to_string(),
            column: i * 4,
        });
        let lesson = Lesson {
            number: 1,
            subject: "Логика".into(),
            room: Some((301 + i).to_string()),
            teachers: vec![name.to_string()],
            ..Default::default()
        };
        let exam = Lesson {
            number: 7,
            subject: "Физика (экзамен)".into(),
            online: true,
            room: Some("11".into()),
            url: Some("https://example.invalid/lesson".into()),
            ..lesson.clone()
        };
        snap.schedule.insert(
            id,
            crate::Days::from([
                (day, vec![lesson.clone(), exam]),
                (day.succ_opt().unwrap(), vec![lesson]),
            ]),
        );
    }
    snap.bells.insert(
        day,
        crate::Map::from([
            (1, ["08:20".into(), "09:50".into()]),
            (7, ["18:40".into(), "20:10".into()]),
        ]),
    );
    snap
}

fn write(dir: &Path, snapshot: Snapshot) {
    write_json(
        dir,
        "snapshot.json",
        &Stored {
            generated: now(),
            snapshot,
        },
    )
    .unwrap();
}

fn bot() -> (tempfile::TempDir, Bot) {
    let temp = tempfile::tempdir().unwrap();
    write(temp.path(), sample());
    let bot = Bot::new(temp.path().into()).unwrap();
    (temp, bot)
}

fn send(bot: &mut Bot, peer: i64, text: &str, payload: Value) -> Reply {
    let msg = json!({"type":"message_new","object":{"message":{"from_id":peer,"peer_id":999,"text":text,"payload":payload.to_string()}}});
    let (to, reply) = bot.handle(&msg, now()).unwrap();
    assert_eq!(to, peer);
    reply
}
fn ask(bot: &mut Bot, text: &str) -> Reply {
    send(bot, 1, text, Value::Null)
}
fn payload(reply: &Reply, row: usize, col: usize) -> Value {
    serde_json::from_str(
        reply.keyboard.as_ref().unwrap()["buttons"][row][col]["action"]["payload"]
            .as_str()
            .unwrap(),
    )
    .unwrap()
}

#[test]
fn ignores_non_user_and_irrelevant_events() {
    let (_temp, mut b) = bot();
    for message in [
        json!({}),
        json!({"from_id":-1,"text":"abc"}),
        json!({"from_id":true,"text":"abc"}),
        json!({"from_id":1,"text":"  ","payload":"{"}),
        json!({"from_id":1,"payload":"[]"}),
        json!(false),
    ] {
        assert!(
            b.handle(
                &json!({"type":"message_new","object":{"message":message}}),
                now()
            )
            .is_none()
        );
    }
    assert!(
        b.handle(
            &json!({"type":"message_reply","object":{"message":{"from_id":1,"text":"abc"}}}),
            now()
        )
        .is_none()
    );
    assert_eq!(ask(&mut b, "начать").text, HELP);
}

#[test]
fn choices_are_private_and_old_buttons_still_work() {
    let (_temp, mut b) = bot();
    let menu = ask(&mut b, "та 1");
    assert_eq!(
        payload(&menu, 0, 1),
        json!({"view":"both","group":"ta-1-2"})
    );
    send(&mut b, 2, "ТС", Value::Null);
    assert!(ask(&mut b, "/3").text.contains("Такой подгруппы"));
    assert!(
        send(&mut b, 2, "/3", Value::Null)
            .text
            .starts_with("ТС-2/3")
    );
    let card = ask(&mut b, "/2");
    assert!(card.text.starts_with("ТА-1/2"));
    assert!(b.offers.is_empty());
    assert!(card.text.contains("1) 08:20–09:50 Логика · каб. 302"));
    assert!(
        card.text
            .contains("7) 18:40–20:10 Физика (экзамен) · онлайн · 11")
    );
    assert!(card.text.contains("https://example.invalid/lesson"));
    let day = send(&mut b, 1, "", payload(&card, 0, 1));
    assert!(day.text.contains("Завтра, вт 19.1"));
    assert!(!day.text.contains("Сегодня"));
    let old = send(&mut b, 1, "", json!({"group":"ta-1","view":"today"}));
    assert!(old.text.contains("Этой группы больше нет"));
    assert!(old.keyboard.is_none());
}

#[test]
fn repeated_event_does_not_restore_an_old_choice() {
    let (_temp, mut b) = bot();
    let event = |id: &str, text: &str| json!({"type":"message_new","event_id":id,"object":{"message":{"from_id":1,"text":text}}});
    let first = event("a", "ТА");
    b.handle(&first, now()).unwrap();
    b.handle(&event("b", "ТС"), now()).unwrap();
    assert!(b.handle(&first, now()).is_none());
    assert!(ask(&mut b, "/1").text.starts_with("ТС-2/1"));
    b.handle(&event("c", "ТА"), now()).unwrap();
    assert!(ask(&mut b, "/1").text.starts_with("ТА-1/1"));
}

#[test]
fn subgroup_requires_a_current_list_of_groups() {
    let (_temp, mut b) = bot();
    assert!(ask(&mut b, "/3").text.contains("группу целиком"));
    ask(&mut b, "ТА");
    b.offers.first_mut().unwrap().1.created -= std::time::Duration::from_secs(120);
    assert!(ask(&mut b, "/3").text.contains("группу целиком"));
    assert!(ask(&mut b, "ТС-2/3").text.starts_with("ТС-2/3"));
}

#[test]
fn choices_expire_and_have_a_hard_limit() {
    let (_temp, mut b) = bot();
    for i in 1..=257 {
        send(&mut b, i, "ТА", Value::Null);
    }
    assert_eq!(b.offers.len(), 256);
    b.offers.first_mut().unwrap().1.created -= std::time::Duration::from_secs(120);
    b.expire();
    assert_eq!(b.offers.len(), 255);
}

#[test]
fn teacher_search_uses_names_initials_and_group_labels() {
    let (_temp, mut b) = bot();
    let list = ask(&mut b, "вектор");
    assert!(list.text.contains("Уточните имя преподавателя"));
    assert!(payload(&list, 0, 0)["teacher"].is_string());
    let teacher = ask(&mut b, "алиса");
    assert!(teacher.text.starts_with("Вектор Алиса Борисовна"));
    assert!(teacher.text.contains("ТА-1/1"));
    assert_eq!(ask(&mut b, "преподаватель Вектор А.Б.").text, teacher.text);
    assert_eq!(ask(&mut b, "преподаватель").text, TEACHER_HELP);
    let exams = send(&mut b, 1, "", payload(&teacher, 1, 1));
    assert!(exams.text.contains("Физика"));
    assert!(!exams.text.contains("Логика"));
}

#[test]
fn missing_groups_do_not_make_rooms_look_free() {
    let (temp, mut b) = bot();
    let day = now().date_naive();
    let first = ask(&mut b, "аудитории");
    assert!(first.text.contains("1-я пара · 08:20–09:50"));
    assert!(first.text.contains("Заняты: 301, 302"));
    let after = send(&mut b, 1, "", payload(&first, 1, 1));
    assert!(after.text.contains("Свободные аудитории: 301"));
    let room = ask(&mut b, "кабинет 301");
    assert!(room.text.contains("Логика · ТА-1/1"));
    let mut snap = sample();
    snap.unread
        .entry("ta-1-1".into())
        .or_default()
        .insert(day, false);
    write(temp.path(), snap);
    let old = send(&mut b, 1, "", payload(&first, 1, 1));
    assert!(old.text.contains("не подтверждены"));
    assert!(!old.text.contains("Свободные аудитории:"));
    assert!(
        ask(&mut b, "аудитория 301")
            .text
            .contains("может быть неполной")
    );
    let removed = send(
        &mut b,
        1,
        "",
        json!({"view":"rooms","rooms":"2027-01-18/5"}),
    );
    assert!(removed.text.contains("Этой пары нет"));
}

#[test]
fn reader_tracks_replacements_and_preserves_a_good_copy() {
    let (temp, mut b) = bot();
    let dir = temp.path();
    let before = ask(&mut b, "ТА 1 1");
    write_json(
        dir,
        "notice.json",
        &json!({"text":"Вход со двора","until":"2027-01-18T02:00:00Z"}),
    )
    .unwrap();
    write_json(
        dir,
        "calendar.json",
        &json!({"groups":{"ta-1-1":{"2027-01-19":"practice"}}}),
    )
    .unwrap();
    let mut snap = sample();
    snap.schedule["ta-1-1"]
        .get_mut(&now().date_naive())
        .unwrap()[0]
        .subject = "Право".into();
    write(dir, snap);
    let second = send(&mut b, 1, "", payload(&before, 0, 0));
    assert!(second.text.starts_with("Важно: Вход со двора"));
    assert!(second.text.contains("Право"));
    fs::write(dir.join("snapshot.json"), b"{").unwrap();
    fs::write(dir.join("calendar.json"), b"[").unwrap();
    write_json(
        dir,
        "notice.json",
        &json!({"text":"Вход со двора","until":"2027-01-18T01:15:00Z"}),
    )
    .unwrap();
    let cached = ask(&mut b, "ta-1-1");
    assert!(!cached.text.contains("Важно:"));
    assert!(cached.text.starts_with("Показана сохранённая копия."));
    assert!(cached.text.contains("Право"));
    assert!(cached.text.contains("Практика"));
    assert_eq!(fs::read_dir(dir).unwrap().count(), 3);
}

#[test]
fn retakes_follow_redirects_and_skip_expired_slots() {
    let (dir, mut b) = bot();
    let mut data = json!({"rows":[{"teacher":"Орбита О.О.","slots":[
        {"from":"2027-01-14","to":"2027-01-14","time":"09:00"},
        {"from":"2027-01-18","to":"2027-01-20","time":"12:30"}]}],
        "redirects":[{"teachers":["Вектор Алиса Борисовна"],"to":"Орбита О.О."}]});
    write_json(dir.path(), "retakes.json", &data).unwrap();
    let menu = ask(&mut b, "Вектор А.Б.");
    let reply = send(&mut b, 1, "", payload(&menu, 1, 0));
    assert!(reply.text.contains("Долги принимает Орбита"));
    assert!(reply.text.contains("18.01–20.01 · 12:30"));
    assert!(!reply.text.contains("09:00"));
    assert_eq!(ask(&mut b, "пересдача Вектор").text, reply.text);
    data["rows"][0]["slots"].as_array_mut().unwrap().pop();
    write_json(dir.path(), "retakes.json", &data).unwrap();
    let reply = send(&mut b, 1, "", json!({"view":"next","group":"ta-1-2"}));
    assert!(reply.text.contains("Ближайшие пересдачи не указаны"));
    assert!(!reply.text.contains("Долги принимает"));
}

#[test]
fn partial_days_and_overlong_lessons_keep_important_labels() {
    let local = now().naive_utc() + Duration::hours(7);
    let body = json!({"gn":"Орбита О.О.","kind":"teacher","days":[{"d":"2027-01-18","un":"missing","uk":["ТА-1"],
        "l":[{"n":1,"s":"Физика","x":1},{"n":2,"s":"Тема".repeat(1500)}]},
        {"d":"2027-01-19","l":[]}]});
    let text = render::schedule(&body, local, "both", None);
    assert!(text.contains("День прочитан частично\nПрежние пары: ТА-1"));
    assert!(text.contains("1) Физика · отменена"));
    assert!(text.contains("Завтра, вт 19.1\nПар нет"));
    assert!(text.ends_with("…\nИсточник: kogda-para-nsk.ru"));
    assert!(text.chars().count() <= 4096);
}

#[test]
fn exam_button_uses_the_college_clock_and_the_day_grid() {
    let (_dir, mut b) = bot();
    let event = json!({"type":"message_new","object":{"message":{"from_id":1,
        "payload":json!({"view":"exams","group":"ta-1-1"}).to_string()}}});
    let end: DateTime<Utc> = "2027-01-18T13:10:00Z".parse().unwrap();
    let before = b.handle(&event, end - Duration::seconds(1)).unwrap().1;
    let after = b.handle(&event, end).unwrap().1;
    assert!(before.text.contains("18:40–20:10 Физика"));
    assert!(after.text.contains("Ближайшие экзамены не указаны"));
}

#[test]
fn sunday_outside_the_sheet_keeps_an_explicit_unread_mark() {
    let (dir, mut b) = bot();
    let mut snap = sample();
    let sunday = now().date_naive() + Duration::days(6);
    snap.unread
        .entry("ta-1-1".into())
        .or_default()
        .insert(sunday, false);
    write(dir.path(), snap);
    let event =
        |name: &str| json!({"type":"message_new","object":{"message":{"from_id":1,"text":name}}});
    let date = now() + Duration::days(6);
    let unread = b.handle(&event("ТА-1/1"), date).unwrap().1;
    assert!(unread.text.contains("Сегодня, вс 24.1\nНе прочитан"));
    assert!(
        unread
            .text
            .contains("Завтра, пн 25.1\nРасписание ещё не опубликовано")
    );
    assert!(
        b.handle(&event("ТА-1/2"), date)
            .unwrap()
            .1
            .text
            .contains("Выходной")
    );
}

#[test]
fn empty_and_damaged_snapshots_use_the_backup_without_writing() {
    let temp = tempfile::tempdir().unwrap();
    let mut b = Bot::new(temp.path().into()).unwrap();
    assert_eq!(ask(&mut b, "ТА-1/1").text, "Расписание ещё не загружено.");
    write(temp.path(), sample());
    let primary = temp.path().join("snapshot.json");
    fs::rename(&primary, temp.path().join("snapshot.prev.json")).unwrap();
    fs::write(&primary, b"{").unwrap();
    assert!(ask(&mut b, "ТА-1/1").text.contains("Логика"));
    assert_eq!(fs::read(&primary).unwrap(), b"{");
    assert_eq!(fs::read_dir(temp.path()).unwrap().count(), 2);
}
