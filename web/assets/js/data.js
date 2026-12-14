// Данные: списки групп и преподавателей, чужое расписание и обновление
// своего — с крутилкой ⟳, галочкой и строкой о неудаче.

import * as repo from './repo.js';
import * as store from './store.js';
import { snackbar } from './ui/dom.js';
import * as api from './api.js';
import { refreshLabel } from './ui/today.js';
import { state, app } from './state.js';
import { render, redrawRefresh } from './render.js';

/**
 * Свежие списки — не при каждом заходе: группа, открывшая ссылку разом с
 * общего адреса, упрётся в 429 на экране выбора.
 */
var LISTS_FRESH_MS = 12 * 3600 * 1000;
var listsLoading = false;

export function emptyList(list) {
  return !list || !list.length;
}

/**
 * Списки групп и преподавателей: сохранённые — сразу; за свежими — если
 * сохранённых нет, им больше полусуток или просят явно (`force`: «Повторить»,
 * ⟳). null — крутилка, [] — не загрузился.
 */
export function loadLists(force) {
  var cachedGroups = repo.cachedGroups();
  var cachedTeachers = repo.cachedTeachers();
  if (cachedGroups.length) state.groups = cachedGroups;
  if (cachedTeachers.length) state.teachers = cachedTeachers;
  var old = Date.now() - (store.get('listsAt') || 0) > LISTS_FRESH_MS;
  if (listsLoading || (!force && !old && cachedGroups.length && cachedTeachers.length)) return;
  listsLoading = true;
  if (!cachedGroups.length || !cachedTeachers.length) {
    if (!cachedGroups.length) state.groups = null;
    if (!cachedTeachers.length) state.teachers = null;
    render();
  }
  Promise.all([repo.freshGroups(), repo.freshTeachers()]).then(function (fresh) {
    listsLoading = false;
    state.groups = fresh[0].list || cachedGroups;
    state.teachers = fresh[1].list || cachedTeachers;
    state.listsBusy = !!(fresh[0].busy || fresh[1].busy);
    if (fresh[0].list && fresh[1].list) {
      store.set('listsAt', Date.now());
      repo.followRenamedPins(fresh[1].list);
    }
    render();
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
function failedBy(error) { return error instanceof api.HttpError ? 'server' : 'net'; }

var sections = {};

/**
 * Раздел с сервера под ключом [key] (он же — ключ причины сбоя): при первом
 * открытии и когда полежал [freshMs]. [slot] читает и пишет его в state.
 * [on404] — чем считать 404 (кабинеты: дня в таблице нет), иначе это сбой.
 */
function loadSection(key, freshMs, slot, fetch, force, on404) {
  var mark = sections[key] || (sections[key] = { loading: false, at: 0 });
  if (mark.loading) return;
  var have = slot.get();
  var age = Date.now() - mark.at;
  if (!force && have && have !== 'failed' && age < freshMs) return;
  if (!force && have === 'failed' && age < RETRY_MS) return;
  mark.loading = true;
  var started = Date.now();
  if (force && have === 'failed') {
    slot.set(null);
    render();
  }
  fetch().then(function (body) {
    mark.loading = false;
    mark.at = Date.now();
    slot.set(body);
    render();
  }, function (error) {
    setTimeout(function () {
      mark.loading = false;
      mark.at = Date.now();
      var missing = on404 && error instanceof api.HttpError && error.status === 404;
      // Уже показанный список не прячем из-за одного неудачного запроса.
      var shown = slot.get();
      if (missing || !shown || shown === 'failed') slot.set(missing ? on404 : 'failed');
      state.failedBy[key] = failedBy(error);
      render();
    }, force ? Math.max(0, RETRY_SHOWN_MS - (Date.now() - started)) : 0);
  });
}

/** Лист пересдач: при первом открытии вкладки и когда полежал полчаса. */
export function loadRetakes(force) {
  loadSection('retakes', RETAKES_FRESH_MS, {
    get: function () { return state.retakes; },
    set: function (value) { state.retakes = value; },
  }, api.retakes, force);
}

export function loadExams(force) {
  loadSection('exams', RETAKES_FRESH_MS, {
    get: function () { return state.exams; },
    set: function (value) { state.exams = value; },
  }, api.exams, force);
}

export function loadRooms(date, force) {
  loadSection('rooms:' + date, ROOMS_FRESH_MS, {
    get: function () { return state.rooms[date]; },
    set: function (value) { state.rooms[date] = value; },
  }, function () { return api.rooms(date); }, force, 'missing');
}

var otherTicket = 0;

/** Чужое расписание открыто снова — не старше этого, иначе перезапросить. */
var OTHER_FRESH_MS = 5 * 60 * 1000;

export function loadOther(kind, id) {
  var other = state.other;
  // Тот же и свежий или уже грузится — не качать.
  if (other && other.kind === kind && other.id === id &&
    (other.pending || (!other.failed && Date.now() - (other.at || 0) < OTHER_FRESH_MS))) return;
  // Перезапрос того же — прежнее остаётся на экране, пока не придёт новое, и
  // остаётся, если не пришло: без связи оно лучше пустоты.
  var prev = other && other.kind === kind && other.id === id && other.schedule ? other : null;
  // Номер запроса: поздний ответ прежнего не затирает свежий.
  var ticket = ++otherTicket;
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
    render();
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
 * только от нажатия и выбора группы (`spin`): заходы при открытии, возврате
 * и раз в час идут молча.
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
  if (manual && app.route.id && state.other) {
    state.other.failed = true;
    loadOther(app.route.kind, app.route.id);
  }
  // Списки не загрузились — ⟳ пробует и их: так и обещает текст под ними.
  if (manual && (emptyList(state.groups) || emptyList(state.teachers))) loadLists(true);
  render();
  var extrasBefore = store.raw('extras');
  repo.refresh(force, function () { render(); }).then(function (result) {
    // У переименованной группы меняется id, по которому следит подписка.
    if (extrasBefore !== store.raw('extras') && app.pushBehind()) app.syncPush(true);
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
    if (manual && (result.kind === 'failed' || result.kind === 'gone' || result.kind === 'partial')) {
      snackbar(failText(result));
    }
    state.refreshing = repo.isRefreshing();
    // Видимый оборот кончается с последним заходом, чьим бы он ни был.
    if (state.refreshing || !state.spinning) {
      render();
      return;
    }
    state.spinning = false;
    // Хотя бы один целый оборот: замерший на полповороте выглядит зависшим.
    state.spinningDown = true;
    render();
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
