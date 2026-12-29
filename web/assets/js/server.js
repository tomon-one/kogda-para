// Что сайт помнит о сервере: состояние, неудачи связи подряд и 404 групп
// (как ScheduleStore в приложении). Наружу — через repo.js.

import * as api from './api.js';
import * as store from './store.js';

/** Неудачи с таким перерывом — не одна цепочка (UNREACHABLE_STREAK_GAP приложения). */
var UNREACHABLE_STREAK_GAP_MS = 3 * 60 * 60 * 1000;
var UNREACHABLE_BROKEN_AFTER_MS = 30 * 60 * 1000;

/** 404 подтверждается повтором не раньше чем через час: опечатку колледж чинит быстрее. */
var GONE_CONFIRM_MS = 60 * 60 * 1000;

export var STATUS_UNREACHABLE = 'unreachable';

/** Автор сказал, что колледж правит таблицу (`refresh` в /v2/meta). */
export var STATUS_EDITING = 'editing';

/** {status, src_url, since} — как сервер сказал о себе в последний раз. */
export function serverState() {
  return store.get('server') || { status: 'ok' };
}

export function serverBroken() {
  var s = serverState();
  return !!s.status && s.status !== 'ok';
}

/** Своё уже отвечало 404 при здоровом сервере — подтверждения ещё нет. */
export function goneSuspected() {
  return !!store.get('gone');
}

export function gone() {
  var g = store.get('gone');
  return !!(g && g.confirmed);
}

/**
 * Состояние обновления. Непрочитанные дни одной-двух групп служба отдаёт
 * общим `stale` для прежних версий, а `refresh` — без них: их пометка — у
 * самих дней (`un` в расписании), не плашкой сбоя на всех.
 */
export function health(meta) {
  return meta.refresh || meta.status;
}

function putServerState(status, srcUrl, since, checked) {
  var old = serverState();
  var next = { status: status || 'ok' };
  // Адрес таблицы — только если пришёл: без него плашке сбоя некуда вести.
  if (srcUrl || old.src_url) next.src_url = srcUrl || old.src_url;
  if (since) next.since = since;
  // Когда служба последний раз читала таблицу: о телефоне говорит fetchedAt, и путать их нельзя.
  if (checked) next.checked = checked;
  store.set('server', next);
}

/** Своё расписание тоже подтверждает связь, даже если meta не дошёл. */
export function noteAnswer(meta) {
  store.remove('unreachable');
  store.set('lastOk', Date.now());
  if (meta) {
    var status = health(meta);
    putServerState(status, meta.src_url, status === 'ok' ? null : meta.since, meta.checked);
  } else if (serverState().status === STATUS_UNREACHABLE) {
    putServerState('ok');
  }
}

/** Нужны две неудачи подряд при живой сети и полчаса с последнего ответа. */
export function noteUnreachable() {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return;
  var now = Date.now();
  var u = store.get('unreachable');
  // Вечерняя неудача и утренняя — не две подряд.
  var streak = !!u && now - (u.last || 0) < UNREACHABLE_STREAK_GAP_MS;
  var chain = { since: streak ? u.since : now, last: now, count: streak ? (u.count || 1) + 1 : 1 };
  store.set('unreachable', chain);
  var since = store.get('lastOk') || chain.since;
  if (chain.count >= 2 && now - since >= UNREACHABLE_BROKEN_AFTER_MS) {
    putServerState(STATUS_UNREACHABLE, null, new Date(since).toISOString());
  }
}

/**
 * Пришло уведомление «выберите заново»: служба уже ждала свой час, и
 * следующее 404 своего — подтверждённое, без второго часа. Подсказка живёт
 * сутки и снимается первым же ответом своего и новым выбором: вернулась
 * группа — не повод сразу верить будущему 404.
 */
export function expectGone() {
  store.set('goneHint', Date.now());
  // Свой — запросить в этом же заходе, даже если таблица не менялась: иначе
  // подсказка пролежала бы сутки и подтвердила бы любое будущее 404 сразу.
  store.remove('gen');
}

/** Отметить 404; true — подтверждено повтором через час. */
export function noteNotFound(now) {
  var g = store.get('gone');
  var hint = store.get('goneHint');
  if (hint != null) store.remove('goneHint');
  var since = g ? g.since : now;
  var confirmed = !!(g && g.confirmed) || now - since >= GONE_CONFIRM_MS ||
    (hint != null && now - hint < 24 * 60 * 60 * 1000);
  store.set('gone', { since: since, confirmed: confirmed });
  return confirmed;
}

/** Первое 404 у добавленной группы сохраняет её пары до подтверждения. */
export function extraNotFound(group, now) {
  if (group.goneSince == null) return Object.assign({}, group, { goneSince: now });
  if (now - group.goneSince >= GONE_CONFIRM_MS) return Object.assign({}, group, { gone: true });
  return group;
}

export function isNotFound(error) {
  return error instanceof api.HttpError && error.status === 404;
}
