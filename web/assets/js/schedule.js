// Расписание: окно дней, пропущенные дни, другие выбранные группы, идущая пара.
// Правила те же, что в приложении (ScheduleRepository.kt, ScheduleMerge.kt,
// DayList.kt, DayFormat.kt).

import { addDays, dayOfYear, isDate, plural, weekday } from './time.js';
import { isCancelled, isOnline, onlineLabel, pairLabel, roomLabel } from './format.js';
import { ownOnly } from './group-merge.js';

/** Дней в окне: эта неделя и следующая, с понедельника. */
export var DAYS = 14;

/**
 * Отметка окна: понедельник и размер. Сменилась неделя — окно перезапрашивается,
 * даже если таблица на сервере та же.
 */
export function windowMark(from) {
  return from + '/' + DAYS;
}

export { isNeighbours, ownOnly, MAX_GROUPS, combineGroups } from './group-merge.js';

/**
 * Подписи групп для значков (shortLabels в GroupMarks.kt): подгруппы той же
 * группы, что своя, — коротко, «/1», «/2»; остальные — полным названием.
 */
export function shortLabels(names) {
  var m = /^(.+)\/(\d+)$/.exec(String(names[0] || '').trim());
  return names.map(function (name) {
    var n = /^(.+)\/(\d+)$/.exec(String(name).trim());
    return m && n && n[1] === m[1] ? '/' + n[2] : name;
  });
}

/**
 * Подпись пары, которой нет у своей группы: «Только у /4», «Только у /2, БД-1125».
 * Длинный список в узкой строке не читается — тогда «Только у других групп»:
 * кто именно, видно по значкам под временем.
 */
export function onlyAt(slots, names) {
  var labels = shortLabels(names);
  var whose = (slots || []).slice().sort(function (a, b) { return a - b; }).map(function (i) { return labels[i]; })
    .filter(Boolean).join(', ');
  return !whose || whose.length > ONLY_AT_MAX ? 'Только у других групп' : 'Только у ' + whose;
}

var ONLY_AT_MAX = 20;

/** Остальные подгруппы своей группы по номеру: для «ИСП-924/1» — «ИСП-924/2», … */
export function subgroupsOf(name, groups) {
  var m = /^(.+)\/(\d+)$/.exec(String(name || '').trim());
  if (!m) return [];
  return (groups || []).map(function (g) {
    var n = /^(.+)\/(\d+)$/.exec(String(g.name || '').trim());
    return n && n[1] === m[1] && g.name.trim() !== name.trim() ? { n: Number(n[2]), g: g } : null;
  }).filter(Boolean)
    .sort(function (a, b) { return a.n - b.n; })
    .map(function (x) { return x.g; });
}

// Пометка зачёта или экзамена в названии из таблицы: «Экономика отрасли ЗАЧЕТ» —
// тот же предмет, что без неё, и своё имя в таблице сокращений у обоих вариантов одно.
var CREDIT_MARK = /\s+(?:\(зач[её]ты?\)|зач[её]ты?)\s*$/i;

export function withoutCredit(subject) {
  return subject.replace(CREDIT_MARK, '').trim();
}

export function hasCredit(lesson) {
  return CREDIT_MARK.test(lesson.s) || CREDIT_MARK.test(lesson.sn || '');
}

function subjectBase(subject) {
  return withoutCredit(subject).replace(/\s+экзамен\s*$/i, '').trim() || subject;
}

export function subjectKey(subject) {
  return subjectBase(subject).toLowerCase();
}

export function rememberSubjects(catalog, days) {
  var subjects = Object.assign(Object.create(null), catalog || {});
  (days || []).forEach(function (day) {
    (day.l || []).forEach(function (lesson) {
      if (!isCancelled(lesson) && (lesson.sn || !(lesson.s in subjects))) {
        subjects[lesson.s] = lesson.sn ? withoutCredit(lesson.sn) : null;
      }
    });
  });
  return subjects;
}

/**
 * Предметы расписания строками таблицы сокращений: варианты с пометкой таблицы
 * сведены к названию без неё. `names` — все написания, `sn` — подсказка из словаря.
 */
export function subjectRows(days, catalog, custom) {
  var rows = [];
  var seen = Object.create(null);
  var subjects = rememberSubjects(catalog, days);
  Object.keys(custom || {}).forEach(function (name) { if (!(name in subjects)) subjects[name] = null; });
  Object.keys(subjects).forEach(function (name) {
    var base = subjectBase(name);
    var key = base.toLowerCase();
    var row = seen[key];
    if (!row) {
      row = seen[key] = { s: base, names: [], sn: null };
      rows.push(row);
    }
    row.names.push(name);
    if (subjects[name] && (!row.sn || name === base)) row.sn = subjects[name];
  });
  rows.sort(function (a, b) { return a.s.toLowerCase() < b.s.toLowerCase() ? -1 : 1; });
  return rows;
}

