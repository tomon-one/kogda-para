// Расчёты сайта — те же правила, что у приложения. Запуск: node --test web/tests
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  addDays, collegeNow, dayOfYear, dayRange, dayTitle, formatDurationLong, formatSince, hourOf, plural, sinceShort,
  viceActive, viceAvailable, weekStart, weekday,
} from '../assets/js/time.js';
import {
  dayCaption, dayImageLink, isKnownWebinar, isOnline, isWebLink, kindName, linkEnd, linkHost, onlineLabel, roomLabel, sheetLink,
  shiftColumn, shortenName, tileLabel,
} from '../assets/js/format.js';
import {
  coversDay,
  bellsOn, cleanSchedule, combineGroups, currentLessonNumber, dayBells, dayIndex, daySummary, openingDay, daysWithGaps, freeDay, freeOwnDay,
  startsFreePair, stateDayText, stateWord, teacherNow,
  lessonTime, ownOnly,
  hasCredit, onlyAt, rememberSubjects, shortLabels, subgroupsOf, subjectCatalogRows, subjectRows, unreadNotes, windowMark, withoutCredit,
} from '../assets/js/schedule.js';
import { letterOf, lettered, matchesQuery } from '../assets/js/search.js';

test('время колледжа — Новосибирск, UTC+7', () => {
  // 2026-09-27 20:30:15 UTC — в Новосибирске уже 28-е, 03:30:15.
  const now = collegeNow(Date.UTC(2026, 8, 27, 20, 30, 15));
  assert.equal(now.date, '2026-09-28');
  assert.equal(now.sec, 3 * 3600 + 30 * 60 + 15);
  assert.equal(collegeNow(Date.UTC(2026, 8, 27, 17, 0, 0)).sec, 0);
  // Chrome с hour12: false пишет полночь как «24» — это 0, а не сутки вперёд.
  assert.equal(hourOf('24'), 0);
  assert.equal(hourOf('23'), 23);
});

test('«Vice» действует до 1 января 2027 по часам колледжа', () => {
  const last = { date: '2026-12-31', sec: 23 * 3600 + 59 * 60 + 59 };
  const first = { date: '2027-01-01', sec: 0 };
  assert.equal(viceActive(true, last), true);
  assert.equal(viceActive(true, first), false);
  assert.equal(viceActive(true, { date: '2027-01-02', sec: 0 }), false);
  assert.equal(viceActive(false, last), false);
  // Плашка есть весь срок — и когда тема выключена: её можно включить.
  assert.equal(viceAvailable(last), true);
  assert.equal(viceAvailable(first), false);
});

test('граница «Vice» — по полуночи колледжа, а не UTC', () => {
  // 31 декабря 23:59:59 в Новосибирске — ещё действует.
  assert.equal(viceActive(true, collegeNow(Date.UTC(2026, 11, 31, 16, 59, 59))), true);
  // 1 января 00:00 там же — уже нет: в UTC это ещё 31 декабря.
  assert.equal(viceActive(true, collegeNow(Date.UTC(2026, 11, 31, 17, 0, 0))), false);
});

test('даты строками', () => {
  assert.equal(addDays('2026-09-30', 1), '2026-10-01');
  assert.equal(addDays('2026-03-01', -1), '2026-02-28');
  assert.equal(weekday('2026-09-28'), 0);
  assert.equal(weekday('2026-10-04'), 6);
  // Воскресенье — конец своей недели, не начало следующей.
  assert.equal(weekStart('2026-10-04'), '2026-09-28');
  assert.equal(weekStart('2026-09-28'), '2026-09-28');
  assert.equal(dayOfYear('2026-01-01'), 1);
  assert.equal(dayOfYear('2026-09-29'), 272);
});

test('заголовок дня', () => {
  assert.equal(dayTitle('2026-09-28', '2026-09-28'), 'Сегодня, 28 сентября, понедельник');
  assert.equal(dayTitle('2026-09-29', '2026-09-28'), 'Завтра, 29 сентября, вторник');
  assert.equal(dayTitle('2026-09-27', '2026-09-28'), 'Вчера, 27 сентября, воскресенье');
  assert.equal(dayTitle('2026-10-01', '2026-09-28'), '1 октября, четверг');
});

test('русский счёт и длительности', () => {
  assert.equal(plural(1, 'пара', 'пары', 'пар'), '1 пара');
  assert.equal(plural(3, 'пара', 'пары', 'пар'), '3 пары');
  assert.equal(plural(11, 'пара', 'пары', 'пар'), '11 пар');
  assert.equal(plural(21, 'пара', 'пары', 'пар'), '21 пара');
  assert.equal(formatDurationLong(1), 'минуту');
  assert.equal(formatDurationLong(60), 'час');
  assert.equal(formatDurationLong(61), 'час 1 минуту');
  assert.equal(formatDurationLong(185), '3 часа 5 минут');
});

test('давность сбоя округляется вниз', () => {
  const since = '2026-09-11T04:00:00Z';
  const at = (minutes) => Date.parse(since) + minutes * 60000;
  assert.match(formatSince(since, at(0)), /— уже 1 минуту$/);
  assert.match(formatSince(since, at(59)), /— уже 59 минут$/);
  assert.match(formatSince(since, at(60)), /— уже 1 час$/);
  assert.match(formatSince(since, at(47 * 60 + 59)), /— уже 47 часов$/);
  assert.match(formatSince(since, at(48 * 60)), /— уже 2 дня$/);
});

