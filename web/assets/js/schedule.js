// Расписание: окно дней, пропущенные дни, другие выбранные группы, идущая пара.
// Правила те же, что в приложении (ScheduleRepository.kt, ScheduleMerge.kt,
// DayList.kt, DayFormat.kt).

import { addDays, collegeNow, dayOfYear, isDate, plural, weekday } from './time.js';
import { isCancelled, isOnline, onlineLabel, pairLabel, roomLabel, subjectBase, subjectKey, withoutCredit } from './format.js';
import { isNeighbours, onlyAt } from './group-merge.js';

/** Дней в окне: эта неделя и следующая, с понедельника. */
export var DAYS = 14;

/**
 * Отметка окна: понедельник и размер. Сменилась неделя — окно перезапрашивается,
 * даже если таблица на сервере та же.
 */
export function windowMark(from) {
  return from + '/' + DAYS;
}

export { isNeighbours, ownOnly, MAX_GROUPS, combineGroups, shortLabels, onlyAt, subgroupsOf } from './group-merge.js';
export { hasCredit, subjectKey, withoutCredit } from './format.js';

export function rememberSubjects(catalog, days, source) {
  var subjects = Object.assign(Object.create(null), catalog || {});
  (days || []).forEach(function (day) {
    (day.l || []).forEach(function (lesson) {
      if (isCancelled(lesson) || (source && isNeighbours(source, lesson))) return;
      if (lesson.sn || !(lesson.s in subjects)) {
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
    remembered[id] = rememberSubjects(remembered[id], schedule.days, schedule);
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
  var present = schedule.days || [];
  if (present.length < 2) return present;
  var cov = schedule.cov || [];
  if (cov.length !== 2 || !isDate(cov[0]) || !isDate(cov[1])) return present;
  var known = present.map(function (d) { return d.d; }).filter(isDate).sort();
  if (!known.length) return present;
  // Ответ ограничен двумя неделями. При ошибке в годе не создаём сотни карточек.
  if (known[known.length - 1] >= addDays(known[0], DAYS)) return present;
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
  var day = (schedule.days || []).find(function (d) { return d.d === now.date; });
  if (!day) {
    var cov = schedule.cov || [];
    return cov.length === 2 && cov[0] <= now.date && now.date <= cov[1] ? 'Сегодня пар нет' : null;
  }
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

  var next = null, previous = null;
  for (var i = 0; i < lessons.length; i++) {
    var times = bells[String(lessons[i].n)] || [];
    var start = parseTime(times[0]), end = parseTime(times[1]);
    if (start == null || end == null || end <= start) return null;
    if (start > now.sec && (!next || start < next.start)) next = { start: start, from: times[0] };
    if (end <= now.sec && (!previous || end > previous.end)) previous = { end: end, to: times[1] };
  }
  if (!next) return 'На сегодня пар больше нет';
  return previous ? 'Свободен с ' + previous.to + ' до ' + next.from : 'Свободен до ' + next.from;
}

/** Место пары: «онлайн», «каб. 214»; у блока в двух кабинетах — через запятую. */
function placeOf(lessons) {
  var rooms = [];
  lessons.forEach(function (l) {
    var room = isOnline(l) ? onlineLabel(l) : roomLabel(l.r);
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

// Кабинеты 55 и 55/… относятся ко второму входу.
export function possibleAnthem(lesson, bells) {
  return lesson.n === 1 && (bells[1] || [])[0] === '08:20' && !isOnline(lesson) && !isCancelled(lesson) &&
    /^(\d{3}|(?!55)\d{2})(\/\d)?[А-Яа-яA-Za-z]?$/.test((lesson.r || '').trim());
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

// Службе нужно время прочитать лист. Разносим запросы клиентов за общим Wi-Fi.
export function refreshDue(schedule, ms, last, offset) {
  var now = collegeNow(ms);
  var minute = Math.floor((now.sec - offset) / 60);
  if (minute < 6 * 60) return false;
  var slot = minute - minute % 20;
  var bells = bellsOn(schedule, now.date);
  Object.keys(bells).forEach(function (key) {
    var start = parseTime((bells[key] || [])[0]);
    if (start == null) return;
    [-20, -10, -5, 0, 5, 10].forEach(function (delta) {
      var at = Math.floor(start / 60) + delta;
      if (at <= minute && at > slot) slot = at;
    });
  });
  var planned = ms - ms % 1000 - (now.sec - slot * 60) * 1000;
  // checked меняется в начале разбора. Через две минуты проверяем результат и возможный повтор.
  var due = planned + offset * 1000;
  return last > ms || last < due || (last < due + 120000 && ms >= due + 120000) ||
    ms - last >= 5 * 60000;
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

function copyNames(source, target, key) {
  if (!Array.isArray(source[key])) return;
  var names = source[key].filter(function (name) { return typeof name === 'string'; });
  if (names.length) target[key] = names;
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
      if (!Array.isArray(range) || typeof range[0] !== 'string') return;
      out[n] = typeof range[1] === 'string' ? [range[0], range[1]] : [range[0]];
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
    if (!day || !isDate(day.d)) return;
    var clean = { d: day.d, l: [] };
    if (typeof day.col === 'string') clean.col = day.col;
    if (typeof day.row === 'number') clean.row = day.row;
    var own = cleanBells(day.bl);
    if (Object.keys(own).length) clean.bl = own;
    // Календарный график: только известные состояния, прочее — обычный день.
    if (day.st === 'session' || day.st === 'holidays' || day.st === 'practice') clean.st = day.st;
    if (day.un === 'kept' || day.un === 'missing') {
      clean.un = day.un;
      copyNames(day, clean, 'ug');
      copyNames(day, clean, 'uk');
    }
    if (day.l !== undefined && !Array.isArray(day.l)) throw new Error('Вместо списка занятий пришло другое значение');
    (day.l || []).forEach(function (l) {
      if (!l || typeof l.n !== 'number') return;
      var lesson = { n: l.n, s: text(l.s) || 'Занятие' };
      ['k', 'r', 'u', 'c', 'gr', 'col', 'sn'].forEach(function (key) {
        var value = text(l[key]);
        if (value) lesson[key] = value;
      });
      copyNames(l, lesson, 't');
      if (l.o) lesson.o = 1;
      if (l.x) lesson.x = 1;
      clean.l.push(lesson);
    });
    out.days.push(clean);
  });
  if (body.days.length && !out.days.length) throw new Error('В расписании нет корректных дат');
  return out;
}
