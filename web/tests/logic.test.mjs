import test from 'node:test';
import assert from 'node:assert/strict';

import {
  coversDay, bellsOn, cleanSchedule, combineGroups, currentLessonNumber, dayBells, dayIndex, daySummary,
  openingDay, daysWithGaps, freeDay, freeOwnDay, startsFreePair, stateDayText, stateWord, teacherNow, lessonTime,
  ownOnly, possibleAnthem, refreshDue, hasCredit, onlyAt, rememberSubjects, shortLabels, subgroupsOf, subjectCatalogRows,
  subjectRows, unreadNotes, windowMark, withoutCredit,
} from '../assets/js/schedule.js';

test('гимн возможен только на очной первой паре в главном корпусе в 08:20', () => {
  const first = { n: 1, s: 'Рисунок', r: '312' };
  const bells = { 1: ['08:20', '09:50'] };
  assert.equal(possibleAnthem(first, bells), true);
  assert.equal(possibleAnthem({ ...first, r: ' 403А ' }, bells), true);
  assert.equal(possibleAnthem(first, dayBells({ bells }, { bl: { 1: ['09:00'] } })), false);
  assert.equal(possibleAnthem(first, {}), false);
  for (const change of [{ n: 2 }, { o: 1 }, { x: 1 }, { r: null }, { r: '55' }, { r: '55/1' }, { r: 'Восход 222' }]) {
    assert.equal(possibleAnthem({ ...first, ...change }, bells), false);
  }
});

test('опрос следует сетке дня, включая сокращённые пары, седьмую пару и паузу ночью', () => {
  const date = '2027-01-11';
  const starts = ['08:20', '10:00', '11:50', '13:30', '15:20', '17:00', '18:40'];
  const bl = Object.fromEntries(starts.map((t, i) => [i + 1, [t]]));
  const schedule = { bells: { 1: ['09:00'] }, days: [{ d: date, bl }] };
  const morning = Date.parse(date + 'T00:00:00+07:00');
  const hits = [];
  for (let m = 0; m < 1440; m++) {
    const ms = morning + m * 60000;
    assert.equal(refreshDue(schedule, ms + 19999, ms - 30000, 20), false);
    if (refreshDue(schedule, ms + 20000, ms - 30000, 20)) hits.push(m);
  }
  const planned = hits.filter(m => m % 5 === 0);
  assert.equal(planned.length, 82);
  assert.deepEqual(hits, planned.flatMap(m => [m, m + 2]));
  assert.equal(hits[0], 360);
  assert.equal(planned.at(-1), 23 * 60 + 40);
  for (const m of [690, 790, 1110, 1115, 1120, 1125, 1130]) assert.ok(hits.includes(m));
  assert.equal(refreshDue(schedule, morning + 5 * 3600000, 0, 20), false);
});