test('начало сбоя коротко: сегодня — время, вчера — словами, раньше — дата', () => {
  const since = '2026-09-11T04:00:00Z';
  const base = Date.parse(since);
  assert.match(sinceShort(since, base), /^с \d\d:\d\d$/);
  assert.equal(sinceShort(since, base + 26 * 3600000), 'со вчерашнего дня');
  assert.match(sinceShort(since, base + 4 * 86400000), /^с \d{1,2} [а-я]+$/);
  assert.equal(sinceShort('не дата', base), null);
});

test('где преподаватель сейчас — по расписанию', () => {
  const bells = { 1: ['09:00', '10:30'], 2: ['10:45', '12:15'], 3: ['12:45', '14:15'] };
  const lesson = (n, extra) => Object.assign({ n: n, s: 'Алгоритмы', r: '214', gr: 'ИСП-924/1' }, extra || {});
  const day = { d: '2026-11-16', l: [lesson(1), lesson(2), lesson(3)] };
  const schedule = { bells: bells, days: [day] };
  const at = (hhmm) => {
    const [h, m] = hhmm.split(':').map(Number);
    return { date: '2026-11-16', sec: h * 3600 + m * 60 };
  };
  assert.equal(teacherNow(schedule, at('09:30')), 'Сейчас 1-я пара, каб. 214, ИСП-924/1, до 10:30');
  // Онлайн: признак отдельно от номера комнаты — номер без «каб.».
  assert.equal(
    teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [lesson(1, { o: 1, r: '269' })] }] }, at('09:30')),
    'Сейчас 1-я пара, онлайн · 269, ИСП-924/1, до 10:30');
  // Кабинет не указан — о месте не говорим.
  assert.equal(
    teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [lesson(1, { r: null })] }] }, at('09:30')),
    'Сейчас 1-я пара, ИСП-924/1, до 10:30');
  assert.equal(teacherNow(schedule, at('10:35')), 'Свободен с 10:30 до 10:45');
  assert.equal(teacherNow(schedule, at('08:00')), 'Свободен до 09:00');
  assert.equal(teacherNow(schedule, at('15:00')), 'На сегодня пар больше нет');
  // Отменённая пара не занимает время: окно тянется до следующей.
  const cancelled = { bells: bells, days: [{ d: '2026-11-16', l: [lesson(1), lesson(2, { x: 1 })] }] };
  assert.equal(teacherNow(cancelled, at('10:35')), 'На сегодня пар больше нет');
  // День не прочитан или пуст — не выдумываем.
  assert.equal(teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [], un: 'missing' }] }, at('09:30')), null);
  assert.equal(teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [] }] }, at('09:30')), 'Сегодня пар нет');
  assert.equal(teacherNow(schedule, { date: '2026-11-17', sec: 0 }), 'Сегодня пар нет');
});

test('подписи пары', () => {
  assert.equal(kindName('Лек'), 'Лекция');
  assert.equal(kindName('Диф.зач'), 'Диф. зачёт');
  assert.equal(kindName('Новое'), 'Новое');
  assert.equal(kindName(' '), null);
  assert.equal(roomLabel('272'), 'каб. 272');
  assert.equal(roomLabel('308а'), 'каб. 308а');
  assert.equal(roomLabel('Спортзал Б.Хмельницкого 2'), 'Спортзал Б.Хмельницкого 2');
  assert.equal(roomLabel('123456789'), '123456789');
  assert.equal(roomLabel(''), null);
  assert.equal(onlineLabel({ r: '12' }), 'онлайн · 12');
  assert.equal(onlineLabel({}), 'онлайн');
  assert.equal(shortenName('Нечаев Сергей Алексеевич'), 'Нечаев С. А.');
  assert.equal(shortenName('Нечаев'), 'Нечаев');
});

test('онлайн', () => {
  assert.equal(isOnline({ o: 1 }), true);
  assert.equal(isOnline({ u: 'https://x' }), true);
  // Ссылка при кабинете — очная пара, преподаватель на связи.
  assert.equal(isOnline({ u: 'https://x', r: '269' }), false);
});

test('ссылки на вебинары', () => {
  assert.equal(isKnownWebinar('https://my.mts-link.ru/j/1/2'), true);
  assert.equal(isKnownWebinar('https://us06web.zoom.us/j/1'), true);
  assert.equal(isKnownWebinar('http://my.mts-link.ru/j/1'), false);
  assert.equal(isKnownWebinar('https://mts-link.ru.evil.com/j'), false);
  assert.equal(isKnownWebinar('https://notzoom.us/j'), false);
  assert.equal(isKnownWebinar('https://user@zoom.us/j'), true);
  // Хост — как у браузера: всё до «@» — учётные данные, «\» — это «/».
  for (const evil of ['https://my.mts-link.ru:443@evil.example/j/333',
    'https://evil.example\\.mts-link.ru/j/444', 'https://evil.example\\@my.mts-link.ru/j/555']) {
    assert.equal(isKnownWebinar(evil), false, evil);
    assert.equal(linkHost(evil), 'evil.example', evil);
  }
  assert.equal(isWebLink('javascript:alert(1)'), false);
  assert.equal(isWebLink('https://zoom.us/j'), true);
  assert.equal(linkHost('https://www.zoom.us/j/1'), 'zoom.us');
  assert.equal(linkEnd('https://my.mts-link.ru/j/100000004/20000000626'), '20000000626');
  assert.equal(linkEnd('https://my.mts-link.ru/j/12345678901234567890/'), '5678901234567890');
  assert.equal(linkEnd('https://zoom.us'), null);
});

