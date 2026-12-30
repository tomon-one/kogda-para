// Выбор и обновление расписания (как ScheduleRepository.kt, ScheduleStore.kt):
// сначала /v2/meta, расписание — если сервер разобрал таблицу заново, началась
// новая неделя или сегодняшнего дня в сохранённом нет.

import * as api from './api.js';
import * as store from './store.js';
import { collegeNow, weekStart } from './time.js';
import { expectGone as recordGoneHint, extraNotFound, goneSuspected, health, isNotFound, noteAnswer, noteNotFound, noteUnreachable } from './server.js';
import { DAYS, MAX_GROUPS, bellsOn, cleanSchedule, combineGroups, coversDay, openingDay, ownOnly,
  rememberSubjectSources, subjectCatalogRows, subjectSourceId, windowMark } from './schedule.js';

// Списки и закреплённые — в catalog.js, состояние сервера и пропажи — в
// server.js; наружу всё отсюда.
export { STATUS_EDITING, STATUS_UNREACHABLE, gone, goneSuspected, health, serverBroken, serverState } from './server.js';
export { cachedGroups, cachedTeachers, freshGroups, freshTeachers, followRenamedPins, pinned, togglePin } from './catalog.js';

// ——— выбор ———

export function isTeacher() {
  return store.get('role') === 'teacher';
}

/** Выбранная группа или сам преподаватель: {id, name} или null. */
export function chosen() {
  return isTeacher() ? store.get('teacher') : store.get('group');
}

export function expectGone(who) {
  var own = chosen();
  if (own && who === (isTeacher() ? 'teacher:' : 'group:') + own.id) recordGoneHint();
}

/**
 * Остальные выбранные группы по порядку: [{id, name, gone, goneSince}]. Их
 * пары на экране рядом со своими; своя сюда не входит (ExtraGroup в
 * ScheduleMerge.kt).
 */
export function extras() {
  if (isTeacher()) return [];
  var list = store.get('extras');
  return Array.isArray(list) ? list : [];
}

function setExtras(list) {
  var kept = list.slice(0, MAX_GROUPS - 1);
  if (kept.length) store.set('extras', kept);
  else store.remove('extras');
  // Снимки убранных — прочь: иначе при новом выборе той же группы её
  // прежние пары вернулись бы на экран.
  var schedules = extraSchedules();
  var removed = Object.keys(schedules).filter(function (id) {
    return !kept.some(function (group) { return group.id === id; });
  });
  if (!removed.length) return;
  saveSubjectCatalog(removed.map(function (id) { return schedules[id]; }));
  var left = Object.create(null);
  kept.forEach(function (g) { if (schedules[g.id]) left[g.id] = schedules[g.id]; });
  if (Object.keys(left).length) store.set('extraSchedules', left);
  else store.remove('extraSchedules');
}

/**
 * Чьё своё расписание — роль и выбранный. Другие группы в сверку не входят,
 * иначе «Убрать» посреди обновления выбросило бы и своё свежее; их пишет
 * writeExtras по нынешнему выбору.
 */
function subject() {
  var own = chosen();
  return (isTeacher() ? 't:' : 's:') + (own ? own.id : '');
}

export function forgetSchedule() {
  var previous = store.get('schedule');
  if (previous) {
    try { saveSubjectCatalog([cleanSchedule(previous)]); } catch (e) { /* испорченный снимок */ }
  }
  store.remove('schedule');
  store.remove('gen');
  store.remove('fetchedAt');
}

// Ответ своего или новый выбор: и пропажи нет, и подсказки уведомления о ней.
function clearGone() {
  store.remove('gone');
  store.remove('goneHint');
}

/** Студент выбрал группу — это и значит, что он студент. */
export function selectGroup(group) {
  var current = store.get('group');
  var unchanged = !isTeacher() && current && current.id === group.id;
  store.set('role', 'student');
  store.set('group', { id: group.id, name: group.name });
  clearGone();
  if (unchanged) return;
  // Расписание прежней группы показывать нельзя.
  forgetSchedule();
  // Остальные группы остаются: выбрать можно любые, к своей они не
  // привязаны. Кроме новой своей — дважды одну не показываем.
  var list = store.get('extras') || [];
  if (list.some(function (g) { return g.id === group.id; })) {
    setExtras(list.filter(function (g) { return g.id !== group.id; }));
  }
}

export function selectSelf(teacher) {
  var current = store.get('teacher');
  var unchanged = isTeacher() && current && current.id === teacher.id;
  store.set('role', 'teacher');
  store.set('teacher', { id: teacher.id, name: teacher.name });
  clearGone();
  if (unchanged) return;
  forgetSchedule();
}