export function subjectSourceId(id, teacher) {
  return (teacher ? 'teacher:' : 'group:') + id;
}

export function rememberSubjectSources(history, schedules) {
  var remembered = Object.assign(Object.create(null), history || {});
  schedules.forEach(function (schedule) {
    if (!schedule) return;
    var teacher = schedule.kind === 'teacher';
    var id = subjectSourceId(schedule.g, teacher);
    remembered[id] = rememberSubjects(remembered[id], (teacher ? schedule : ownOnly(schedule)).days);
  });
  return remembered;
}

/** Первым идёт основной источник, затем выбранные группы по порядку. */
export function subjectCatalogRows(sources, history, legacy, custom) {
  var rows = new Map();
  var inactive = new Set();
  Object.keys(history).forEach(function (id) {
    if (!sources.some(function (source) { return source.id === id; })) {
      Object.keys(history[id]).forEach(function (name) { inactive.add(subjectKey(name)); });
    }
  });
  function merge(row, source) {
    var key = subjectKey(row.s);
    var previous = rows.get(key);
    if (previous) previous.names = Array.from(new Set(previous.names.concat(row.names)));
    else rows.set(key, Object.assign(row, { source: source }));
  }
  sources.forEach(function (source) {
    subjectRows(null, history[source.id]).forEach(function (row) { merge(row, source.id); });
  });
  subjectRows(null, legacy, custom).forEach(function (row) {
    var key = subjectKey(row.s);
    if (rows.has(key) || !inactive.has(key)) merge(row, null);
  });
  return Array.from(rows.values()).sort(function (a, b) { return a.s.toLowerCase() < b.s.toLowerCase() ? -1 : 1; });
}

/**
 * Дни, которых нет в ответе, а по листу они есть, — воскресенье или будень без
 * строки. Только между первым и последним пришедшим днём и только внутри
 * `cov`: выдумывать дни за краем листа нельзя. У вставленного `absent`.
 */
export function daysWithGaps(schedule) {
  return gaps(schedule);
}

function gaps(schedule) {
  var present = schedule.days || [];
  if (present.length < 2) return present;
  var cov = schedule.cov || [];
  if (cov.length !== 2 || !isDate(cov[0]) || !isDate(cov[1])) return present;
  var known = present.map(function (d) { return d.d; }).filter(isDate).sort();
  if (!known.length) return present;
  var have = {};
  present.forEach(function (d) { have[d.d] = d; });
  var out = [];
  for (var day = known[0]; day <= known[known.length - 1]; day = addDays(day, 1)) {
    if (have[day]) out.push(have[day]);
    else if (day >= cov[0] && day <= cov[1]) out.push({ d: day, l: [], absent: true });
  }
  return out;
}

/** Первый день не раньше `date`; все раньше — последний. */
export function dayIndex(days, date) {
  for (var i = 0; i < days.length; i++) if (days[i].d >= date) return i;
  return Math.max(0, days.length - 1);
}

/** «09:00» → секунды от полуночи; null — не время. */
export function parseTime(value) {
  var m = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(value || '');
  if (!m) return null;
  var h = Number(m[1]);
  var min = Number(m[2]);
  var s = m[3] ? Number(m[3]) : 0;
  if (h > 23 || min > 59 || s > 59) return null;
  return h * 3600 + min * 60 + s;
}

/**
 * Номер пары, которая идёт сейчас, по сетке звонков. Конец включительно с
 * точностью до секунды: в 10:30:01 пара «до 10:30» уже не идёт.
 */
export function currentLessonNumber(bells, day, now) {
  if (!bells || day !== now.date) return null;
  var keys = Object.keys(bells);
  for (var i = 0; i < keys.length; i++) {
    var range = bells[keys[i]] || [];
    var start = parseTime(range[0]);
    var end = parseTime(range[1]);
    if (start != null && end != null && now.sec >= start && now.sec <= end) {
      var n = parseInt(keys[i], 10);
      if (!isNaN(n)) return n;
    }
  }
  return null;
}

/**
 * «Где преподаватель сейчас» — только по расписанию: идущая пара (номер, место,
 * группы, до скольки), окно между парами или «пар больше нет». Перемен и уходов
 * не знаем, об этом говорит подпись рядом. null — сказать нечего: день служба не
 * прочитала. `now` — {date, sec} (collegeNow).
 */