test('после плановой проверки ждём повтор службы, между ними сверяемся раз в пять минут', () => {
  const due = Date.parse('2027-01-11T13:20:30+07:00');
  assert.equal(refreshDue(null, due, due - 10000, 30), true);
  assert.equal(refreshDue(null, due + 119999, due, 30), false);
  assert.equal(refreshDue(null, due + 120000, due, 30), true);
  assert.equal(refreshDue(null, due + 120001, due + 120000, 30), false);
  assert.equal(refreshDue(null, due + 420000, due + 120000, 30), true);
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
  // Признак онлайн-пары хранится отдельно. У номера комнаты нет префикса «каб.».
  assert.equal(
    teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [lesson(1, { o: 1, r: '269' })] }] }, at('09:30')),
    'Сейчас 1-я пара, онлайн · 269, ИСП-924/1, до 10:30');
  // Без номера кабинета подпись места не нужна.
  assert.equal(
    teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [lesson(1, { r: null })] }] }, at('09:30')),
    'Сейчас 1-я пара, ИСП-924/1, до 10:30');
  assert.equal(teacherNow(schedule, at('10:35')), 'Свободен с 10:30 до 10:45');
  assert.equal(teacherNow(schedule, at('08:00')), 'Свободен до 09:00');
  assert.equal(teacherNow(schedule, at('15:00')), 'На сегодня пар больше нет');
  // Если последнюю пару отменили, день заканчивается раньше.
  const cancelled = { bells: bells, days: [{ d: '2026-11-16', l: [lesson(1), lesson(2, { x: 1 })] }] };
  assert.equal(teacherNow(cancelled, at('10:35')), 'На сегодня пар больше нет');
  // Непрочитанный день и день без пар дают разные ответы.
  assert.equal(teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [], un: 'missing' }] }, at('09:30')), null);
  assert.equal(teacherNow({ bells: bells, days: [{ d: '2026-11-16', l: [] }] }, at('09:30')), 'Сегодня пар нет');
  const tomorrow = { date: '2026-11-17', sec: 0 };
  const covered = { ...schedule, cov: [day.d, tomorrow.date] };
  assert.equal(teacherNow(covered, tomorrow), 'Сегодня пар нет');
  assert.equal(teacherNow(covered, { date: '2026-11-18', sec: 0 }), null);
  assert.equal(teacherNow(schedule, tomorrow), null);
  const short = { ...schedule, days: [{ ...day, bl: { 1: bells[1], 2: bells[2] } }] };
  assert.equal(teacherNow(short, at('12:25')), null);
  assert.equal(teacherNow(short, at('09:30')), teacherNow(schedule, at('09:30')));
  const remote = lesson(1, { o: 1, r: '55', gr: 'ИСП-924/2' });
  const mixed = { ...schedule, days: [{ ...day, l: [lesson(1), remote, remote] }] };
  assert.equal(teacherNow(mixed, at('09:30')), 'Сейчас 1-я пара, каб. 214, онлайн · 55, ИСП-924/1, ИСП-924/2, до 10:30');
});

test('таблица сокращений: зачётный вариант — та же строка', () => {
  const days = [{ d: '2026-11-16', l: [
    { n: 1, s: 'Экономика отрасли', sn: 'экономика' },
    { n: 2, s: 'Экономика отрасли ЗАЧЕТ', sn: 'экономика (зачёт)' },
    { n: 3, s: 'Экономика отрасли', sn: 'экономика' },
    // Отменённые пары не входят в таблицу сокращений.
    { n: 4, s: 'Физика', x: 1 },
  ] }];
  const rows = subjectRows(days);
  assert.equal(rows.length, 1);
  // Пользовательское сокращение относится к обоим вариантам названия.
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
  // Дни за пределами cov не добавляются.
  const outside = daysWithGaps({ cov: ['2026-09-28', '2026-10-03'], days: schedule.days });
  assert.deepEqual(outside.map((d) => d.d), ['2026-10-03', '2026-10-05']);
  assert.equal(dayIndex(days, '2026-10-04'), 1);
  assert.equal(dayIndex(days, '2026-10-10'), 2);
  assert.equal(dayIndex(days, '2026-09-01'), 0);
});

