use crate::*;

fn words(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}
fn some(s: &str) -> Option<String> {
    (!s.is_empty()).then(|| s.to_owned())
}
pub fn is_room(s: &str) -> bool {
    re!(r"^(?:[А-ЯЁA-Z][\w.]*\s+)?\d{1,4}(?:[а-яА-Я]|/\d{1,3})?$").is_match(s)
}
fn url_re() -> &'static regex::Regex {
    re!(r"(?i-u:https?)://\S+")
}
fn take_links(text: &mut String) -> Option<String> {
    let mut link = None;
    let mut kept = String::new();
    let mut pos = 0;
    for m in url_re().find_iter(text) {
        let mut before = &text[pos..m.start()];
        let mut url = m.as_str();
        // Скобка может быть частью пути. Снимаем только парное обрамление.
        for (left, right) in [
            ('«', '»'),
            ('(', ')'),
            ('"', '"'),
            ('“', '”'),
            ('„', '“'),
            ('[', ']'),
            ('\'', '\''),
        ] {
            if let Some(prefix) = before.strip_suffix(left)
                && let Some(inner) = url.strip_suffix(right)
            {
                before = prefix;
                url = inner;
                break;
            }
        }
        if link.is_none()
            && let Some((scheme, rest)) = url.split_once(':')
        {
            link = Some(format!("{}:{rest}", scheme.to_ascii_lowercase()));
        }
        kept.push_str(before);
        kept.push(' ');
        pos = m.end();
    }
    if link.is_some() {
        kept.push_str(&text[pos..]);
        *text = words(&kept);
    }
    link
}
fn kind_re() -> &'static regex::Regex {
    re!(r"\(\s*([^()]{1,12}?)\s*\)")
}
pub fn has_letter(s: &str) -> bool {
    re!(r"[^\W\d_]").is_match(s)
}
fn normalize(s: &str) -> String {
    if s.is_empty() {
        return String::new();
    }
    let clean = s
        .replace('\u{a0}', " ")
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    clean
        .split('\n')
        .filter_map(|line| {
            let mut line = line.to_owned();
            if !line.contains("://") {
                let raw = line.as_str();
                let mut out = String::new();
                let mut pos = 0;
                for m in re!(r"\+?[A-Z]{1,3}\d{1,6}:[A-Z]{1,3}\d{1,6}").find_iter(raw) {
                    let cyr = |c: char| matches!(c,'а'..='я'|'А'..='Я'|'ё'|'Ё');
                    if m.as_str().starts_with('+')
                        || (raw[..m.start()].chars().next_back().is_some_and(cyr)
                            && raw[m.end()..].chars().next().is_some_and(cyr))
                    {
                        out.push_str(&raw[pos..m.start()]);
                        pos = m.end();
                    }
                }
                out.push_str(&raw[pos..]);
                line = out;
            }
            some(re!(r"[ \t]+").replace_all(&line, " ").trim())
        })
        .collect::<Vec<_>>()
        .join("\n")
}

#[test]
fn formula_range_pasted_into_cell_is_dropped() {
    assert_eq!(
        normalize("Ло+K156:N227гистика закупок"),
        "Логистика закупок"
    );
    assert_eq!(normalize("ЛоK156:N227гистика"), "Логистика");
    for cell in ["https://example.org/j/AB12:CD34x", "Каб. A1:B2"] {
        assert_eq!(normalize(cell), cell);
    }
}

fn cancellation(text: &str, room: bool) -> (String, bool, Option<String>) {
    let mut kept = vec![];
    let mut notes = vec![];
    let mut cancelled = false;
    for line in text.split('\n') {
        if let Some(m) = re!(r"(?i)\bотмен\w*|\bотм\b\.?").find(line) {
            cancelled = true;
            let head = line[..m.start()].trim();
            let rest = line[m.end()..].trim_matches([' ', '.', ',', ';', ':', '-']);
            if !head.is_empty() {
                kept.push(head)
            }
            if !rest.is_empty() {
                if (room && is_room(rest)) || (!room && head.is_empty() && kept.is_empty()) {
                    kept.push(rest)
                } else {
                    notes.push(rest)
                }
            }
        } else if cancelled && room && !is_room(line) {
            notes.push(line)
        } else {
            kept.push(line)
        }
    }
    (
        kept.join("\n").trim().to_owned(),
        cancelled,
        some(notes.join(" ").trim()),
    )
}