test('ссылка в таблицу — к блоку группы и дню', () => {
  assert.equal(shiftColumn('EQ', 4), 'EU');
  assert.equal(shiftColumn('Z', 1), 'AA');
  assert.equal(shiftColumn('S', 3), 'V');
  const schedule = {
    src_url: 'https://docs.google.com/spreadsheets/d/x/edit#gid=1', col: 'S',
    bells: { 1: ['09:00', '10:30'], 6: ['17:40', '19:10'] },
    days: [{ d: '2026-09-28', row: 76, l: [] }, { d: '2026-09-29', row: 90, l: [] }],
  };
  assert.equal(sheetLink(schedule, '2026-09-28', null), schedule.src_url + '&range=S76:V87');
  // Дня нет — ближайший следующий.
  assert.equal(sheetLink(schedule, '2026-09-27', null), schedule.src_url + '&range=S76:V87');
  assert.equal(sheetLink(null, '2026-09-28', 'https://docs.google.com/spreadsheets/d/fallback/edit'), 'https://docs.google.com/spreadsheets/d/fallback/edit');
  // У преподавателя колонка — у первой пары дня.
  assert.equal(sheetLink(null, '2026-09-28', 'https://docs.google.com.example/spreadsheets/d/id'), null);
  const teacher = { src_url: 'https://docs.google.com/spreadsheets/d/s/edit#gid=1', bells: {}, days: [{ d: '2026-09-28', row: 10, l: [{ col: 'AB' }] }] };
  assert.equal(sheetLink(teacher, '2026-09-28', null), 'https://docs.google.com/spreadsheets/d/s/edit#gid=1&range=AB10:AE21');
  // День под повторным заголовком — в колонку дня, и без пар.
  const moved = Object.assign({}, schedule, { days: [{ d: '2026-09-28', row: 76, col: 'GA', l: [] }] });
  moved.g = 'group';
  assert.equal(sheetLink(cleanSchedule(moved), '2026-09-28', null), schedule.src_url + '&range=GA76:GD87');
});

test('картинка дня — адрес от id группы и даты', () => {
  const link = dayImageLink('isp-924-2', '2026-11-18');
  assert.equal(link, '/v1/day-image/isp-924-2/2026-11-18.png');
  // id бывает длинным, с дефисами и точками — адрес не меняется.
  assert.equal(dayImageLink('01-26-r-ii-gd-d-of-9-nsk', '2026-09-07'), '/v1/day-image/01-26-r-ii-gd-d-of-9-nsk/2026-09-07.png');
  // Лишних слэшей нет — пустых частей пути тоже.
  assert.ok(link.indexOf('//') < 0);
  assert.equal(dayImageLink(null, '2026-11-18'), null);
  assert.equal(dayImageLink('isp-924-2', null), null);
});

test('подпись к картинке дня: когда пары и ссылки на занятия', () => {
  const bells = { 1: ['09:00', '10:30'], 2: ['10:45', '12:15'], 3: ['12:45', '17:30'] };
  const lessons = [
    { n: 1, s: 'Математика' },
    { n: 3, s: 'Управление проектами', sn: 'проекты', u: 'https://e.mail.ru/message/1' },
    { n: 2, s: 'Информатика', sn: 'информатика', u: 'https://example.org/room/2' },
  ];
  assert.equal(dayCaption(lessons, bells),
    'Пары с 09:00 до 17:30\n' +
    '2 Пара: Информатика, https://example.org/room/2\n' +
    '3 Пара: Проекты, https://e.mail.ru/message/1');
  // Ссылки нет ни у одной пары — остаётся только строка о времени.
  assert.equal(dayCaption([{ n: 1, s: 'Математика' }], bells), 'Пары с 09:00 до 10:30');
  // Отменённая пара не идёт в подпись, разные ссылки подгрупп сохраняются.
  assert.equal(dayCaption([
    { n: 1, s: 'Математика', u: 'https://example.org/a' },
    { n: 1, s: 'Математика', u: 'https://example.org/b' },
    { n: 1, s: 'Математика', u: 'https://example.org/b' },
    { n: 2, s: 'Физика', x: 1, u: 'https://example.org/c' },
  ], bells), 'Пары с 09:00 до 10:30\n1 Пара: Математика, https://example.org/a' +
    '\n1 Пара: Математика, https://example.org/b');
  // Звонков нет — не выдумываем время; пар нет — пусто.
  assert.equal(dayCaption([{ n: 1, s: 'Математика', u: 'https://example.org/a' }], {}),
    '1 Пара: Математика, https://example.org/a');
  assert.equal(dayCaption([], bells), '');
  assert.equal(dayCaption(null, null), '');
});

test('таблица сокращений: зачётный вариант — та же строка', () => {
  const days = [{ d: '2026-11-16', l: [
    { n: 1, s: 'Экономика отрасли', sn: 'экономика' },
    { n: 2, s: 'Экономика отрасли ЗАЧЕТ', sn: 'экономика (зачёт)' },
    { n: 3, s: 'Экономика отрасли', sn: 'экономика' },
    // Отменённой пары в таблице нет: сокращать нечего.
    { n: 4, s: 'Физика', x: 1 },
  ] }];
  const rows = subjectRows(days);
  assert.equal(rows.length, 1);
  // Своё имя получают оба написания из таблицы.
  assert.deepEqual(rows[0].names, ['Экономика отрасли', 'Экономика отрасли ЗАЧЕТ']);
  assert.equal(rows[0].s, 'Экономика отрасли');
  // В подсказке редактора только название предмета.
  assert.equal(rows[0].sn, 'экономика');

  const onlyMarked = subjectRows([{ d: '2026-11-16', l: [{ n: 1, s: 'История ЗАЧЕТ', sn: 'История (зачёт)' }] }]);
  assert.equal(onlyMarked[0].s, 'История');
  assert.equal(onlyMarked[0].sn, 'История');

  // Строки по алфавиту, отменённого предмета нет.
  const many = subjectRows([{ l: [
    { n: 1, s: 'Физика' }, { n: 2, s: 'Алгебра' }, { n: 3, s: 'Химия', x: 1 },
  ] }]);
  assert.deepEqual(many.map((row) => row.s), ['Алгебра', 'Физика']);
  assert.deepEqual(subjectRows(null), []);
});