export function teacherNow(schedule, now) {
  var day = null;
  (schedule.days || []).forEach(function (d) { if (d.d === now.date) day = d; });
  if (!day) return 'Сегодня пар нет';
  // Что в этот день, служба не знает: «свободен» было бы выдумкой.
  if (day.un) return null;
  if (day.absent) return 'Сегодня выходной';
  var bells = dayBells(schedule, day);
  var lessons = (day.l || []).filter(function (l) { return !isCancelled(l); });
  if (!lessons.length) return 'Сегодня пар нет';

  var current = currentLessonNumber(bells, now.date, now);
  if (current != null) {
    var at = lessons.filter(function (l) { return l.n === current; });
    if (at.length) {
      var parts = ['Сейчас ' + pairLabel(current)];
      var place = placeOf(at);
      if (place) parts.push(place);
      var groups = groupsOf(at);
      if (groups) parts.push(groups);
      var range = bells[String(current)] || [];
      if (range[1]) parts.push('до ' + range[1]);
      return parts.join(', ');
    }
  }

  var windows = [];
  lessons.forEach(function (l) {
    var range = bells[String(l.n)] || [];
    var start = parseTime(range[0]);
    if (start != null) windows.push({ start: start, end: parseTime(range[1]), from: range[0], to: range[1] });
  });
  var next = windows.filter(function (w) { return w.start > now.sec; })
    .sort(function (a, b) { return a.start - b.start; })[0];
  if (!next) return 'На сегодня пар больше нет';
  var previous = windows.filter(function (w) { return w.end != null && w.end <= now.sec; })
    .sort(function (a, b) { return b.end - a.end; })[0];
  return previous ? 'Свободен с ' + previous.to + ' до ' + next.from : 'Свободен до ' + next.from;
}

/** Место пары: «онлайн», «каб. 214»; у блока в двух кабинетах — через запятую. */
function placeOf(lessons) {
  var online = lessons.filter(isOnline)[0];
  if (online) return onlineLabel(online);
  var rooms = [];
  lessons.forEach(function (l) {
    var room = roomLabel(l.r);
    if (room && rooms.indexOf(room) < 0) rooms.push(room);
  });
  return rooms.join(', ') || null;
}

/** Группы пары: у преподавателя подпись стоит у каждой. */
function groupsOf(lessons) {
  var names = [];
  lessons.forEach(function (l) {
    var name = (l.gr || '').trim();
    if (name && names.indexOf(name) < 0) names.push(name);
  });
  return names.join(', ') || null;
}

/**
 * Звонки дня: свои, если колледж записал их этому дню в таблице (сокращённые
 * пары), иначе обычные. Свои заменяют обычные целиком.
 */
export function dayBells(schedule, day) {
  return (day && day.bl) || (schedule && schedule.bells) || {};
}

/**
 * С какого дня открыть список (openingDay в DayList.kt): сегодня, а когда
 * последний звонок сегодня уже прозвенел — завтра, как «Аудитории».
 * Сегодняшние пары остаются выше. `now` — {date, sec} (collegeNow).
 */
export function openingDay(bells, now) {
  var last = Object.keys(bells || {}).map(Number).filter(function (n) { return !isNaN(n); })
    .sort(function (a, b) { return b - a; })[0];
  var end = last != null ? parseTime((bells[String(last)] || [])[1]) : null;
  return end != null && now.sec >= end ? addDays(now.date, 1) : now.date;
}

/** Звонки дня по дате: дня в расписании нет — обычные. */
export function bellsOn(schedule, date) {
  var days = (schedule && schedule.days) || [];
  for (var i = 0; i < days.length; i++) if (days[i].d === date) return dayBells(schedule, days[i]);
  return dayBells(schedule, null);
}

/** «09:00–10:30»; одно начало, если конца нет; null — пары нет в сетке. */
export function lessonTime(bells, number) {
  var range = bells && bells[String(number)];
  if (!range || !range[0]) return null;
  return range[1] ? range[0] + '–' + range[1] : range[0];
}

var FREE = [
  'Пар нет. Повезло',
  'Пар нет. Это не ошибка',
  'Пар нет. Совсем',
  'Пусто. Так тоже бывает',
];
/** Ещё одна — только студенту. */
var FREE_STUDENT = ['Пар нет. Можно одичать'];

var STATE_WORDS = { session: 'сессия', holidays: 'каникулы', practice: 'практика' };

/**
 * Календарный график колледжа (stateWord в DayText.kt): день
 * сессии, каникул или практики. Незнакомое состояние — null, обычный день.
 */