fn split_kind(s: &str) -> (String, Option<String>) {
    const KINDS: [&str; 10] = [
        "Лек",
        "Пр",
        "Лаб",
        "Конс",
        "Экз",
        "Зач",
        "Сем",
        "Диф.зач",
        "Курс.р.",
        "Сессия",
    ];
    for c in kind_re().captures_iter(s) {
        if let Some(kind) = KINDS
            .iter()
            .find(|k| k.to_lowercase() == c[1].trim().to_lowercase())
        {
            let m = c.get(0).unwrap();
            return (
                words(&format!("{} {}", &s[..m.start()], &s[m.end()..])),
                some(kind),
            );
        }
    }
    if let Some(c) = re!(r"\s*\(\s*([^()]{1,12}?)\s*\)\s*$").captures(s) {
        return (
            s[..c.get(0).unwrap().start()].trim().to_owned(),
            some(c[1].trim()),
        );
    }
    (s.trim().into(), None)
}

pub(crate) fn fio() -> &'static regex::Regex {
    re!(
        r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+(?:[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+|[А-ЯЁ]\.\s*[А-ЯЁ]\.?)"
    )
}

fn teachers(text: &str) -> Vec<String> {
    let mut out = vec![];
    let fio = fio();
    for name in text.lines().flat_map(|l| l.split(['/', ','])) {
        let cleaned = words(name);
        let cleaned = cleaned.trim_matches([' ', ',', ';']);
        if cleaned.is_empty()
            || re!(r"(?i)^(?:вакансия\b.*|куратор|преподаватель)\W*$").is_match(cleaned)
        {
            continue;
        }
        let cleaned = re!(r"(?i)^(?:куратор|преподаватель)\W+(\w)").replace(cleaned, "$1");
        if !has_letter(&cleaned) {
            continue;
        }
        let found: Vec<_> = fio.find_iter(&cleaned).map(|m| m.as_str()).collect();
        if found.len() > 1 || found.first().is_some_and(|s| *s != cleaned) {
            out.extend(found.into_iter().map(words));
            let rest = fio.replace_all(&cleaned, " ");
            let rest = rest.trim_matches([' ', ',', ';', '.']);
            if re!(r"^[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:вич|вна|ична|инична|ич)$").is_match(rest)
            {
                out.push(rest.into())
            }
        } else if cleaned.chars().next().is_some_and(char::is_uppercase) {
            out.push(cleaned.into_owned())
        } else {
            static WARN: std::sync::Once = std::sync::Once::new();
            WARN.call_once(|| eprintln!("в строке преподавателей нет имени — пропускаю приписку"));
        }
    }
    out
}

pub fn online_room(s: &str) -> Option<&str> {
    let marker = re!(
        r"(?i)^(?:онлайн|он-лайн|online|on-line|дистант|дистанционно|удал[её]нно)[\s.,:;()№#-]*(?:(\d{1,3})[\s.,:;()]*)?$"
    );
    if let Some(c) = marker.captures(s) {
        return Some(c.get(1).map_or("", |m| m.as_str()));
    }
    let c = re!(r"(?i)^([а-яё]+)[\s.,:;()№#-]*(?:(\d{1,3})[\s.,:;()]*)?$").captures(s)?;
    let w = c[1].to_lowercase();
    (w.starts_with("он") && crate::groups::distance(&w, "онлайн") <= 2)
        .then(|| c.get(2).map_or("", |m| m.as_str()))
}

fn add_note(note: &mut Option<String>, s: &str) {
    if let Some(n) = note {
        n.push_str("; ");
        n.push_str(s)
    } else {
        *note = some(s)
    }
}
fn hour(s: &str) -> &'static str {
    if s.to_lowercase().starts_with("кур") {
        "Кураторский час"
    } else {
        "Классный час"
    }
}