test('ошибка в дате не превращается в другой день или год пустых карточек', () => {
  const days = [{ d: '2026-12-30' }, { d: '2027-01-02' }];
  const cov = ['2026-12-30', '2027-01-02'];
  assert.deepEqual(daysWithGaps({ days, cov }).map(day => day.d),
    ['2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02']);
  const wrongYear = [{ d: '2025-12-30' }, { d: '2027-01-02' }];
  assert.deepEqual(daysWithGaps({ days: wrongYear, cov: ['2025-12-30', '2027-01-02'] }), wrongYear);
  assert.throws(() => cleanSchedule({ g: 'a', days: [{ d: '2027-02-29' }] }));
  assert.equal(cleanSchedule({ g: 'a', days: [{ d: '2028-02-29' }] }).days[0].d, '2028-02-29');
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
  // Непрочитанный будний день нельзя считать свободным.
  assert.equal(freeOwnDay(body.days[2], []), false);
  // В расписании преподавателя нужны названия затронутых групп.
  assert.deepEqual(unreadNotes({ d: '2026-09-30', l: [], un: 'missing', ug: ['ПХД-923/1'] }),
    ['Сервер не смог прочитать этот день у ПХД-923/1: пар с ней может не хватать.']);
  assert.deepEqual(unreadNotes({ d: '2026-09-29', l: [], un: 'kept', ug: ['А-1', 'Б-1', 'В-1'] }),
    ['Сервер не смог прочитать этот день у А-1, Б-1 и В-1: пары с ними — какими были до этого.']);
  const many = Array.from({ length: 21 }, (_, i) => 'Г-' + i);
  assert.deepEqual(unreadNotes({ d: '2026-09-30', l: [], un: 'missing', ug: many }),
    ['Сервер не смог прочитать этот день у 21 группы: пар с ними может не хватать.']);
  // Для отсутствующих и сохранённых пар нужны разные строки. Поле uk должно сохраниться при разборе ответа.
  const mixed = cleanSchedule({ g: 't', gn: 'Т', days: [
    { d: '2026-09-21', l: [], un: 'missing', ug: ['Э-1125'], uk: ['МФ-926/1', 'СКД-926', 7] },
  ] });
  assert.deepEqual(unreadNotes(mixed.days[0]), [
    'Сервер не смог прочитать этот день у Э-1125: пар с ней может не хватать.',
    'Сервер не смог прочитать этот день у МФ-926/1 и СКД-926: пары с ними — какими были до этого.',
  ]);
  // Пометка другой группы относится только к ней и видна в пределах основного расписания.
  const merged = combineGroups({ gn: 'А', days: [{ d: '2026-09-28', l: [] }] },
    [['Б', { days: [{ d: '2026-09-28', l: [], un: 'missing' }, { d: '2026-10-02', l: [], un: 'missing' }] }]]);
  assert.deepEqual(merged.days.map((d) => d.d), ['2026-09-28']);
  assert.equal(merged.days[0].un, undefined);
  assert.deepEqual(unreadNotes(merged.days[0]), ['Сервер не смог прочитать этот день у Б: её пар здесь нет.']);
});