test('зачёт отдельно, прошлый предмет и сохранённое сокращение остаются в списке', () => {
  const marked = { n: 1, s: 'История (зачёт)', sn: 'История (зачёт)' };
  const catalog = rememberSubjects(null, [{ l: [marked] }]);
  const rows = subjectRows([{ l: [{ n: 1, s: 'Физика' }] }], catalog, { 'География ЗАЧЕТ': 'Гео' });
  assert.deepEqual(rows.map(row => row.s), ['География', 'История', 'Физика']);
  assert.equal(rows[1].sn, 'История');
  assert.equal(hasCredit(marked), true);
  assert.equal(withoutCredit(marked.s), 'История');
  assert.equal(hasCredit({ s: 'Подготовка к зачёту' }), false);
});

test('предмет берётся из основной группы, удалённая группа не попадает в старые записи', () => {
  const sources = [{ id: 'group:main' }, { id: 'group:extra' }];
  const history = {
    'group:main': { Английский: null },
    'group:extra': { 'английский ЗАЧЕТ': 'англ.', География: null },
  };
  const legacy = { 'Административное право': null, География: 'Гео' };
  const rows = subjectCatalogRows(sources, history, legacy, {}).map(({ s, source, sn }) => [s, source, sn]);
  assert.deepEqual(rows, [
    ['Административное право', null, null],
    ['Английский', 'group:main', null],
    ['География', 'group:extra', null],
  ]);
  assert.deepEqual(subjectCatalogRows(sources.slice(0, 1), history, legacy, {}).map(row => row.s),
    ['Административное право', 'Английский']);
});

test('воскресенье внутри снимка — снимок свежий, за его краем — нет', () => {
  const schedule = { days: [{ d: '2026-11-07', l: [] }, { d: '2026-11-09', l: [] }] };
  assert.equal(coversDay(schedule, '2026-11-08'), true);
  assert.equal(coversDay(schedule, '2026-11-10'), false);
  assert.equal(coversDay(schedule, '2026-11-06'), false);
  assert.equal(coversDay(null, '2026-11-08'), false);
});

test('окно и пропущенные дни', () => {
  assert.equal(windowMark('2026-09-28'), '2026-09-28/14');
  const schedule = {
    cov: ['2026-09-28', '2026-10-05'],
    days: [{ d: '2026-10-03', l: [] }, { d: '2026-10-05', l: [] }],
  };
  const days = daysWithGaps(schedule);
  assert.deepEqual(days.map((d) => d.d), ['2026-10-03', '2026-10-04', '2026-10-05']);
  assert.equal(days[1].absent, true);
  // За краем cov дни не выдумываются.
  const outside = daysWithGaps({ cov: ['2026-09-28', '2026-10-03'], days: schedule.days });
  assert.deepEqual(outside.map((d) => d.d), ['2026-10-03', '2026-10-05']);
  assert.equal(dayIndex(days, '2026-10-04'), 1);
  assert.equal(dayIndex(days, '2026-10-10'), 2);
  assert.equal(dayIndex(days, '2026-09-01'), 0);
});

test('непрочитанные дни: пометка — у дня, с именем группы, если она не своя', () => {
  const body = cleanSchedule({
    g: 'a', gn: 'А', cov: ['2026-09-28', '2026-09-30'],
    days: [
      { d: '2026-09-28', l: [] },
      { d: '2026-09-29', l: [{ n: 1, s: 'Физика' }], un: 'kept' },
      { d: '2026-09-30', l: [], un: 'missing' },
      { d: '2026-10-01', l: [], un: 'вздор' },
    ],
  });
  assert.deepEqual(body.days.map((d) => [d.d, d.un]), [
    ['2026-09-28', undefined], ['2026-09-29', 'kept'], ['2026-09-30', 'missing'], ['2026-10-01', undefined],
  ]);
  assert.deepEqual(unreadNotes(body.days[1]), ['Сервер не смог прочитать этот день в таблице: пары — какими были до этого.']);
  assert.deepEqual(unreadNotes(body.days[2]), ['Сервер не смог прочитать этот день в таблице.']);
  // Непрочитанный будний — не «повезло дважды» накануне.
  assert.equal(freeOwnDay(body.days[2], []), false);
  // Преподавателю — по группам, из-за которых пометка.
  assert.deepEqual(unreadNotes({ d: '2026-09-30', l: [], un: 'missing', ug: ['ПХД-923/1'] }),
    ['Сервер не смог прочитать этот день у ПХД-923/1: пар с ней может не хватать.']);
  assert.deepEqual(unreadNotes({ d: '2026-09-29', l: [], un: 'kept', ug: ['А-1', 'Б-1', 'В-1'] }),
    ['Сервер не смог прочитать этот день у А-1, Б-1 и В-1: пары с ними — какими были до этого.']);
  const many = Array.from({ length: 21 }, (_, i) => 'Г-' + i);
  assert.deepEqual(unreadNotes({ d: '2026-09-30', l: [], un: 'missing', ug: many }),
    ['Сервер не смог прочитать этот день у 21 группы: пар с ними может не хватать.']);
  // Не прочитан у одной группы, у других пары прежние — обе строки (`uk`
  // переживает разбор ответа).
  const mixed = cleanSchedule({ g: 't', gn: 'Т', days: [
    { d: '2026-09-21', l: [], un: 'missing', ug: ['Э-1125'], uk: ['МФ-926/1', 'СКД-926', 7] },
  ] });
  assert.deepEqual(unreadNotes(mixed.days[0]), [
    'Сервер не смог прочитать этот день у Э-1125: пар с ней может не хватать.',
    'Сервер не смог прочитать этот день у МФ-926/1 и СКД-926: пары с ними — какими были до этого.',
  ]);
  // Другая выбранная группа: свой день без пометки, её — с её именем; за краем
  // своего окна её дни не добавляются.
  const merged = combineGroups({ gn: 'А', days: [{ d: '2026-09-28', l: [] }] },
    [['Б', { days: [{ d: '2026-09-28', l: [], un: 'missing' }, { d: '2026-10-02', l: [], un: 'missing' }] }]]);
  assert.deepEqual(merged.days.map((d) => d.d), ['2026-09-28']);
  assert.equal(merged.days[0].un, undefined);
  assert.deepEqual(unreadNotes(merged.days[0]), ['Сервер не смог прочитать этот день у Б: её пар здесь нет.']);
});

