// Данные: списки групп и преподавателей, чужое расписание и обновление
// своего — с крутилкой ⟳, галочкой и строкой о неудаче.

import * as repo from './repo.js';
import * as store from './store.js';
import { snackbar } from './ui/dom.js';
import * as api from './api.js';
import { refreshLabel } from './ui/today.js';
import { assessment, isDate } from './time.js';
import { state, app, routeNeedsLists } from './state.js';
import { renderSoon, redrawChecked, redrawRefresh } from './render.js';

/**
 * Свежие списки — не при каждом заходе: группа, открывшая ссылку разом с
 * общего адреса, упрётся в 429 на экране выбора.
 */
var LISTS_FRESH_MS = 12 * 3600 * 1000;
var listsLoading = false;

// Сеть может вернуться раньше, чем оборвётся прежний запрос. Несколько
// обновлений за это время дают один повтор, только если раздел ещё открыт.
var sectionRefresh = 0;

/**
 * Списки групп и преподавателей: сохранённые — сразу; за свежими — если
 * сохранённых нет, им больше полусуток или просят явно. null — крутилка,
 * [] — не загрузился.
 */
export function loadLists(force) {
  var cachedGroups = repo.cachedGroups();
  var cachedTeachers = repo.cachedTeachers();
  if (cachedGroups.length) state.groups = cachedGroups;
  if (cachedTeachers.length) state.teachers = cachedTeachers;
  var old = Date.now() - (store.get('listsAt') || 0) > LISTS_FRESH_MS;
  if (listsLoading || (!force && !old && cachedGroups.length && cachedTeachers.length)) return;
  listsLoading = true;
  var refreshAtStart = sectionRefresh;
  if (!cachedGroups.length || !cachedTeachers.length) {
    if (!cachedGroups.length) state.groups = null;
    if (!cachedTeachers.length) state.teachers = null;
    renderSoon();
  }
  Promise.all([repo.freshGroups(), repo.freshTeachers()]).then(function (fresh) {
    listsLoading = false;
    state.groups = fresh[0].list || cachedGroups;
    state.teachers = fresh[1].list || cachedTeachers;
    state.listsBusy = !!(fresh[0].busy || fresh[1].busy);
    if (fresh[0].list && fresh[1].list) {
      store.set('listsAt', Date.now());
      repo.followRenamedPins(fresh[1].list);
    } else if (refreshAtStart !== sectionRefresh && !state.listsBusy && routeNeedsLists(app.route)) {
      loadLists(true);
    }
    if (routeNeedsLists(app.route)) renderSoon();
  });
}

/** Лист пересдач меняется редко, служба смотрит его раз в час. */
var RETAKES_FRESH_MS = 30 * 60 * 1000;
/** Занятость кабинетов меняется вместе с расписанием: не старше пяти минут. */
var ROOMS_FRESH_MS = 5 * 60 * 1000;
/** Не загрузилось — сама пробует снова не чаще этого: связь могла вернуться. */
var RETRY_MS = 2 * 60 * 1000;

/** «Повторить» отказывает не мгновенно: без крутилки кажется, что нажатие не дошло. */
var RETRY_SHOWN_MS = 600;

/** Почему раздел не загрузился — для текста: сервер ответил ошибкой — дело не в интернете. */
function failedBy(error) { return error instanceof api.NetError ? 'net' : 'server'; }

var sections = {};

/** Оба графика нужны даже на главной для названия вкладки. */
function validSection(body, name, date) {
  if (!body) return false;
  if (date) return body.date === date && Array.isArray(body.buildings);
  return Array.isArray(body.rows) && body.rows.every(function (row) {
    if (!row) return false;
    if (name === 'retakes') return typeof row.teacher === 'string' && (!row.slots ||
      (Array.isArray(row.slots) && row.slots.every(function (s) { return s && isDate(s.from) && isDate(s.to); })));
    return isDate(row.date) && typeof row.group === 'string' && Array.isArray(row.events) &&
      row.events.every(function (e) { return e && typeof e.title === 'string' && Array.isArray(e.details); });
  });
}

