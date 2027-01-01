// Состояние сервера, серии сетевых ошибок и обработка 404 для выбранных расписаний (ScheduleStore в приложении).

import * as api from './api.js';
import * as store from './store.js';

/** После длинного перерыва начинается новая серия ошибок (UNREACHABLE_STREAK_GAP в приложении). */
var UNREACHABLE_STREAK_GAP_MS = 3 * 60 * 60 * 1000;
var UNREACHABLE_BROKEN_AFTER_MS = 30 * 60 * 1000;

/** Интервал подтверждения 404 даёт время исправить опечатку в таблице. */
var GONE_CONFIRM_MS = 60 * 60 * 1000;

export var STATUS_UNREACHABLE = 'unreachable';

/** Значение editing в поле refresh означает, что колледж редактирует таблицу. */
export var STATUS_EDITING = 'editing';

/** Последнее известное состояние сервера с адресом таблицы и временем последней проверки. */
export function serverState() {
  return store.get('server') || { status: 'ok' };
}

export function serverBroken() {
  var s = serverState();
  return !!s.status && s.status !== 'ok';
}

/** Запись о 404 при исправном сервере сохраняется до успешного ответа или смены выбора. */
export function goneSuspected() {
  return !!store.get('gone');
}

export function gone() {
  var g = store.get('gone');
  return !!(g && g.confirmed);
}

/**
 * Старое поле status может содержать stale из-за отдельных непрочитанных дней.
 * Поле refresh отражает общий сбой, а un отмечает затронутые дни в расписании.
 */
export function health(meta) {
  return meta.refresh || meta.status;
}

function putServerState(status, srcUrl, since, checked) {
  var old = serverState();
  var next = { status: status || 'ok' };
  // Последний известный адрес таблицы нужен для ссылки в сообщении о сбое.
  if (srcUrl || old.src_url) next.src_url = srcUrl || old.src_url;
  if (since) next.since = since;
  // checked — время проверки таблицы службой, fetchedAt — время проверки расписания браузером.
  if (checked) next.checked = checked;
  store.set('server', next);
}

/** Успешная загрузка расписания подтверждает доступность сервера даже без ответа /v2/meta. */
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

/** Для предупреждения нужны две ошибки подряд при доступной сети и полчаса без успешного ответа. */
export function noteUnreachable() {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return;
  var now = Date.now();
  var u = store.get('unreachable');
  // Большой перерыв между проверками прерывает серию ошибок.
  var streak = !!u && now - (u.last || 0) < UNREACHABLE_STREAK_GAP_MS;
  var chain = { since: streak ? u.since : now, last: now, count: streak ? (u.count || 1) + 1 : 1 };
  store.set('unreachable', chain);
  var since = store.get('lastOk') || chain.since;
  if (chain.count >= 2 && now - since >= UNREACHABLE_BROKEN_AFTER_MS) {
    putServerState(STATUS_UNREACHABLE, null, new Date(since).toISOString());
  }
}

/**
 * После уведомления «выберите заново» служба уже подтвердила отсутствие расписания.
 * Следующий 404 не требует часового ожидания. Подсказка действует сутки, до успешной загрузки или смены выбора.
 */
export function expectGone() {
  store.set('goneHint', Date.now());
  // Проверка нужна сразу даже при прежнем gen, чтобы подсказка не подтвердила более поздний 404.
  store.remove('gen');
}

/** Повторный 404 через час или недавнее уведомление подтверждает отсутствие расписания. */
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

/** При первом 404 дополнительная группа сохраняет пары до подтверждения. */
export function extraNotFound(group, now) {
  if (group.goneSince == null) return Object.assign({}, group, { goneSince: now });
  if (now - group.goneSince >= GONE_CONFIRM_MS) return Object.assign({}, group, { gone: true });
  return group;
}

export function isNotFound(error) {
  return error instanceof api.HttpError && error.status === 404;
}