pub fn lesson(number: u8, sub: &str, room: &str, teacher: &str) -> Option<Lesson> {
    if sub.is_empty() && room.is_empty() && teacher.is_empty() {
        return None;
    }
    let mut subject = normalize(sub);
    let mut person = normalize(teacher);
    if subject == "Дисциплина" && matches!(person.as_str(), "" | "Преподаватель")
    {
        return None;
    }
    let mut why = None;
    let direct =
        re!(r"(?i)\bотмен\w*[\s\-–—:,.]*(?:замена[\s\-–—:,.]*)?((?:кураторск|классн)\w*\s+час)");
    let with_reason = re!(
        r"(?i)\bотмен\w*[\s\-–—:,.]{0,10}(\S.{0,80}?)[\s.,;:]{1,10}((?:кура?т\w*|классн\w*)\s+час)[\s.]{0,10}$"
    );
    if let Some(c) = direct.captures(&subject)
        && !subject[..c.get(0).unwrap().start()].trim().is_empty()
    {
        let marker = c.get(0).unwrap().start()..c.get(1).unwrap().start();
        subject.replace_range(marker, "ЗАМЕНА ");
    } else if let Some(c) = with_reason.captures(&subject) {
        let before = subject[..c.get(0).unwrap().start()].trim_end();
        if !before.is_empty() {
            why = Some(c[1].trim_matches([' ', '.', ',', ';', ':']).into());
            subject = format!("{before} ЗАМЕНА {}", hour(&c[2]));
        }
    }
    if let Some(c) =
        re!(r"(?i)^\s*замена[\s,.:;-]*((?:кура?т\w*|классн\w*)\s+час)[\s,.;:-]*").captures(&person)
        && !subject.to_lowercase().contains("замена")
    {
        subject = format!("{subject} ЗАМЕНА {}", hour(&c[1]));
        person = person[c.get(0).unwrap().end()..].into();
    }
    let (mut subject, a, note) = cancellation(&subject, false);
    let (mut room, b, rnote) = cancellation(&normalize(room), true);
    let nothing = re!(r"(?i)^(?:[\W_]*|нет)$");
    if nothing.is_match(&room) {
        room.clear()
    }
    if nothing.is_match(&subject) {
        subject.clear()
    }
    let mut ls = Lesson {
        number,
        cancelled: a || b,
        note: note.or(rnote).or(why),
        teachers: teachers(&person),
        ..Default::default()
    };
    if re!(r"(?i)^(?:эл\.?\s*-?\s*жур(?:нал)?|электронный\s+журнал)[\s.]*$").is_match(&room)
    {
        room.clear();
        ls.cancelled = true;
        add_note(&mut ls.note, "задание в электронном журнале")
    }
    if subject.is_empty() && room.is_empty() && ls.teachers.is_empty() && !ls.cancelled {
        return None;
    }
    subject = subject.replace('\n', " ").trim().to_owned();
    let swap = re!(
        r"(?i)\bзамена\b[\s\-–—:,.]*((?:преподавател\w*\s+)?(?:заболел\w*|болеет|на\s+больничном)|болезн\w*(?:\s+преподавател\w*)?)[\s.,;]*$"
    );
    let replace = re!(r"(?i)\bзамена\b[\s\-–—:,.]*");
    let punctuation = [' ', ',', ';', '.', '-'];
    let last_teacher = |v: &mut Vec<String>| {
        if v.len() > 1 {
            v.drain(..v.len() - 1);
        }
    };
    if let Some(c) = swap.captures(&subject) {
        let head = subject[..c.get(0).unwrap().start()].trim_matches(punctuation);
        if !head.is_empty() {
            add_note(&mut ls.note, &format!("замена: {}", &c[1]));
            subject = head.into();
            last_teacher(&mut ls.teachers)
        }
    } else if let Some(m) = replace.find(&subject) {
        let head = subject[..m.start()].trim_matches(punctuation);
        if !head.is_empty() && subject[m.end()..].trim().is_empty() {
            add_note(
                &mut ls.note,
                if ls.teachers.len() > 1 {
                    "замена преподавателя"
                } else {
                    "замена"
                },
            );
            subject = head.into();
            last_teacher(&mut ls.teachers)
        }
    }
    let mut replaced = false;
    if let Some(m) = replace.find(&subject) {
        let before = subject[..m.start()].trim_matches(punctuation);
        let after = subject[m.end()..].trim();
        if !before.is_empty() && !after.is_empty() {
            let old = words(&split_kind(before).0);
            let old = old.trim_matches([' ', ',', ';', '.']);
            add_note(
                &mut ls.note,
                &format!("вместо: {}", if old.is_empty() { before } else { old }),
            );
            subject = after.into();
            replaced = true;
        }
    }
    ls.url = take_links(&mut room);
    let subject_url = take_links(&mut subject);
    let classroom_note = re!(
        r"(?i)(?:преподавател\w*\s+(?:на\s+)?(?:онлайн\w*|дистанц\w*)\s*[,;.]?\s*)?студент\w*\s+в\s+(?:кабинет\w*|аудитори\w*|ауд\.?)\s*№?\s*([\wА-Яа-яЁё/.\-]+?)[\s.,;]*$"
    );
    let students = classroom_note.captures(&subject);
    let classroom = students
        .as_ref()
        .map(|c| c[1].trim_matches([' ', '.', ',', ';']).to_owned());
    if let Some(c) = students {
        subject = subject[..c.get(0).unwrap().start()]
            .trim_matches([' ', ',', ';', '.'])
            .into()
    }
    (subject, ls.kind) = split_kind(&subject);
    let stripped = subject.trim_end_matches('.');
    let last = stripped.rsplit(' ').next().unwrap_or("");
    if subject.ends_with('.') && last.chars().count() >= 5 && last.chars().all(char::is_alphabetic)
    {
        subject = stripped.trim_end().into()
    }
    if replaced
        && subject.chars().any(char::is_uppercase)
        && !subject.chars().any(char::is_lowercase)
    {
        let mut chars = subject.chars();
        subject = format!("{}{}", chars.next().unwrap(), chars.as_str().to_lowercase());
    }
    let place = words(&room);
    let place = place.trim_matches([' ', ',', ';']);
    if !place.is_empty() {
        if let Some(n) = online_room(place) {
            ls.online = true;
            ls.room = some(n)
        } else if !matches!(place, "0" | "1") {
            if ls.url.is_some() && !is_room(place) {
                add_note(&mut ls.note, place)
            } else {
                ls.room = some(place)
            }
        }
    }
    ls.url = ls.url.or(subject_url);
    if let Some(classroom) = classroom {
        ls.room = (!matches!(classroom.as_str(), "0" | "1")).then_some(classroom);
        ls.online = false
    } else if ls.url.is_some() && ls.room.is_none() {
        ls.online = true
    }
    if let Some(c) = subject.chars().next().filter(|c| c.is_lowercase()) {
        subject.replace_range(..c.len_utf8(), &c.to_uppercase().to_string())
    }
    ls.subject = if subject.is_empty() {
        if ls.url.is_some() {
            "Занятие онлайн".into()
        } else {
            "Занятие".into()
        }
    } else {
        subject
    };
    Some(ls)
}