test('свободный день', () => {
  assert.equal(freeDay({ d: '2026-10-04', l: [] }), 'Выходной');
  assert.equal(freeDay({ d: '2026-10-05', l: [], absent: true }), 'Выходной');
  // 29 сентября — 272-й день года. Индекс фразы для преподавателя равен 272 % 4, для студента — 272 % 5.
  assert.equal(freeDay({ d: '2026-09-29', l: [] }, true), 'Пар нет. Повезло');
  assert.equal(freeDay({ d: '2026-09-30', l: [] }, true), 'Пар нет. Это не ошибка');
  assert.equal(freeDay({ d: '2026-09-29', l: [] }), 'Пар нет. Совсем');
  assert.equal(freeDay({ d: 'не дата', l: [] }), 'Пар нет');
  // Фразы о двух свободных днях и об утре доступны только студентам.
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
  // Пустой или неизвестный статус означает обычный учебный день.
  assert.equal(stateWord(undefined), null);
  assert.equal(stateWord('что-то'), null);
  // Пометка одна и та же. В пустом дне она начинается с заглавной буквы.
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
  // Общие пары объединяются, разные кабинеты дают отдельные строки. Индекс 0 отмечает свою группу.
  assert.deepEqual(merged.days[0].l.map((l) => [l.n, l.s, l.r || null, l.slots]), [
    [1, 'Физика', '101', [0, 1]],
    [2, 'Химия', '102', [0]],
    [2, 'Химия', '103', [1, 2]],
    [3, 'Право', null, [1]],
  ]);
  assert.equal(combineGroups(mine, []), mine);
  // Подгруппы с тем же общим именем сортируются по номеру, текущая исключается.
  const groups = ['ИСП-924/2', 'ИСП-924/1', 'ИСП-9241/1', 'ИСП-924', 'ИСП-924/10'].map((n) => ({ id: n, name: n }));
  assert.deepEqual(subgroupsOf('ИСП-924/1', groups).map((g) => g.name), ['ИСП-924/2', 'ИСП-924/10']);
  assert.deepEqual(subgroupsOf('ИСП-924', groups), []);
  // Только подгруппам своей группы достаточно номера.
  assert.deepEqual(shortLabels(['ИСП-924/1', 'ИСП-924/2', 'ИСП-925/1']), ['/1', '/2', 'ИСП-925/1']);
  assert.deepEqual(shortLabels(['ДИ-926', 'ИСП-924/2']), ['ДИ-926', 'ИСП-924/2']);
  // Вместо длинного списка групп используется общая подпись.
  const four = ['ИСП-924/1', 'ИСП-924/2', 'ИСП-924/3', 'ИСП-924/4'];
  assert.equal(onlyAt([3], four), 'Только у /4');
  assert.equal(onlyAt([3, 1], four), 'Только у /2, /4');
  assert.equal(onlyAt([1], ['ДИ-926', 'БД-1125']), 'Только у БД-1125');
  assert.equal(onlyAt([1, 2, 3], ['ДИ-926', 'БД-1125', 'ИСП-924/2', 'ПК-926']), 'Только у других групп');
  // До веб-0.2.0 расписания подгрупп хранились вместе, с названиями в gr.
  const old = { g: 'isp-924-1', gn: 'ИСП-924/1', days: [{ d: '2026-09-28', l: [
    { n: 1, s: 'Физика', r: '101' },
    { n: 2, s: 'Химия', r: '102', gr: 'ИСП-924/1' },
    { n: 2, s: 'Химия', r: '103', gr: 'ИСП-924/2' },
    { n: 3, s: 'Право', o: 1, gr: 'ИСП-924/2' },
  ] }] };
  // После миграции остаются только свои пары без подписи группы.
  const own = ownOnly(old);
  assert.deepEqual(own.days[0].l, mine.days[0].l);
  // В расписании преподавателя gr обозначает группу занятия.
  const teacher = { kind: 'teacher', gn: 'Банкрофт', days: [{ d: 'x', l: [{ n: 1, s: 'А', gr: 'ИСП-1' }] }] };
  assert.equal(ownOnly(teacher).days[0].l.length, 1);
});

test('общий список различает занятие и зачёт в сокращённом названии', () => {
  const lesson = { n: 1, s: 'Физика' };
  const schedule = (entry) => ({ days: [{ d: '2026-12-21', l: [entry] }] });
  const credit = { ...lesson, sn: 'Физ. (зачёт)' };
  const merged = combineGroups(schedule(lesson), [['Г/2', schedule(credit)]]);
  assert.deepEqual(merged.days[0].l.map(row => row.slots), [[0], [1]]);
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
  // Особое расписание звонков полностью заменяет обычное, даже если в нём меньше пар.
  assert.equal(lessonTime(dayBells(body, body.days[0]), 3), null);
  assert.equal(lessonTime(dayBells(body, body.days[1]), 2), '10:40–12:10');
  const noStart = cleanSchedule({ g: 'a', days: [], bells: { 1: [null, '09:50'] } });
  assert.equal(lessonTime(noStart.bells, 1), null);
  const at = (h, m) => ({ date: '2026-10-05', sec: h * 3600 + m * 60 });
  assert.equal(currentLessonNumber(bellsOn(body, '2026-10-05'), '2026-10-05', at(10, 20)), 2);
  assert.equal(currentLessonNumber(body.bells, '2026-10-05', at(10, 20)), 1);
  assert.deepEqual(bellsOn(body, '2026-10-07'), body.bells);
  assert.deepEqual(bellsOn(null, '2026-10-07'), {});

  // День из расписания другой группы сохраняет свои звонки.
  const mine = { g: 'a', gn: 'А', bells: body.bells, days: [{ d: '2026-10-03', l: [] }, { d: '2026-10-06', l: [] }] };
  const merged = combineGroups(mine, [['Б', body]]);
  assert.deepEqual(merged.days.map((d) => [d.d, !!d.bl]),
    [['2026-10-03', false], ['2026-10-05', true], ['2026-10-06', false]]);
});