export function stateWord(state) {
  return STATE_WORDS[state] || null;
}

/** Пустой день по графику: вместо шутки «пар нет» — что на самом деле. */
export function stateDayText(state) {
  var word = stateWord(state);
  return word ? word.charAt(0).toUpperCase() + word.slice(1) : null;
}

/**
 * Что написать в день без пар (freeDay в DayList.kt — правила одни).
 * Строка выбирается по дате. Воскресенье и день, которого в ответе нет, —
 * «Выходной». Студенту: первый из двух свободных — «повезло дважды»,
 * сегодня до полудня — про шторы; преподавателю — только прежние фразы.
 * `now` — {date, sec} (collegeNow).
 */
export function freeDay(day, teacher, freePairStart, now) {
  if (day.absent) return 'Выходной';
  if (!isDate(day.d)) return 'Пар нет';
  if (weekday(day.d) === 6) return 'Выходной';
  if (!teacher) {
    if (freePairStart) return 'Пар нет. Повезло дважды';
    if (now && now.date === day.d && now.sec < 12 * 3600) return 'Пар нет. Можно открыть шторы';
  }
  var phrases = teacher ? FREE : FREE.concat(FREE_STUDENT);
  return phrases[dayOfYear(day.d) % phrases.length];
}

/**
 * Пометки дня, который служба не прочитала (unreadNotes в DayText.kt):
 * своего — без имени, у преподавателя — с группами из `ug` (и `uk`, где пары
 * прежние), у других выбранных групп — с их именами. `kept` — пары прежние,
 * `missing` — их нет.
 */
export function unreadNotes(day) {
  var out = [];
  var base = 'Сервер не смог прочитать этот день';
  if (day.un && day.ug && day.ug.length) {
    var many = day.ug.length > 1;
    out.push(base + ' у ' + joinNames(day.ug) + ': ' + (day.un === 'kept'
      ? 'пары с ' + (many ? 'ними' : 'ней') + ' — какими были до этого.'
      : 'пар с ' + (many ? 'ними' : 'ней') + ' может не хватать.'));
    if (day.un === 'missing' && day.uk && day.uk.length) {
      out.push(base + ' у ' + joinNames(day.uk) + ': пары с ' + (day.uk.length > 1 ? 'ними' : 'ней')
        + ' — какими были до этого.');
    }
  } else if (day.un) {
    out.push(base + (day.un === 'kept' ? ' в таблице: пары — какими были до этого.' : ' в таблице.'));
  }
  ['kept', 'missing'].forEach(function (un) {
    var names = (day.unOthers || []).filter(function (o) { return o.un === un; }).map(function (o) { return o.name; });
    if (!names.length) return;
    var many = names.length > 1;
    out.push(base + ' у ' + joinNames(names) + ': ' + (un === 'kept'
      ? (many ? 'их' : 'её') + ' пары — какими были до этого.'
      : (many ? 'их' : 'её') + ' пар здесь нет.'));
  });
  return out;
}

// Больше трёх групп (день без даты задевает все) — числом: список занял бы экран.
function joinNames(names) {
  var n = names.length;
  if (n > 3) return n + (n % 10 === 1 && n % 100 !== 11 ? ' группы' : ' групп');
  return n > 1 ? names.slice(0, -1).join(', ') + ' и ' + names[n - 1] : names[0];
}

/**
 * Под названием дня: «2 пары · до 12:10» (daySummary в DayText.kt). Свои и не
 * отменённые; считаются номера — две подгруппы в одну пару дают одну.
 */
export function daySummary(lessons, groups, bells) {
  var numbers = [];
  (lessons || []).forEach(function (l) {
    if (isCancelled(l)) return;
    if (groups && groups.length && (l.slots || []).indexOf(0) < 0) return;
    if (numbers.indexOf(l.n) < 0) numbers.push(l.n);
  });
  if (!numbers.length) return othersOnly(lessons, groups);
  var range = bells && bells[String(Math.max.apply(null, numbers))];
  var count = plural(numbers.length, 'пара', 'пары', 'пар');
  return range && range[1] ? count + ' · до ' + range[1] : count;
}

/** Своих пар нет, у других выбранных есть: «Пары только у /2». */
function othersOnly(lessons, groups) {
  if (!groups || !groups.length) return null;
  var slots = [];
  (lessons || []).forEach(function (l) {
    if (isCancelled(l)) return;
    (l.slots || []).forEach(function (i) { if (i !== 0 && slots.indexOf(i) < 0) slots.push(i); });
  });
  return slots.length ? 'Пары т' + onlyAt(slots, groups).slice(1) : null;
}