test('свободный день', () => {
  assert.equal(freeDay({ d: '2026-10-04', l: [] }), 'Выходной');
  assert.equal(freeDay({ d: '2026-10-05', l: [], absent: true }), 'Выходной');
  // 29 сентября — 272-й день: преподавателю 272 % 4 = 0, студенту (ещё одна
  // фраза) 272 % 5 = 2.
  assert.equal(freeDay({ d: '2026-09-29', l: [] }, true), 'Пар нет. Повезло');
  assert.equal(freeDay({ d: '2026-09-30', l: [] }, true), 'Пар нет. Это не ошибка');
  assert.equal(freeDay({ d: '2026-09-29', l: [] }), 'Пар нет. Совсем');
  assert.equal(freeDay({ d: 'не дата', l: [] }), 'Пар нет');
  // Следующий будний тоже пуст; сегодня до полудня — только студенту.
  assert.equal(freeDay({ d: '2026-09-29', l: [] }, false, true), 'Пар нет. Повезло дважды');
  assert.notEqual(freeDay({ d: '2026-09-29', l: [] }, true, true), 'Пар нет. Повезло дважды');
  const morning = { date: '2026-09-29', sec: 9 * 3600 };
  assert.equal(freeDay({ d: '2026-09-29', l: [] }, false, false, morning), 'Пар нет. Можно открыть шторы');
  assert.notEqual(freeDay({ d: '2026-09-29', l: [] }, false, false, { date: '2026-09-29', sec: 13 * 3600 }),
    'Пар нет. Можно открыть шторы');
});

test('«повезло дважды» только в первый из двух свободных дней', () => {
  const days = ['2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05']
    .map(d => ({ d, l: [] }));
  assert.deepEqual(days.slice(0, 2).map((day, i, pair) => startsFreePair(pair, i)), [true, false]);
  assert.equal(days.some((day, i) => startsFreePair(days, i)), false);
  assert.equal(startsFreePair([days[0], days[2]], 0), false);
  for (const st of ['practice', 'session', 'holidays']) {
    assert.equal(startsFreePair([days[0], { ...days[1], st }], 0), false);
  }
});

test('календарный график: поле st переживает чистку ответа', () => {
  const body = cleanSchedule({
    g: 'g', gn: 'Г', days: [
      { d: '2026-12-21', l: [], st: 'session' },
      { d: '2026-12-22', l: [], st: 'что-то' },
      { d: '2026-12-23', l: [] },
    ],
  });
  assert.equal(body.days[0].st, 'session');
  assert.equal(body.days[1].st, undefined);
  assert.equal(body.days[2].st, undefined);
});

test('календарный график: слова состояния', () => {
  assert.equal(stateWord('session'), 'сессия');
  assert.equal(stateWord('holidays'), 'каникулы');
  assert.equal(stateWord('practice'), 'практика');
  // Пусто и незнакомое — обычный учебный день.
  assert.equal(stateWord(undefined), null);
  assert.equal(stateWord('что-то'), null);
  // Пустой день — словом с большой буквы; у дня с парами метка та же.
  assert.equal(stateDayText('session'), 'Сессия');
  assert.equal(stateDayText(undefined), null);
});

test('идущая пара — конец включительно до секунды', () => {
  const bells = { 1: ['09:00', '10:30'], 2: ['10:40', '12:10'] };
  const at = (h, m, s) => ({ date: '2026-09-28', sec: h * 3600 + m * 60 + s });
  assert.equal(currentLessonNumber(bells, '2026-09-28', at(9, 0, 0)), 1);
  assert.equal(currentLessonNumber(bells, '2026-09-28', at(10, 30, 0)), 1);
  assert.equal(currentLessonNumber(bells, '2026-09-28', at(10, 30, 1)), null);
  assert.equal(currentLessonNumber(bells, '2026-09-28', at(10, 45, 0)), 2);
  assert.equal(currentLessonNumber(bells, '2026-09-29', at(10, 45, 0)), null);
  assert.equal(lessonTime(bells, 1), '09:00–10:30');
  assert.equal(lessonTime({ 1: ['09:00'] }, 1), '09:00');
  assert.equal(lessonTime(bells, 5), null);
});