test('сводка дня: свои неотменённые пары по номерам и конец последней', () => {
  const bells = { 1: ['09:00', '10:30'], 2: ['10:40', '12:10'], 5: ['16:00', '17:30'] };
  assert.equal(daySummary([{ n: 1, s: 'А' }, { n: 2, s: 'Б' }], [], bells), '2 пары · до 12:10');
  // Одновременные занятия подгрупп считаются одной парой. Отменённые пары не учитываются.
  assert.equal(daySummary([{ n: 1, s: 'А' }, { n: 1, s: 'Б' }, { n: 2, s: 'В', x: 1 }], [], bells), '1 пара · до 10:30');
  // Пары только других групп не влияют на длительность своего учебного дня.
  assert.equal(daySummary([{ n: 1, s: 'А', slots: [0] }, { n: 5, s: 'Б', slots: [1] }], ['А', 'Б'], bells), '1 пара · до 10:30');
  // При неизвестном времени окончания достаточно числа пар. Для пустого дня сводки нет.
  assert.equal(daySummary([{ n: 3, s: 'А' }], [], bells), '1 пара');
  assert.equal(daySummary([{ n: 1, s: 'А', x: 1 }], [], bells), null);
  assert.equal(daySummary([], [], bells), null);
  // Если занятия есть только у другой группы, в сводке указывается её название.
  assert.equal(daySummary([{ n: 1, s: 'А', slots: [1] }], ['ИСП-924/1', 'ИСП-924/2'], bells), 'Пары только у /2');
});

test('открыть список: сегодня, после последнего звонка — завтра', () => {
  const bells = { 1: ['09:00', '10:30'], 6: ['17:40', '19:10'] };
  const at = (h, m) => ({ date: '2026-10-29', sec: h * 3600 + m * 60 });
  assert.equal(openingDay(bells, at(12, 0)), '2026-10-29');
  assert.equal(openingDay(bells, at(19, 9)), '2026-10-29');
  assert.equal(openingDay(bells, at(19, 10)), '2026-10-30');
  // Без расписания звонков список открывается на сегодняшнем дне.
  assert.equal(openingDay({}, at(23, 0)), '2026-10-29');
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

test('в день с новой сеткой занятия идут с 08:20 до 20:10', () => {
  const date = '2027-01-11';
  const at = (h, m) => ({ date, sec: h * 3600 + m * 60 });
  const bells = { 1: ['08:20', '09:50'], 2: ['10:00', '11:30'], 3: ['11:50', '13:20'],
    4: ['13:30', '15:00'], 5: ['15:20', '16:50'], 6: ['17:00', '18:30'], 7: ['18:40', '20:10'] };
  const schedule = { bells: { 1: ['09:00', '10:30'] }, days: [{ d: date, bl: bells }] };
  const grid = bellsOn(schedule, date);
  assert.equal(currentLessonNumber(grid, date, at(8, 20)), 1);
  assert.equal(currentLessonNumber(grid, date, at(11, 40)), null);
  assert.equal(currentLessonNumber(grid, date, at(19, 20)), 7);
  assert.equal(openingDay(grid, at(20, 9)), date);
  assert.equal(openingDay(grid, at(20, 10)), '2027-01-12');
  assert.equal(lessonTime(bellsOn(schedule, '2026-12-21'), 1), '09:00–10:30');
});