/**
 * Добавить группы к остальным — в конец, без своей и без повторов, пока
 * влезает MAX_GROUPS. Их пары придут с обновлением.
 */
export function addExtras(groups) {
  // Роль сменили в другой вкладке: у преподавателя других групп нет, и список
  // от пустого extras() стёр бы сохранённые группы студента.
  if (isTeacher()) return;
  var list = extras();
  var own = chosen();
  (groups || []).forEach(function (g) {
    if (own && g.id === own.id) return;
    if (list.some(function (x) { return x.id === g.id; })) return;
    list.push({ id: g.id, name: g.name });
  });
  setExtras(list);
}

/** Убрать группу из остальных — вместе с её парами, сразу и без сети. */
export function removeExtra(id) {
  if (isTeacher()) return;
  setExtras(extras().filter(function (g) { return g.id !== id; }));
}

/**
 * Перевод со «соседней подгруппы» (до веб-0.2.0) на список групп: прежний
 * снимок склеен с парами соседки, оставляем свои. Повторный вызов ничего не делает.
 */
export function migrateGroups() {
  var sub = store.get('second');
  if (!sub && store.get('partial') == null) return;
  // Соседкой могла быть своя же группа — её не переносим.
  var group = store.get('group');
  if (sub && !store.get('extras') && !(group && group.id === sub.id)) {
    var g = store.get('secondGone');
    store.set('extras', [{ id: sub.id, name: sub.name, gone: !!(g && g.confirmed), goneSince: g ? g.since : null }]);
  }
  var saved = store.get('schedule');
  if (saved) {
    try {
      store.set('schedule', ownOnly(cleanSchedule(saved)));
    } catch (e) {
      forgetSchedule();
    }
  }
  store.remove('second');
  store.remove('secondGone');
  store.remove('partial');
}

// ——— состояние ———

/**
 * День, с которого открыть список: сегодня, а после последнего звонка — завтра.
 * Звонки — того расписания, что открывается (`schedule`), иначе своего.
 */
export function openingDate(schedule) {
  var now = collegeNow();
  return openingDay(bellsOn(schedule || saved(), now.date), now);
}

// Разобранное запоминается по строке в хранилище: экран спрашивает его по
// нескольку раз за отрисовку и каждые 10 с, а разбор недели — заметная работа.
// Возвращённое не меняют: cleanSchedule и combineGroups дают новые объекты.
var savedMemo = { raw: undefined, value: null };
var shownMemo = { key: undefined, value: null };

/** Сохранённое расписание, приведённое к форме; испорченное — забыть. */
export function saved() {
  var raw = store.raw('schedule');
  if (raw !== savedMemo.raw) {
    var value = null;
    try {
      if (raw) value = cleanSchedule(JSON.parse(raw));
    } catch (e) {
      forgetSchedule();
      raw = store.raw('schedule');
    }
    savedMemo = { raw: raw, value: value };
  }
  // Выбор и снимок — разные записи. Между ними вкладку могли закрыть.
  var snapshot = savedMemo.value;
  var own = chosen();
  return snapshot && own && snapshot.g === own.id && (snapshot.kind === 'teacher') === isTeacher() ? snapshot : null;
}

export function fetchedAt() {
  return store.get('fetchedAt') || 0;
}

/** Снимки остальных групп, приведённые к форме: {id: расписание}. Испорченный — без него. */
var extraMemo = { raw: undefined, value: null };

function extraSchedules() {
  var raw = store.raw('extraSchedules');
  if (raw === extraMemo.raw) return extraMemo.value;
  var body = store.get('extraSchedules') || {};
  var out = Object.create(null);
  Object.keys(body).forEach(function (id) {
    try {
      var schedule = cleanSchedule(body[id]);
      if (schedule.g === id && schedule.kind !== 'teacher') out[id] = schedule;
    } catch (e) { /* испорченный — как не пришедший */ }
  });
  extraMemo = { raw: raw, value: out };
  return out;
}

export function extraSchedule(id) {
  return extraSchedules()[id] || null;
}

function saveSubjectCatalog(schedules) {
  var catalog = rememberSubjectSources(store.get('subjectCatalogBySource'), schedules);
  if (JSON.stringify(catalog) !== store.raw('subjectCatalogBySource')) store.set('subjectCatalogBySource', catalog);
}

export function subjectCatalog(custom) {
  var teacher = isTeacher();
  var own = chosen();
  var others = extras().filter(function (group) { return !own || group.id !== own.id; });
  var snapshots = extraSchedules();
  var sources = own ? [{ id: subjectSourceId(own.id, teacher), name: own.name }] : [];
  others.forEach(function (group) {
    sources.push({ id: subjectSourceId(group.id, false), name: group.name });
  });
  var history = rememberSubjectSources(store.get('subjectCatalogBySource'),
    [saved()].concat(Object.keys(snapshots).map(function (id) { return snapshots[id]; })));
  return { sources: sources, rows: subjectCatalogRows(sources, history, store.get('subjectCatalog'), custom) };
}