test('другие группы: склейка, значки, подгруппы, перевод старого снимка', () => {
  const mine = {
    g: 'isp-924-1', gn: 'ИСП-924/1',
    days: [{ d: '2026-09-28', l: [
      { n: 1, s: 'Физика', r: '101' },
      { n: 2, s: 'Химия', r: '102' },
    ] }],
  };
  const theirs = {
    g: 'isp-924-2', gn: 'ИСП-924/2',
    days: [{ d: '2026-09-28', l: [
      { n: 1, s: 'Физика', r: '101' },
      { n: 2, s: 'Химия', r: '103' },
      { n: 3, s: 'Право', o: 1 },
    ] }],
  };
  const third = { g: 'isp-924-3', gn: 'ИСП-924/3', days: [{ d: '2026-09-28', l: [{ n: 2, s: 'Химия', r: '103' }] }] };
  const merged = combineGroups(mine, [['ИСП-924/2', theirs], ['ИСП-924/3', third], ['ИСП-924/4', null]]);
  assert.deepEqual(merged.groupNames, ['ИСП-924/1', 'ИСП-924/2', 'ИСП-924/3', 'ИСП-924/4']);
  // Общая — одна строка с отметками всех; разные кабинеты — разные строки,
  // своя выше; пары без своей — без 0.
  assert.deepEqual(merged.days[0].l.map((l) => [l.n, l.s, l.r || null, l.slots]), [
    [1, 'Физика', '101', [0, 1]],
    [2, 'Химия', '102', [0]],
    [2, 'Химия', '103', [1, 2]],
    [3, 'Право', null, [1]],
  ]);
  assert.equal(combineGroups(mine, []), mine);
  // Подгруппы своей группы — по номеру, без себя и без чужих.
  const groups = ['ИСП-924/2', 'ИСП-924/1', 'ИСП-9241/1', 'ИСП-924', 'ИСП-924/10'].map((n) => ({ id: n, name: n }));
  assert.deepEqual(subgroupsOf('ИСП-924/1', groups).map((g) => g.name), ['ИСП-924/2', 'ИСП-924/10']);
  assert.deepEqual(subgroupsOf('ИСП-924', groups), []);
  // Подписи у пар: подгруппы той же группы, что своя, — коротко.
  assert.deepEqual(shortLabels(['ИСП-924/1', 'ИСП-924/2', 'ИСП-925/1']), ['/1', '/2', 'ИСП-925/1']);
  assert.deepEqual(shortLabels(['ДИ-926', 'ИСП-924/2']), ['ДИ-926', 'ИСП-924/2']);
  // Пара не у своей — у кого именно; длинный список не влез бы в строку.
  const four = ['ИСП-924/1', 'ИСП-924/2', 'ИСП-924/3', 'ИСП-924/4'];
  assert.equal(onlyAt([3], four), 'Только у /4');
  assert.equal(onlyAt([3, 1], four), 'Только у /2, /4');
  assert.equal(onlyAt([1], ['ДИ-926', 'БД-1125']), 'Только у БД-1125');
  assert.equal(onlyAt([1, 2, 3], ['ДИ-926', 'БД-1125', 'ИСП-924/2', 'ПК-926']), 'Только у других групп');
  // Снимок до веб-0.2.0 лежал склеенным с подписями — свои обратно.
  const old = { g: 'isp-924-1', gn: 'ИСП-924/1', days: [{ d: '2026-09-28', l: [
    { n: 1, s: 'Физика', r: '101' },
    { n: 2, s: 'Химия', r: '102', gr: 'ИСП-924/1' },
    { n: 2, s: 'Химия', r: '103', gr: 'ИСП-924/2' },
    { n: 3, s: 'Право', o: 1, gr: 'ИСП-924/2' },
  ] }] };
  // Свои пары обратно — без чужих и без своей подписи.
  const own = ownOnly(old);
  assert.deepEqual(own.days[0].l, mine.days[0].l);
  // У преподавателя подпись группы — не «чужая пара».
  const teacher = { kind: 'teacher', gn: 'Банкрофт', days: [{ d: 'x', l: [{ n: 1, s: 'А', gr: 'ИСП-1' }] }] };
  assert.equal(ownOnly(teacher).days[0].l.length, 1);
});

test('поиск и буквы', () => {
  assert.equal(matchesQuery('ИСП-924/1', 'исп924'), true);
  assert.equal(matchesQuery('ИСП-924/1', 'исп 924'), true);
  assert.equal(matchesQuery('Арасака Ёринобу', 'еринобу'), true);
  assert.equal(matchesQuery('ИСП-924/1', 'дп'), false);
  assert.equal(matchesQuery('что угодно', '  '), true);
  assert.equal(matchesQuery('Алагян Оник Левонович', 'alag'), true);
  assert.equal(matchesQuery('Хабибуллина Анна', 'khabib'), true);
  assert.equal(matchesQuery('ИСП-924/1', 'isp924'), true);
  assert.equal(matchesQuery('ИСП-924/1', 'bcg'), true);
  assert.equal(matchesQuery('Жданов Юрий', ';lfyjd'), true);
  assert.equal(matchesQuery('Алагян Оник Левонович', 'zzz'), false);
  assert.equal(letterOf('Ёринобу Арасака'), 'Е');
  assert.equal(letterOf('01-26.РКИ'), '0–9');
  assert.equal(letterOf('«Кавычки»'), '#');
  assert.deepEqual(lettered([{ name: 'Б1' }, { name: 'А1' }, { name: 'Б2' }], (x) => x.name)
    .map((s) => [s.letter, s.rows.length]), [['Б', 2], ['А', 1]]);
});

test('плитки выбора минут — как в приложении (tileLabel в ReminderDialog.kt)', () => {
  const labels = [10, 15, 20, 30, 45, 60, 90, 120, 180, 240].map(tileLabel);
  assert.deepEqual(labels, [
    ['10', 'мин'], ['15', 'мин'], ['20', 'мин'], ['30', 'мин'], ['45', 'мин'],
    ['1', 'час'], ['1,5', 'часа'], ['2', 'часа'], ['3', 'часа'], ['4', 'часа'],
  ]);
});