/** У каждого графика и дня аудиторий свой срок свежести и причина сбоя. */
function loadSection(name, force, date) {
  var key = date ? 'rooms:' + date : name;
  var target = date ? state.rooms : state;
  var field = date || name;
  var mark = sections[key] || (sections[key] = { loading: false, at: 0 });
  if (mark.loading) return;
  var have = target[field];
  var lifetime = state.failedBy[key] ? RETRY_MS : date ? ROOMS_FRESH_MS : RETAKES_FRESH_MS;
  var started = Date.now();
  if (!force && have && started - mark.at < lifetime) return;
  mark.loading = true;
  var refreshAtStart = sectionRefresh;
  if (force && have === 'failed') {
    target[field] = null;
    renderSoon();
  }
  function finish(value) {
    mark.loading = false;
    mark.at = Date.now();
    target[field] = value;
    if (app.route.screen !== 'main') return;
    if (date) {
      if (app.route.kind === 'rooms') renderSoon();
      return;
    }
    // Вне аттестации графики меняют только вкладку.
    var session = assessment(state.exams, state.retakes, app.now().date);
    var shown = state.assessment;
    if (app.route.kind === 'exams' || app.route.kind === 'retakes' || !shown ||
        session.title !== shown.title || session.first !== shown.first || session.live !== shown.live) renderSoon();
  }
  api[name](date).then(function (body) {
    if (!validSection(body, name, date)) throw new Error('Ответ не соответствует разделу');
    delete state.failedBy[key];
    finish(body);
  }).catch(function (error) {
    setTimeout(function () {
      if (refreshAtStart !== sectionRefresh && error instanceof api.NetError &&
          app.route.kind === name && (!date || date === roomDay())) {
        mark.loading = false;
        loadSection(name, true, date);
        return;
      }
      // При временном сбое оставляем уже показанный график.
      var missing = date && error instanceof api.HttpError && error.status === 404;
      if (missing) delete state.failedBy[key];
      else state.failedBy[key] = failedBy(error);
      if (force && !missing && have && have !== 'failed' && app.route.kind === name) {
        snackbar('Не удалось обновить раздел. На экране прежние данные');
      }
      finish(missing ? 'missing' : have || 'failed');
    }, force ? Math.max(0, RETRY_SHOWN_MS - (Date.now() - started)) : 0);
  });
}

export function loadRetakes(force) { loadSection('retakes', force); }
export function loadExams(force) { loadSection('exams', force); }
export function loadRooms(date, force) { loadSection('rooms', force, date); }

function roomDay() {
  return (state.roomsUi && state.roomsUi.date) || app.now().date;
}

/** После восстановления связи не выдерживаем паузу в открытом разделе. */
export function refreshOpenSection(force) {
  sectionRefresh++;
  var route = app.route;
  if (route.id && state.other && (force || state.other.failed)) loadOther(route.kind, route.id, true);
  if (route.kind === 'rooms') {
    var date = roomDay();
    if (force || state.failedBy['rooms:' + date]) loadRooms(date, true);
  }
  if (route.kind === 'exams' && (force || state.failedBy.exams)) loadExams(true);
  if (route.kind === 'retakes' && (force || state.failedBy.retakes)) loadRetakes(true);
  if (routeNeedsLists(route)) loadLists(force && !route.id && (route.kind === 'groups' || route.kind === 'teachers'));
}

var otherTicket = 0;

/** Чужое расписание открыто снова — не старше этого, иначе перезапросить. */
var OTHER_FRESH_MS = 5 * 60 * 1000;

export function loadOther(kind, id, force) {
  var other = state.other;
  // Тот же и свежий или уже грузится — не качать.
  if (other && other.kind === kind && other.id === id &&
    (other.pending || (!force && !other.failed && Date.now() - (other.at || 0) < OTHER_FRESH_MS))) return;
  // Перезапрос того же — прежнее остаётся на экране, пока не придёт новое, и
  // остаётся, если не пришло: без связи оно лучше пустоты.
  var prev = other && other.kind === kind && other.id === id && other.schedule ? other : null;
  // Номер запроса: поздний ответ прежнего не затирает свежий.
  var ticket = ++otherTicket;
  var refreshAtStart = sectionRefresh;
  state.other = { kind: kind, id: id, loading: !prev, pending: true, schedule: prev && prev.schedule, at: prev && prev.at, ticket: ticket };
  repo.otherSchedule(kind, id).then(function (r) {
    if (!state.other || state.other.ticket !== ticket) return;
    if (r.schedule || r.notFound || !prev) {
      state.other = {
        kind: kind, id: id, loading: false, schedule: r.schedule || null, at: r.schedule ? Date.now() : null,
        notFound: !!r.notFound, failed: !r.schedule && !r.notFound, answered: !!r.answered, ticket: ticket,
      };
    } else {
      state.other = { kind: kind, id: id, loading: false, schedule: prev.schedule, at: prev.at, failed: true, ticket: ticket };
    }
    if (app.route.kind !== kind || app.route.id !== id) return;
    if (refreshAtStart !== sectionRefresh && state.other.failed && !r.answered) loadOther(kind, id, true);
    else renderSoon();
  });
}

function failText(result) {
  if (result.kind === 'partial') return partialText(result.missed, result.fresh || []);
  if (result.kind === 'gone') {
    return repo.isTeacher() ? 'Вас больше нет в таблице — выберите себя заново'
      : 'Группы больше нет в таблице — выберите заново';
  }
  var error = result.error;
  if (error instanceof api.HttpError) {
    if (error.status === 429) return 'Сервер занят, попробуйте через минуту';
    if (error.status === 404) {
      // Первый час после пропажи код ответа выглядел бы поломкой (refreshFailure в приложении).
      return repo.isTeacher() ? 'Вас не нашлось в таблице. Не вернётся за час — выберите себя заново'
        : 'Группы не нашлось в таблице. Не вернётся за час — выберите её заново';
    }
    if (error.status === 503) {
      return 'Сервер сейчас не отдаёт это расписание, на экране прежнее. ' +
        'Не пройдёт за час — напишите автору в Telegram: @toomonn';
    }
    // Число людям ни о чём: 5xx — сбой самого сервера, не интернета (App.kt).
    if (error.status >= 500 && error.status < 600) {
      return 'Не удалось обновить: сбой на сервере, на экране прежнее. Повторите позже';
    }
    return 'Не удалось обновить: сервер ответил ' + error.status;
  }
  if (error instanceof api.NetError) {
    return error.timeout ? 'Не удалось обновить: сервер не ответил за 15 секунд'
      : 'Не удалось обновить: нет связи с сервером';
  }
  return 'Не удалось обновить: сервер прислал непонятный ответ';
}