/** День будний, пришёл с сервера и без своих пар — для «повезло дважды». */
export function freeOwnDay(day, groups) {
  if (!day || day.st || day.absent || day.un === 'missing' || !isDate(day.d) || weekday(day.d) === 6) return false;
  var lessons = day.l || [];
  if (!groups || !groups.length) return !lessons.length;
  return lessons.every(function (l) { return (l.slots || []).indexOf(0) < 0; });
}

/** Фраза подходит только к началу двухдневной паузы. */
export function startsFreePair(days, index, groups) {
  var date = days[index].d;
  function free(offset) {
    var day = days[index + offset];
    return day && day.d === addDays(date, offset) && freeOwnDay(day, groups);
  }
  return !!(free(0) && free(1) && !free(-1) && !free(2));
}

/** Есть ли в сохранённом окне сегодняшний день. */
/**
 * День внутри снимка: дни есть и до, и начиная с него. Воскресенья и праздника
 * в ответе нет — снимок с ними вокруг всё равно свежий (как coversToday в приложении).
 */
export function coversDay(schedule, date) {
  var days = (schedule && schedule.days) || [];
  return days.some(function (d) { return d.d >= date; }) && days.some(function (d) { return d.d <= date; });
}

function text(value) {
  if (typeof value === 'string') return value;
  return typeof value === 'number' ? String(value) : undefined;
}

/**
 * Ответ службы — к форме из docs/api.md: поле чужого типа отбрасывается или
 * приводится. Иначе одно такое поле (кабинет числом, звонок строкой)
 * сохранилось бы и вешало страницу на «Загрузке…» при каждом открытии, даже
 * после починки службы. Не похоже на расписание вовсе — исключение:
 * обновление не удалось, прежнее остаётся.
 */
function cleanBells(raw) {
  var out = {};
  if (raw && typeof raw === 'object') {
    Object.keys(raw).forEach(function (n) {
      var range = raw[n];
      if (Array.isArray(range)) out[n] = range.filter(function (t) { return typeof t === 'string'; });
    });
  }
  return out;
}

export function cleanSchedule(body) {
  if (!body || typeof body !== 'object' || typeof body.g !== 'string' || !Array.isArray(body.days)) {
    throw new Error('ответ службы не похож на расписание');
  }
  var out = { g: body.g, gn: text(body.gn) || body.g, gen: text(body.gen) || '', bells: {}, days: [] };
  ['src', 'src_url', 'col', 'kind'].forEach(function (key) {
    var value = text(body[key]);
    if (value) out[key] = value;
  });
  var cov = body.cov;
  if (Array.isArray(cov) && cov.length === 2 && typeof cov[0] === 'string' && typeof cov[1] === 'string') {
    out.cov = [cov[0], cov[1]];
  }
  out.bells = cleanBells(body.bells);
  body.days.forEach(function (day) {
    if (!day || typeof day.d !== 'string') return;
    var clean = { d: day.d, l: [] };
    if (typeof day.row === 'number') clean.row = day.row;
    var own = cleanBells(day.bl);
    if (Object.keys(own).length) clean.bl = own;
    // Календарный график: только известные состояния, прочее — обычный день.
    if (day.st === 'session' || day.st === 'holidays' || day.st === 'practice') clean.st = day.st;
    if (day.un === 'kept' || day.un === 'missing') {
      clean.un = day.un;
      var ug = Array.isArray(day.ug) ? day.ug.filter(function (g) { return typeof g === 'string'; }) : [];
      if (ug.length) clean.ug = ug;
      var uk = Array.isArray(day.uk) ? day.uk.filter(function (g) { return typeof g === 'string'; }) : [];
      if (uk.length) clean.uk = uk;
    }
    (Array.isArray(day.l) ? day.l : []).forEach(function (l) {
      if (!l || typeof l.n !== 'number') return;
      var lesson = { n: l.n, s: text(l.s) || 'Занятие' };
      ['k', 'r', 'u', 'c', 'gr', 'col'].forEach(function (key) {
        var value = text(l[key]);
        if (value) lesson[key] = value;
      });
      // Короткое имя предмета от службы: без него настройка «короткие» молчала бы.
      var short = text(l.sn);
      if (short) lesson.sn = short;
      if (Array.isArray(l.t)) {
        var teachers = l.t.filter(function (t) { return typeof t === 'string'; });
        if (teachers.length) lesson.t = teachers;
      }
      if (l.o) lesson.o = 1;
      if (l.x) lesson.x = 1;
      clean.l.push(lesson);
    });
    out.days.push(clean);
  });
  return out;
}