test('свои звонки дня заменяют обычные, и только у этого дня', () => {
  const short = { 1: ['09:00', '10:00'], 2: ['10:10', '11:10'] };
  const body = cleanSchedule({
    g: 'a', gn: 'А', bells: { 1: ['09:00', '10:30'], 2: ['10:40', '12:10'], 3: ['12:30', '14:00'] },
    days: [
      { d: '2026-10-05', l: [{ n: 1, s: 'Физика' }], bl: { ...short, 3: 'мусор', 4: ['12:40', 7] } },
      { d: '2026-10-06', l: [{ n: 1, s: 'Физика' }], bl: 'мусор' },
    ],
  });
  assert.deepEqual(body.days[0].bl, { ...short, 4: ['12:40'] });
  assert.equal('bl' in body.days[1], false);
  assert.equal(lessonTime(dayBells(body, body.days[0]), 2), '10:10–11:10');
  // Свои — целиком: пары, которой в них нет, во времени дня нет.
  assert.equal(lessonTime(dayBells(body, body.days[0]), 3), null);
  assert.equal(lessonTime(dayBells(body, body.days[1]), 2), '10:40–12:10');
  const at = (h, m) => ({ date: '2026-10-05', sec: h * 3600 + m * 60 });
  assert.equal(currentLessonNumber(bellsOn(body, '2026-10-05'), '2026-10-05', at(10, 20)), 2);
  assert.equal(currentLessonNumber(body.bells, '2026-10-05', at(10, 20)), 1);
  assert.deepEqual(bellsOn(body, '2026-10-07'), body.bells);
  assert.deepEqual(bellsOn(null, '2026-10-07'), {});

  // День, которого у своей группы нет, приходит от другой — со своими звонками.
  const mine = { g: 'a', gn: 'А', bells: body.bells, days: [{ d: '2026-10-03', l: [] }, { d: '2026-10-06', l: [] }] };
  const merged = combineGroups(mine, [['Б', body]]);
  assert.deepEqual(merged.days.map((d) => [d.d, !!d.bl]),
    [['2026-10-03', false], ['2026-10-05', true], ['2026-10-06', false]]);
});

test('дни пересдачи: один день с днём недели, диапазон в месяце и через месяц', function () {
  assert.equal(dayRange('2026-10-16', '2026-10-16'), '16 октября, пятница');
  assert.equal(dayRange('2026-10-12', '2026-10-23'), '12–23 октября');
  assert.equal(dayRange('2026-10-28', '2026-11-03'), '28 октября – 3 ноября');
});

test('сводка дня: свои неотменённые пары по номерам и конец последней', () => {
  const bells = { 1: ['09:00', '10:30'], 2: ['10:40', '12:10'], 5: ['16:00', '17:30'] };
  assert.equal(daySummary([{ n: 1, s: 'А' }, { n: 2, s: 'Б' }], [], bells), '2 пары · до 12:10');
  // Две подгруппы в одну пару — одна пара; отменённая не считается.
  assert.equal(daySummary([{ n: 1, s: 'А' }, { n: 1, s: 'Б' }, { n: 2, s: 'В', x: 1 }], [], bells), '1 пара · до 10:30');
  // Чужие (только у других выбранных групп) — не свои.
  assert.equal(daySummary([{ n: 1, s: 'А', slots: [0] }, { n: 5, s: 'Б', slots: [1] }], ['А', 'Б'], bells), '1 пара · до 10:30');
  // Конца в сетке нет — только счёт; своих нет — ничего.
  assert.equal(daySummary([{ n: 3, s: 'А' }], [], bells), '1 пара');
  assert.equal(daySummary([{ n: 1, s: 'А', x: 1 }], [], bells), null);
  assert.equal(daySummary([], [], bells), null);
  // Своих нет, у другой выбранной есть — чья.
  assert.equal(daySummary([{ n: 1, s: 'А', slots: [1] }], ['ИСП-924/1', 'ИСП-924/2'], bells), 'Пары только у /2');
});

test('открыть список: сегодня, после последнего звонка — завтра', () => {
  const bells = { 1: ['09:00', '10:30'], 6: ['17:40', '19:10'] };
  const at = (h, m) => ({ date: '2026-10-29', sec: h * 3600 + m * 60 });
  assert.equal(openingDay(bells, at(12, 0)), '2026-10-29');
  assert.equal(openingDay(bells, at(19, 9)), '2026-10-29');
  assert.equal(openingDay(bells, at(19, 10)), '2026-10-30');
  // Сетки нет — сегодня.
  assert.equal(openingDay({}, at(23, 0)), '2026-10-29');
});

test('поздравление только в праздник', async () => {
  const { holidayNote } = await import('../assets/js/ui/days.js');
  assert.equal(holidayNote('2027-01-08'), '🎄 С Новым годом!');
  assert.equal(holidayNote('2027-01-07'), '⭐ С Рождеством!');
  assert.equal(holidayNote('2026-11-04'), '🤝 С Днём народного единства!');
  assert.equal(holidayNote('2027-01-09'), null);
});

test('«Следующая неделя» — перед понедельником, кроме первого дня списка', async () => {
  const { startsNextWeek } = await import('../assets/js/ui/days.js');
  // Воскресенье → понедельник.
  assert.equal(startsNextWeek('2026-11-15', '2026-11-16'), true);
  // Суббота → воскресенье — та же неделя.
  assert.equal(startsNextWeek('2026-11-14', '2026-11-15'), false);
  // В расписании практики воскресенья может не быть.
  assert.equal(startsNextWeek('2026-12-12', '2026-12-14'), true);
  assert.equal(startsNextWeek(null, '2026-12-14'), false);
  // Соседние дни посреди недели.
  assert.equal(startsNextWeek('2026-11-16', '2026-11-17'), false);
  assert.equal(startsNextWeek('2026-11-16', '2026-11-16'), false);
});

