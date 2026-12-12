// Выбор и обновление расписания (как ScheduleRepository.kt, ScheduleStore.kt):
// сначала /v1/meta, расписание — если сервер разобрал таблицу заново, началась
// новая неделя или сегодняшнего дня в сохранённом нет.

import * as api from './api.js';
import * as store from './store.js';
import { collegeNow, weekStart } from './time.js';
import { STATUS_UNREACHABLE, expectGone as recordGoneHint, gone, health, isNotFound, noteExtraNotFound, noteNotFound, noteUnreachable, online, putServerState, serverState } from './server.js';
import { DAYS, MAX_GROUPS, bellsOn, cleanSchedule, combineGroups, coversDay, openingDay, ownOnly,
  rememberSubjectSources, subjectCatalogRows, subjectSourceId, windowMark } from './schedule.js';

// Списки и закреплённые — в catalog.js, состояние сервера и пропажи — в
// server.js; наружу всё отсюда.
export { STATUS_EDITING, STATUS_UNREACHABLE, gone, goneSuspected, health, serverBroken, serverState } from './server.js';
export { cachedGroups, cachedTeachers, freshGroups, freshTeachers, followRenamedPins, pinned, togglePin } from './catalog.js';

/** Сколько сервер может молчать при живой сети, прежде чем это сбой. */
var UNREACHABLE_BROKEN_AFTER_MS = 30 * 60 * 1000;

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
  var schedules = store.get('extraSchedules');
  if (!schedules) return;
  var left = {};
  kept.forEach(function (g) { if (schedules[g.id]) left[g.id] = schedules[g.id]; });
  var removed = Object.keys(schedules).filter(function (id) { return !Object.prototype.hasOwnProperty.call(left, id); });
  if (removed.length) {
    var previous = extraSchedules();
    saveSubjectCatalog(removed.map(function (id) { return previous[id]; }));
  }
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

function dropSchedule() {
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
  dropSchedule();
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
  dropSchedule();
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
    list = list.concat([{ id: g.id, name: g.name }]);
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
      dropSchedule();
    }
  }
  store.remove('second');
  store.remove('secondGone');
  store.remove('partial');
}

// ——— состояние ———

/** Забыть сохранённое расписание — после того как на нём упала отрисовка. */
export function forgetSchedule() {
  dropSchedule();
}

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
  if (raw === savedMemo.raw) return savedMemo.value;
  var body = store.get('schedule');
  var value = null;
  if (body) {
    try {
      value = cleanSchedule(body);
    } catch (e) {
      dropSchedule();
      savedMemo = { raw: store.raw('schedule'), value: null };
      return null;
    }
  }
  savedMemo = { raw: raw, value: value };
  return value;
}

export function fetchedAt() {
  return store.get('fetchedAt') || 0;
}

/** Снимки остальных групп, приведённые к форме: {id: расписание}. Испорченный — без него. */
function extraSchedules() {
  var body = store.get('extraSchedules') || {};
  var out = {};
  Object.keys(body).forEach(function (id) {
    try {
      out[id] = cleanSchedule(body[id]);
    } catch (e) { /* испорченный — как не пришедший */ }
  });
  return out;
}