/**
 * Своё пришло, другие группы — не все. Про прежние пары — только если они
 * есть: у только что добавленной группы их нет (partialText в App.kt).
 */
function partialText(missed, fresh) {
  var one = missed.length === 1;
  var names = missed.join(', ');
  var isNew = function (name) { return fresh.indexOf(name) >= 0; };
  if (missed.every(isNew)) {
    return one ? 'Не загрузилась группа ' + names + ': её пары придут со следующим обновлением'
      : 'Не загрузились группы ' + names + ': их пары придут со следующим обновлением';
  }
  if (!missed.some(isNew)) {
    return one ? 'Не обновилась группа ' + names + ': на экране её прежние пары'
      : 'Не обновились группы ' + names + ': на экране их прежние пары';
  }
  return 'Не обновились группы ' + names + ': пары придут со следующим обновлением';
}

var flashTimer = null;
var retryTimer = null;

/** Не удалось — ещё раз через минуту: одна неудача ещё не «сервер не отвечает». */
function retrySoon() {
  if (retryTimer) return;
  retryTimer = setTimeout(function () {
    retryTimer = null;
    if (document.visibilityState !== 'hidden') refresh(false, false);
  }, 60000);
}

/** Сказать чтецу экрана — через живую область вне перестраиваемого экрана. */
function announce(text) {
  var live = document.getElementById('live');
  if (!live) return;
  live.textContent = '';
  setTimeout(function () { live.textContent = text; }, 50);
}
/** Оборот ⟳; тот же, что в app.css. */
var SPIN_MS = 450;

/**
 * Обновить своё расписание. `manual` — нажали ⟳: тогда неудача — плашкой, и
 * заодно перечитывается открытое чужое расписание. ⟳ крутится и даёт галочку
 * только от нажатия и выбора группы (`spin`). Автоматические проверки идут молча.
 */
export function refresh(force, manual, spin) {
  if (!repo.chosen()) return;
  if (manual || spin) {
    if (!state.spinning && !state.spinningDown) state.spinStart = Date.now();
    state.spinning = true;
    state.flash = false;
  }
  state.refreshing = true;
  state.lastRefresh = Date.now();
  if (manual) refreshOpenSection(true);
  if (manual || spin) redrawRefresh();
  if (!repo.saved() && !app.route.kind) renderSoon();
  var wasBroken = repo.serverBroken();
  repo.refresh(force, renderSoon).then(function (result) {
    // Сервер мог вернуть новый id преподавателя или добавленной группы.
    if (app.pushBehind()) app.syncPush(true);
    // Крестик — у любой неудачи и снимается любой удачей: иначе автообновление
    // без сети зажгло бы галочку.
    if (result.kind === 'failed') {
      state.refreshFailed = true;
      retrySoon();
    } else if (result.kind !== 'nogroup') {
      state.refreshFailed = false;
    }
    // Другие группы не все: крестик с их именами и повтор через минуту.
    state.partial = result.kind === 'partial' ? result.missed : null;
    if (state.partial) retrySoon();
    else if (result.kind === 'updated' || result.kind === 'fresh') {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
    if (manual && (result.kind === 'failed' || result.kind === 'gone' || result.kind === 'partial')) {
      snackbar(failText(result));
    }
    state.refreshing = repo.isRefreshing();
    // Видимый оборот кончается с последним заходом, чьим бы он ни был.
    if (result.kind === 'fresh' && !wasBroken && !repo.serverBroken() && !state.flash && app.route.screen === 'main') {
      redrawChecked();
      loadExams(false);
      loadRetakes(false);
      if (app.route.kind === 'rooms') loadRooms(roomDay(), false);
    } else renderSoon();
    if (state.refreshing || !state.spinning) return;
    state.spinning = false;
    // Хотя бы один целый оборот: замерший на полповороте выглядит зависшим.
    state.spinningDown = true;
    var turns = Math.max(1, Math.ceil((Date.now() - state.spinStart) / SPIN_MS));
    setTimeout(function () {
      state.spinningDown = false;
      if (state.spinning) return;
      state.flash = true;
      state.flashAt = Date.now();
      if (manual) announce(refreshLabel(app) || 'Расписание обновлено');
      redrawRefresh();
      clearTimeout(flashTimer);
      flashTimer = setTimeout(function () {
        state.flash = false;
        redrawRefresh();
      }, 900);
    }, Math.max(0, state.spinStart + turns * SPIN_MS - Date.now()));
  });
}
