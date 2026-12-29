import test from 'node:test';
import assert from 'node:assert/strict';

import {
  addDays, assessment, assessmentTime, collegeNow, dayOfYear, dayRange, dayTitle, formatDurationLong,
  formatSince, hourOf, plural, sinceShort, viceActive, viceAvailable, weekStart, weekday,
} from '../assets/js/time.js';
import {
  dayCaption, dayImageLink, isKnownWebinar, isOnline, isWebLink, kindName, linkEnd, linkHost, onlineLabel,
  roomLabel, sheetLink, shiftColumn, shortenName, tileLabel,
} from '../assets/js/format.js';
import { cleanSchedule } from '../assets/js/schedule.js';
import { letterOf, lettered, queryMatcher } from '../assets/js/search.js';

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
  assert.equal(link, '/v2/day-image/isp-924-2/2026-11-18.png');
  // id бывает длинным, с дефисами и точками — адрес не меняется.
  assert.equal(dayImageLink('01-26-r-ii-gd-d-of-9-nsk', '2026-09-07'), '/v2/day-image/01-26-r-ii-gd-d-of-9-nsk/2026-09-07.png');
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

test('поиск и буквы', () => {
  assert.equal(queryMatcher('исп924')('ИСП-924/1'), true);
  assert.equal(queryMatcher('исп 924')('ИСП-924/1'), true);
  assert.equal(queryMatcher('еринобу')('Арасака Ёринобу'), true);
  assert.equal(queryMatcher('дп')('ИСП-924/1'), false);
  assert.equal(queryMatcher('  ')('что угодно'), true);
  assert.equal(queryMatcher('alag')('Алагян Оник Левонович'), true);
  assert.equal(queryMatcher('khabib')('Хабибуллина Анна'), true);
  assert.equal(queryMatcher('isp924')('ИСП-924/1'), true);
  assert.equal(queryMatcher('bcg')('ИСП-924/1'), true);
  assert.equal(queryMatcher(';lfyjd')('Жданов Юрий'), true);
  assert.equal(queryMatcher('zzz')('Алагян Оник Левонович'), false);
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

test('дни пересдачи: один день с днём недели, диапазон в месяце и через месяц', function () {
  assert.equal(dayRange('2026-10-16', '2026-10-16'), '16 октября, пятница');
  assert.equal(dayRange('2026-10-12', '2026-10-23'), '12–23 октября');
  assert.equal(dayRange('2026-10-28', '2026-11-03'), '28 октября – 3 ноября');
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

test('аттестация: название по периоду, будущие графики доступны сразу', () => {
  const exams = { rows: [{ date: '2026-12-25' }, { date: '2026-12-21' }] };
  const retakes = { rows: [{ slots: [{ from: '2026-12-24', to: '2026-12-28' }] }] };
  const on = (day) => assessment(exams, retakes, '2026-12-' + day);
  assert.deepEqual(on(20), { title: 'Аттестация', first: 'exams', live: true });
  assert.equal(on(21).title, 'Экзамены');
  assert.equal(on(23).title, 'Экзамены');
  assert.equal(on(24).title, 'Аттестация');
  assert.equal(on(25).title, 'Аттестация');
  assert.deepEqual(on(28), { title: 'Пересдачи', first: 'retakes', live: true });
  assert.equal(on(29).live, false);
  assert.equal(assessment(null, retakes, '2026-12-20').first, 'retakes');
  assert.equal(assessment('failed', retakes, '2026-12-26').title, 'Пересдачи');
  assert.equal(assessment(exams, 'failed', '2026-12-22').first, 'exams');
  assert.equal(assessment(null, null, '2026-12-20').live, false);
});

test('одно время обозначает начало, интервал и пояснение сохраняются', () => {
  assert.equal(assessmentTime('17:40'), 'Начало в 17:40');
  assert.equal(assessmentTime(' 8.20 '), 'Начало в 8:20');
  assert.equal(assessmentTime('17:40–19:00'), '17:40–19:00');
  assert.equal(assessmentTime('после консультации'), 'после консультации');
  assert.equal(assessmentTime(''), '');
});