/**
 * Для экрана: своё расписание вместе с парами остальных групп. Пропавшая из
 * таблицы держит место в значках, но её прежних пар не показываем: они могли
 * уже поменяться.
 */
export function shown() {
  var main = saved();
  var key = [main, store.raw('extras'), store.raw('extraSchedules'), isTeacher()];
  var same = shownMemo.key && key.every(function (part, i) { return part === shownMemo.key[i]; });
  if (same) return shownMemo.value;
  shownMemo = { key: key, value: shownOf(main) };
  return shownMemo.value;
}

function shownOf(main) {
  // Своя среди остальных бывает только из старого выбора — дважды не показываем.
  var list = extras().filter(function (g) { return !main || g.id !== main.g; });
  if (!main || !list.length) return main;
  var schedules = extraSchedules();
  return combineGroups(main, list.map(function (g) { return [g.name, g.gone ? null : schedules[g.id] || null]; }));
}

// ——— обновление ———

/** Ответы добавленных групп ждём параллельно со своим, без записи до сверки выбора. */
function fetchExtra(group, from) {
  return api.schedule(group.id, from, DAYS).then(cleanSchedule).then(function (schedule) {
    return { id: group.id, schedule: schedule };
  }, function (error) {
    return { id: group.id, error: error };
  });
}

/** Убранные во время запроса группы пропускаем. У не ответивших остаются прежние пары. */
function writeExtras(answers, serverOk) {
  var previous = extraSchedules();
  var schedules = Object.assign(Object.create(null), previous);
  var missed = [], fresh = [];
  var changed = [];
  var list = extras().map(function (g) {
    var answer = answers.find(function (a) { return a.id === g.id; });
    if (!answer) return g;
    var schedule = answer.schedule;
    if (schedule) {
      changed.push(previous[g.id], schedule);
      var id = schedule.g || g.id;
      delete schedules[g.id];
      schedules[id] = schedule;
      return { id: id, name: schedule.gn || g.name };
    }
    if (serverOk && isNotFound(answer.error)) return extraNotFound(g, Date.now());
    if (!g.gone) {
      missed.push(g.name);
      if (!previous[g.id]) fresh.push(g.name);
    }
    return g;
  });
  if (changed.length) {
    saveSubjectCatalog(changed);
    store.set('extraSchedules', schedules);
  }
  if (list.length) store.set('extras', list);
  return missed.length ? { kind: 'partial', missed: missed, fresh: fresh } : { kind: 'updated' };
}

/**
 * Снимок какой-то из остальных групп не с того же разбора таблицы (gen), что
 * своё, — её пора принести. Проверки «есть ли сегодняшний день» мало: группа,
 * не пришедшая в заходе с новым gen, держала бы прежние пары до следующей
 * правки таблицы.
 */
function extrasMissing(others, from) {
  if (!others.length) return false;
  var schedules = extraSchedules();
  var gen = store.get('gen');
  // Gen тот же, а снимок — прошлой недели: в понедельник своё окно пришло, а
  // запрос другой группы сорвался — без этой сверки её неделя ждала бы правки.
  return others.some(function (g) {
    var one = schedules[g.id];
    if (g.gone) return false;
    if (g.goneSince != null || !one || one.gen !== gen) return true;
    var first = one.days && one.days[0];
    return !!(first && from && first.d < from);
  });
}

// Сохранённое прежней версией расписание без нынешних полей (пометки
// непрочитанного дня) перезапрашивается один раз, а не ждёт правки таблицы.
var FORMAT = 2;

function migrateFormat() {
  if (store.get('format') === FORMAT) return;
  store.remove('gen');
  // Снимки остальных групп — того же прежнего формата. Без gen их приносят
  // заново, пока не дойдут (extrasMissing), а до тех пор они на экране как были.
  var schedules = store.get('extraSchedules') || {};
  Object.keys(schedules).forEach(function (id) { delete schedules[id].gen; });
  store.set('extraSchedules', schedules);
  store.set('format', FORMAT);
}