test('компактный вид: ширина сама, выбор человека сильнее', async () => {
  const { compactOn } = await import('../assets/js/ui/dom.js');
  // Не выбирали — решает ширина экрана.
  assert.equal(compactOn(null, true), true);
  assert.equal(compactOn(null, false), false);
  // Выбрали — так и показывать на любой ширине.
  assert.equal(compactOn(true, false), true);
  assert.equal(compactOn(false, true), false);
});

test('строка о службе: проверка, правка колледжа, сбой', async () => {
  // Модуль экрана тянет полоску недели и состояние страницы, а они на загрузке
  // трогают window и разметку.
  globalThis.window = { addEventListener: function () {}, pageYOffset: 0 };
  globalThis.document = { querySelector: function () { return null; }, getElementById: function () { return null; } };
  const { serviceLine } = await import('../assets/js/ui/today.js');
  const app = (server, fetchedAt) => ({ server: () => server, fetchedAt: () => fetchedAt || 0 });
  // Обычное: время последней удачной проверки на сервере, без слов о телефоне.
  const at = new Date();
  at.setHours(19, 38, 0, 0);
  assert.equal(serviceLine(app({ status: 'ok', checked: at.toISOString() })), 'Последняя проверка на сервере: 19:38');
  // Проверяли вчера — со словом «вчера», как в приложении.
  const yesterday = new Date(at.getTime());
  yesterday.setDate(yesterday.getDate() - 1);
  assert.equal(serviceLine(app({ status: 'ok', checked: yesterday.toISOString() })),
    'Последняя проверка на сервере: вчера в 19:38');
  // Колледж правит — ожидание; служба не читает — сбой.
  const since = new Date(Date.now() - 5 * 60000).toISOString();
  assert.equal(serviceLine(app({ status: 'editing', since: since })), 'Колледж правит таблицу ' + sinceShort(since));
  assert.equal(serviceLine(app({ status: 'stale', since: since })), 'Сервер не читает таблицу ' + sinceShort(since));
  // О службе знать нечего — остаётся время проверки телефона.
  assert.match(serviceLine(app({ status: 'unreachable' }, at.getTime())), /^проверено /);
  assert.equal(serviceLine(app({ status: 'ok' }, 0)), 'ещё не проверялось');
});

test('короткие названия: по умолчанию полные, словарь — с заглавной', async () => {
  const store = await import('../assets/js/store.js');
  const { subjectFormatter } = await import('../assets/js/ui/days.js');
  const lesson = { s: 'Основы алгоритмизации и программирования', sn: 'алгоритмы' };
  // Переключатель не трогали и выключали — полное название, слово словаря не меняется.
  store.remove('shortSubjects');
  assert.equal(subjectFormatter()(lesson), lesson.s);
  store.set('shortSubjects', false);
  assert.equal(subjectFormatter()(lesson), lesson.s);
  assert.equal(lesson.sn, 'алгоритмы');
  // Включили — короткое, первая буква заглавная.
  store.set('shortSubjects', true);
  assert.equal(subjectFormatter()(lesson), 'Алгоритмы');
  assert.equal(lesson.sn, 'алгоритмы');
  // Своё название важнее словаря и switch не спрашивает.
  store.set('subjectShorts', { 'Основы алгоритмизации и программирования': 'Алгоритмы и структуры' });
  assert.equal(subjectFormatter()(lesson), 'Алгоритмы и структуры');
  store.remove('subjectShorts');
  store.remove('shortSubjects');
});

test('установка: кнопка, подсказка на айфоне или ничего', async () => {
  const { installKind } = await import('../assets/js/ui/dom.js');
  // Уже открыт значком — предлагать нечего ни на айфоне, ни с кнопкой браузера.
  assert.equal(installKind(true, true, true), null);
  assert.equal(installKind(true, false, false), null);
  // Браузер даёт установку — кнопка.
  assert.equal(installKind(false, true, false), 'prompt');
  // На айфоне установки из браузера нет — подсказка про «Поделиться».
  assert.equal(installKind(false, false, true), 'ios');
  // Ни установки, ни айфона — строки нет.
  assert.equal(installKind(false, false, false), null);
});

test('сравнение показывает дни обеих групп и совмещает только одинаковые пары', async () => {
  const { comparisonDays, comparisonRows } = await import('../assets/js/ui/compare.js');
  const first = { n: 1, s: 'Рисунок', r: '312' };
  const main = { days: [{ d: '2026-12-14', l: [first] }] };
  const other = { days: [
    { d: '2026-12-14', st: 'practice' },
    { d: '2026-12-15', un: 'missing' },
  ] };
  const days = comparisonDays(main, other, '2026-12-14');
  assert.deepEqual(days.map(day => day.d), ['2026-12-14', '2026-12-15']);
  assert.equal(days[0].right.st, 'practice');
  assert.equal(days[1].left, undefined);
  assert.equal(comparisonRows([first], [first])[0].common, first);
  assert.equal(comparisonRows([first], [{ ...first, sn: 'Рис. (зачёт)' }])[0].common, null);
  assert.equal(comparisonRows([first], [{ ...first, r: '201' }])[0].common, null);
  assert.equal(comparisonRows([first], [first, { ...first, r: '201' }])[0].common, null);
  assert.deepEqual(comparisonRows([first], [{ ...first, n: 7 }]).map(row => row.number), [1, 7]);
});