pub fn at(number: u8, sub: &str, room: &str, teacher: &str) -> Vec<Lesson> {
    if sub.contains('/') {
        let norm = normalize(sub);
        let parts: Vec<_> = norm.split('/').map(str::trim).collect();
        if !url_re().is_match(&norm)
            && parts.len() == 2
            && parts.iter().all(|s| has_letter(s) && kind_re().is_match(s))
        {
            let rooms = normalize(room);
            let mut options = rooms
                .match_indices('/')
                .map(|(i, _)| (rooms[..i].trim(), rooms[i + 1..].trim()))
                .filter(|(l, r)| {
                    [l, r].iter().all(|s| {
                        let place = re!(r"(?i)^(?:отмен\w*|отм\b)[\s.,:;-]*").replace(s, "");
                        place.is_empty()
                            || (is_room(&place) && !matches!(place.as_ref(), "0" | "1"))
                            || online_room(&place).is_some()
                    })
                });
            let pair = options
                .next()
                .filter(|_| options.next().is_none() && !url_re().is_match(&rooms))
                .unwrap_or((room, room));
            let names = normalize(teacher);
            let names: Vec<_> = names.split('/').map(str::trim).collect();
            let (a, b) = if names.len() == 2 {
                (names[0], names[1])
            } else {
                (teacher, teacher)
            };
            return lesson(number, parts[0], pair.0, a)
                .into_iter()
                .chain(lesson(number, parts[1], pair.1, b))
                .collect();
        }
    }
    lesson(number, sub, room, teacher).into_iter().collect()
}