async function refreshOnce(force, showOwn) {
  migrateGroups();
  migrateFormat();
  var own = chosen();
  if (!own) return { kind: 'nogroup' };
  var asked = subject();
  var teacherMode = isTeacher();
  // Запрос через полночь воскресенья не должен записать старое окно с меткой новой недели.
  var today = collegeNow().date;
  var from = weekStart(today);
  var previous = saved();
  var meta = null;
  var blocked = null;
  var waitingForMeta = true;
  var accepted = null;

  // При холодном открытии показываем своё сразу, даже если meta ещё не пришёл.
  async function fetchOwn() {
    var body = await (teacherMode ? api.teacher : api.schedule)(own.id, from, DAYS);
    var fresh = cleanSchedule(body);
    if (subject() !== asked) return;
    clearGone();
    if (!meta) noteAnswer();
    if (fresh.g !== own.id) {
      store.set(teacherMode ? 'teacher' : 'group', { id: fresh.g, name: fresh.gn });
    }
    accepted = subject();
    saveSubjectCatalog([previous, fresh]);
    // Пока не пришли остальные группы, при следующем открытии нужно проверить их заново.
    store.remove('window');
    store.set('schedule', fresh);
    store.set('gen', fresh.gen);
    store.set('fetchedAt', Date.now());
    if (showOwn && (waitingForMeta || extras().length)) showOwn();
  }

  var checking = api.meta();
  var early = !force && !previous ? fetchOwn() : null;
  if (early) early.catch(function () { /* для разбора 404 нужно состояние сервера */ });
  try {
    meta = await checking;
  } catch (error) {
    // Не добавляем запросов при перегрузке или после 15 секунд молчания.
    var busy = error instanceof api.HttpError && error.status === 429;
    if (busy || (error instanceof api.NetError && error.timeout)) blocked = error;
    if (!busy && !accepted) noteUnreachable();
  }
  waitingForMeta = false;
  if (meta) noteAnswer(meta);
  if (subject() !== (accepted || asked)) return { kind: 'fresh' };
  if (blocked && !early) return { kind: 'failed', error: blocked };

  var others = extras();
  if (!force && previous && meta && previous.gen && previous.gen === meta.gen && meta.gen === store.get('gen') &&
      (meta.calendar || null) === store.get('scheduleCalendar') &&
      store.get('window') === windowMark(from) && coversDay(previous, today) &&
      !goneSuspected() && !extrasMissing(others, from)) {
    store.set('fetchedAt', Date.now());
    return { kind: 'fresh' };
  }

  var request = early || fetchOwn();
  var pending = blocked ? [] : others.map(function (group) { return fetchExtra(group, from); });
  var serverOk = !!meta && health(meta) === 'ok';
  try {
    await request;
  } catch (error) {
    if (subject() !== asked) return { kind: 'fresh' };
    if (serverOk && isNotFound(error) && noteNotFound(Date.now())) return { kind: 'gone' };
    return { kind: 'failed', error: blocked || error };
  }
  if (!accepted) return { kind: 'fresh' };
  if (blocked && others.length) return { kind: 'failed', error: blocked };
  var answers = await Promise.all(pending);
  if (subject() !== accepted) return { kind: 'fresh' };
  var result = answers.length ? writeExtras(answers, serverOk) : { kind: 'updated' };
  if (result.kind === 'updated') store.set('scheduleCalendar', meta && meta.calendar);
  store.set('window', windowMark(from));
  return result;
}

var running = null;
var queued = null;

/**
 * Обновления — по одному: параллельные затирали бы друг друга. Обычное при
 * идущем — ждёт его; принудительное — встаёт следом, и одно на всех, кто
 * пришёл, пока идёт текущее. Отбросить его нельзя: второе «Добавить» или
 * «Добавить» сразу после смены своей группы остались бы без пар.
 */
export function refresh(force, showOwn) {
  if (running && !force) return running;
  var start = function () {
    queued = null;
    var p = refreshOnce(!!force, showOwn).catch(function (error) {
      return { kind: 'failed', error: error };
    });
    running = p;
    return p.then(function (result) {
      if (running === p) running = null;
      return result;
    });
  };
  if (!running) return start();
  if (!queued) queued = running.then(start, start);
  return queued;
}

export function isRefreshing() {
  return running !== null;
}

// ——— чужое расписание ———

/**
 * Чужое расписание — по запросу, не хранится: {schedule} или {notFound} —
 * сервер такого не знает (ссылка устарела, опечатка), или {} — не загрузилось
 * ({answered} — сервер ответил ошибкой, дело не в интернете).
 */
export function otherSchedule(kind, id) {
  var from = weekStart(collegeNow().date);
  var request = kind === 'teachers' ? api.teacher(id, from, DAYS) : api.schedule(id, from, DAYS);
  return request.then(function (body) {
    // Ответ не того вида (прокси, портал Wi-Fi) — «не загрузилось», как у
    // своего, а не вечная крутилка.
    try {
      return { schedule: cleanSchedule(body) };
    } catch (e) {
      return {};
    }
  }, function (error) {
    if (isNotFound(error)) return { notFound: true };
    return error instanceof api.HttpError ? { answered: true } : {};
  });
}