export function extraSchedule(id) {
  var snapshot = (store.get('extraSchedules') || {})[id];
  if (!snapshot) return null;
  try { return cleanSchedule(snapshot); } catch (e) { return null; }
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
  var key = [savedMemo.raw, store.raw('extras'), store.raw('extraSchedules'), isTeacher()];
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

/**
 * Ответы остальных групп — запросы уже идут, рядом со своим. Не ответившая —
 * с прежним снимком: своё от неё не зависит.
 */
function collectExtras(requests, serverOk) {
  return Promise.all(requests.map(function (r) {
    return r.request.then(function (schedule) {
      return { group: r.group, schedule: schedule };
    }, function (error) {
      // 404 при здоровом сервере, повторённое через час, — группы нет в
      // таблице. Выбор не стираем: вернётся она — вернутся и её пары. Первое
      // 404, как и у своей группы, — только подозрение, а не «не обновилась».
      var notFound = isNotFound(error) && serverOk;
      var gone = notFound && noteExtraNotFound(r.group.id, Date.now());
      var saved = store.get('extraSchedules') || {};
      return { group: r.group, gone: gone, missed: !gone && !r.group.gone && !notFound, fresh: !saved[r.group.id] };
    });
  }));
}

/** Записать ответы остальных: переименования, пропажи, снимки. */
function writeExtras(answers) {
  var schedules = store.get('extraSchedules') || {};
  var previous = extraSchedules();
  saveSubjectCatalog(Object.keys(previous).map(function (id) { return previous[id]; })
    .concat(answers.map(function (answer) { return answer.schedule; })));
  var list = extras().map(function (g) {
    var answer = answers.filter(function (a) { return a.group.id === g.id; })[0];
    if (!answer) return g;
    if (answer.schedule) {
      var id = answer.schedule.g || g.id;
      delete schedules[g.id];
      schedules[id] = answer.schedule;
      return { id: id, name: answer.schedule.gn || g.name };
    }
    return answer.gone ? Object.assign({}, g, { gone: true }) : g;
  });
  store.set('extraSchedules', schedules);
  setExtras(list);
}

/**
 * Снимок какой-то из остальных групп не с того же разбора таблицы (gen), что
 * своё, — её пора принести. Проверки «есть ли сегодняшний день» мало: группа,
 * не пришедшая в заходе с новым gen, держала бы прежние пары до следующей
 * правки таблицы.
 */
function extrasMissing(from) {
  var schedules = store.get('extraSchedules') || {};
  var gen = store.get('gen');
  // Gen тот же, а снимок — прошлой недели: в понедельник своё окно пришло, а
  // запрос другой группы сорвался — без этой сверки её неделя ждала бы правки.
  return extras().some(function (g) {
    var one = schedules[g.id];
    if (g.gone) return false;
    if (!one || one.gen !== gen) return true;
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

function refreshOnce(force, showOwn) {
  migrateGroups();
  migrateFormat();
  var asked = subject();
  var teacherMode = isTeacher();
  var own = chosen();
  var others = extras();
  if (!own) return Promise.resolve({ kind: 'nogroup' });
  var today = collegeNow().date;
  // Неделя — одна на весь заход: запрос через полночь воскресенья не должен
  // записать окно прошлой недели с меткой новой.
  var from = weekStart(today);
  var previous = saved();
  var outdated = !coversDay(previous, today) ||
    store.get('window') !== windowMark(from) ||
    // Группу только что добавили или её снимок не дошёл: gen тот же.
    extrasMissing(from);
  var meta = null;

  var busy = null;
  var silent = null;
  var metaRequest = api.meta();
  function fetchOwn() {
    return (teacherMode ? api.teacher(own.id, from, DAYS) : api.schedule(own.id, from, DAYS))
      .then(cleanSchedule);
  }
  // При холодном открытии расписание понадобится при любом gen.
  // Ручное обновление и тёплый старт сначала проверяют состояние сервера.
  var early = !force && !previous ? fetchOwn() : null;
  if (early) early.catch(function () { /* ошибка будет обработана после meta */ });
  return metaRequest.then(function (m) { meta = m; }, function (error) {
    meta = null;
    // 429 — сервер ответил, он занят (лимит nginx на адрес оператора): это не
    // «не отвечает», и плашки сбоя из-за него не будет.
    busy = error instanceof api.HttpError && error.status === 429 ? error : null;
    // Принял соединение и молчит до тайм-аута: расписание упрётся в тот же
    // тайм-аут — ещё полминуты крутилки ради той же неудачи. Обрыв без ожидания
    // не повод: расписание после него приходит.
    silent = error instanceof api.NetError && error.timeout ? error : null;
  })
    .then(function () {
      var now = Date.now();
      if (meta) {
        store.remove('unreachable');
        store.set('lastOk', now);
        var state = health(meta);
        putServerState(state, meta.src_url, state === 'ok' ? null : meta.since, meta.checked);
      } else if (online() && !busy) {
        // Мерило — последний ответ сервера, а не цепочка неудач: сайт
        // открывают редко, и цепочки при редких заходах не видно. Молчит
        // дольше получаса — не отвечает (ответа не было никогда — считать от
        // начала цепочки). Но нужны две неудачи подряд (страница повторяет
        // неудачное через минуту): одна бывает от своей сети человека, а
        // Wi-Fi без интернета navigator.onLine не видит.
        var lastOk = store.get('lastOk');
        var chain = noteUnreachable(now);
        var since = lastOk || chain.since;
        if (chain.count >= 2 && now - since >= UNREACHABLE_BROKEN_AFTER_MS) {
          putServerState(STATUS_UNREACHABLE, null, new Date(since).toISOString());
        }
      }
      // При перегрузке или тайм-ауте больше запросов не запускаем.
      if (busy || silent) return { kind: 'failed', error: busy || silent };
      if (!force && !outdated && meta && meta.gen === store.get('gen') &&
          (meta.calendar || null) === store.get('scheduleCalendar')) {
        // Данные те же, но проверку показать надо: иначе кнопка выглядит нерабочей.
        store.set('fetchedAt', now);
        return { kind: 'fresh' };
      }
      // Своё и остальные — разом. На экран своё попадает вместе с ними: их
      // молчание ограничено тайм-аутом запроса, 15 секунд (api.js).
      var request = early || fetchOwn();
      var extraRequests = others.map(function (g) {
        var r = api.schedule(g.id, from, DAYS).then(cleanSchedule);
        r.then(null, function () { /* разберёт collectExtras */ });
        return { group: g, request: r };
      });
      return request.then(null, function (error) {
        // Пока шёл запрос, выбрали другую: 404 прежней — не про новую.
        if (subject() !== asked) return 'stale';
        if (isNotFound(error) && meta && health(meta) === 'ok' && noteNotFound('gone', Date.now())) {
          return 'gone';
        }
        throw error;
      }).then(function (fresh) {
        if (fresh === 'gone') return { kind: 'gone' };
        if (fresh === 'stale') return { kind: 'fresh' };
        if (subject() !== asked) return { kind: 'fresh' };
        clearGone();
        store.remove('unreachable');
        store.set('lastOk', Date.now());
        // Расписание пришло — сервер отвечает, даже если meta сорвался.
        if (serverState().status === STATUS_UNREACHABLE) putServerState('ok', null, null);
        // Ответ под другим id — группу или преподавателя переименовали.
        if (fresh.g !== own.id) {
          store.set(teacherMode ? 'teacher' : 'group', { id: fresh.g, name: fresh.gn });
        }
        var accepted = subject();
        saveSubjectCatalog([saved(), fresh]);
        store.set('schedule', fresh);
        store.set('gen', fresh.gen);
        store.set('fetchedAt', Date.now());
        if (extraRequests.length) {
          // Если уйдут сейчас, следующая загрузка всё ещё запросит остальные группы.
          store.remove('window');
          if (showOwn) showOwn();
        }
        return collectExtras(extraRequests, !!meta && health(meta) === 'ok').then(function (answers) {
          // Пока шли ответы, человек мог сменить свой выбор.
          if (subject() !== accepted) return { kind: 'fresh' };
          if (answers.length) writeExtras(answers);
          if (!answers.some(function (a) { return a.missed; })) {
            store.set('scheduleCalendar', meta && meta.calendar);
          }
          store.set('window', windowMark(from));
          // Своё пришло, другие — не все: без галочки и с их именами.
          // Уже убранные пока шёл запрос — не в счёт.
          var chosenIds = extras().map(function (g) { return g.id; });
          var missedAnswers = answers.filter(function (a) {
            return a.missed && chosenIds.indexOf(a.group.id) >= 0;
          });
          var missed = missedAnswers.map(function (a) { return a.group.name; });
          var loadedNone = missedAnswers.filter(function (a) { return a.fresh; }).map(function (a) { return a.group.name; });
          return missed.length ? { kind: 'partial', missed: missed, fresh: loadedNone } : { kind: 'updated' };
        });
      });
    })
    .then(null, function (error) {
      return { kind: 'failed', error: error };
    });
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
    var p = refreshOnce(!!force, showOwn);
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
