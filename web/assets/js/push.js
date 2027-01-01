// Сайт управляет подпиской Web Push и хранит выбор в браузере под ключом push.
// За содержание и время отправки уведомлений отвечает служба в server/rust-parser/src/push/.

import * as store from './store.js';
import { apiFetch } from './api.js';
import { isIos, standalone } from './ui/dom.js';

var KEY = 'push';
var TIMEOUT_MS = 30000;
// Суточная синхронизация восстанавливает подписку после её смены браузером или потери на сервере.
var RESYNC_MS = 24 * 60 * 60 * 1000;
// Ключ службы меняется редко, поэтому достаточно одной проверки в час.
var KEY_CHECK_MS = 60 * 60 * 1000;

export var REMIND_CHOICES = [10, 15, 20, 30, 45, 60, 90, 120, 180, 240];

function PushError(reason) {
  this.name = 'PushError';
  this.reason = reason;
  this.message = reason;
}
PushError.prototype = Object.create(Error.prototype);
PushError.prototype.constructor = PushError;

function supported() {
  return typeof window !== 'undefined' && window.isSecureContext && 'serviceWorker' in navigator &&
    'PushManager' in window && 'Notification' in window;
}

/** Встроенные браузеры на базе Android WebView могут не поддерживать Push API. */
function webView() {
  return typeof navigator !== 'undefined' && /; wv\)/.test(navigator.userAgent || '');
}

/**
 * Причина недоступности уведомлений или null, если подписка возможна.
 * На iOS уведомления требуют запуска сайта с экрана «Домой» (home).
 */
export function blocker() {
  if (isIos() && !standalone()) return 'home';
  // Для встроенного браузера Telegram и других WebView есть отдельная подсказка.
  if (!supported()) return webView() ? 'webview' : 'unsupported';
  if (Notification.permission === 'denied') return 'denied';
  return null;
}

/** remind — минуты до начала пары, digest — минуты от полуночи до сводки. Ноль отключает соответствующую опцию. */
export function choice() {
  var saved = store.get(KEY);
  return {
    changes: !!(saved && saved.changes),
    remind: (saved && saved.remind) || 0,
    digest: (saved && saved.digest) || 0,
  };
}

export function enabled() {
  var c = choice();
  return c.changes || c.remind > 0 || c.digest > 0;
}

/** Допустимый интервал сводки должен совпадать с проверкой в server/rust-parser/src/push_store.rs. */
export var DIGEST_MIN = 16 * 60;
export var DIGEST_MAX = 23 * 60 + 59;
var DIGEST_DEFAULT = 20 * 60;

/** При повторном включении сводки восстанавливается последнее выбранное время. */
export function lastDigest() {
  var saved = store.get(KEY);
  return (saved && (saved.digest || saved.lastDigest)) || DIGEST_DEFAULT;
}

/** До первого выбора напоминание приходит за 20 минут. Выключение сохраняет выбранный интервал. */
export function lastRemind() {
  var saved = store.get(KEY);
  return (saved && (saved.remind || saved.last)) || 20;
}

/** Сохранённые настройки могут остаться включёнными после отзыва разрешения в браузере. */
export function revoked() {
  return enabled() && supported() && Notification.permission !== 'granted';
}

/** Служба доставки определяется по адресу подписки, а до её оформления — по браузеру. */
export function service() {
  var saved = store.get(KEY);
  var host = '';
  try { host = saved && saved.endpoint ? new URL(saved.endpoint).hostname : ''; } catch (e) { host = ''; }
  var ua = (typeof navigator !== 'undefined' && navigator.userAgent) || '';
  if (/mozilla\.com$/.test(host) || (!host && /Firefox\//.test(ua))) return 'Mozilla';
  if (/apple\.com$/.test(host) || (!host && /Safari\//.test(ua) && !/Chrome\/|Chromium\/|Edg\//.test(ua))) return 'Apple';
  if (/windows\.com$/.test(host) || (!host && /Edg\//.test(ua))) return 'Microsoft';
  return 'Google';
}

function withTimeout(promise, controller) {
  var timer = null;
  var timeout = new Promise(function (resolve, reject) {
    timer = setTimeout(function () {
      if (controller) controller.abort();
      reject(new PushError('timeout'));
    }, TIMEOUT_MS);
  });
  return Promise.race([promise, timeout]).then(function (value) {
    clearTimeout(timer);
    return value;
  }, function (error) {
    clearTimeout(timer);
    throw error;
  });
}

function request(path, body) {
  var init = { credentials: 'omit' };
  var controller = typeof AbortController === 'function' ? new AbortController() : null;
  if (controller) init.signal = controller.signal;
  if (body) {
    init.method = 'POST';
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify(body);
  }
  return withTimeout(apiFetch(path, init).then(function (response) {
    // Лимит nginx для общего IP может исчерпать вся группа. При HTTP 429 достаточно подождать.
    if (response.status === 429) throw new PushError('busy');
    if (!response.ok) throw new PushError(response.status === 404 && !body ? 'off' : 'server');
    return response.status === 204 ? null : response.json();
  }, function () {
    throw new PushError('network');
  }), controller);
}

/** Старые версии Safari передают результат через callback. В новых браузерах доступен Promise. */
function askPermission() {
  if (Notification.permission === 'granted') return Promise.resolve('granted');
  return new Promise(function (resolve) {
    var result = Notification.requestPermission(resolve);
    if (result && typeof result.then === 'function') result.then(resolve, function () { resolve('denied'); });
  });
}

/**
 * До установки воркера /tested/ браузер может вернуть регистрацию основного сайта (scope /).
 * Проверка scope защищает основную подписку от перезаписи настройками tested.
 */
export function ownRegistration() {
  var scope = new URL('./', location.href).href;
  return navigator.serviceWorker.getRegistration().then(function (registration) {
    return registration && registration.scope === scope ? registration : null;
  });
}

function worker() {
  return ownRegistration().then(function (registration) {
    return registration || navigator.serviceWorker.register('sw.js');
  }).then(function (registration) {
    if (registration.active) return registration;
    // ready может относиться к корневому воркеру, поэтому важна активация выбранной регистрации.
    var pending = registration.installing || registration.waiting;
    if (!pending) throw new PushError('off');
    return withTimeout(new Promise(function (resolve, reject) {
      function check() {
        if (pending.state === 'activated') resolve(registration);
        else if (pending.state === 'redundant') reject(new PushError('off'));
        else return;
        pending.removeEventListener('statechange', check);
      }
      pending.addEventListener('statechange', check);
      check();
    }));
  });
}

function keyBytes(text) {
  var base64 = (text + '===='.slice(0, (4 - text.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  var raw = atob(base64);
  var out = new Uint8Array(raw.length);
  for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** После смены ключа службы подписку браузера нужно оформить заново. */
function subscription(registration, checkedKey) {
  return (checkedKey ? Promise.resolve(checkedKey) : request('/v2/push/key')).then(function (body) {
    var key = body.key;
    var extraGone = body.extraGone === true;
    var saved = store.get(KEY);
    return registration.pushManager.getSubscription().then(function (current) {
      if (current && saved && saved.key && saved.key !== key) {
        return current.unsubscribe().then(function () { return null; }, function () { return null; });
      }
      return current;
    }).then(function (current) {
      if (current) return { sub: current, key: key, extraGone: extraGone };
      return registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) })
        .then(function (sub) { return { sub: sub, key: key, extraGone: extraGone }; });
    });
  });
}

// Очередь предотвращает создание двух подписок при быстрых нажатиях.
var queue = Promise.resolve();
function serial(work) {
  var run = queue.then(work, work);
  queue = run.then(function () {}, function () {});
  return run;
}

// У каждой вкладки своя очередь. Номер до постановки в очередь защищает новый выбор от позднего ответа.
var lastRevision = 0;
function nextRevision() {
  var last = store.get('pushRevision');
  if (Number.isSafeInteger(last) && last < Number.MAX_SAFE_INTEGER) lastRevision = Math.max(lastRevision, last);
  lastRevision = Math.max(Date.now(), lastRevision + 1);
  return lastRevision;
}

// Следующее переключение должно учитывать уже сделанный выбор, даже если сервер ещё не ответил.
var wanted = null;

/** Последний выбор с учётом неподтверждённых изменений. */
export function intended() {
  return wanted || choice();
}

function settle(next, run) {
  wanted = next;
  function done() { if (wanted === next) wanted = null; }
  run.then(done, done);
  return run;
}

/** Включить или поменять. `who` — {kind: 'group'|'teacher', id}. */
export function update(next, who) {
  if (!next.changes && !(next.remind > 0) && !(next.digest > 0)) {
    return settle({ changes: false, remind: 0, digest: 0 }, disable());
  }
  // На iOS запрос разрешения должен выполняться во время нажатия, до ожидания очереди.
  var permission = askPermission();
  var revision = nextRevision();
  return settle(next, serial(function () { return subscribe(next, who, permission, revision); }));
}

function subscribe(next, who, permission, revision, checkedKey) {
  if ((store.get('pushRevision') || 0) < revision) store.set('pushRevision', revision);
  return permission.then(function (answer) {
    if (answer !== 'granted') throw new PushError('denied');
    return worker();
  }).then(function (registration) {
    return subscription(registration, checkedKey);
  }).then(function (found) {
    var json = found.sub.toJSON();
    return request('/v2/push/subscribe', {
      endpoint: json.endpoint,
      keys: json.keys,
      revision: revision,
      kind: who.kind,
      id: who.id,
      extras: found.extraGone ? who.extras || {} : undefined,
      changes: !!next.changes,
      remind: next.remind || 0,
      digest: next.digest || 0,
      site: store.CHANNEL,
    }).then(function () {
      var saved = store.get(KEY);
      if (saved && saved.revision > revision) return choice();
      store.set('pushKeyAt', Date.now());
      store.set(KEY, {
        revision: revision,
        changes: !!next.changes, remind: next.remind || 0, last: next.remind || lastRemind(),
        digest: next.digest || 0, lastDigest: next.digest || lastDigest(),
        kind: who.kind, id: who.id, extras: who.extras || {}, extraGone: found.extraGone,
        key: found.key, site: store.CHANNEL, sent: Date.now(),
        endpoint: json.endpoint,
      });
      return choice();
    });
  });
}

var REMOVE_KEY = 'push-remove';

/** Отключение уведомлений удаляет подписку и в браузере, и на сервере. */
export function disable() {
  return serial(function () {
    var previous = store.get(KEY);
    // Интервалы сохраняются для повторного включения.
    store.set(KEY, { last: lastRemind(), lastDigest: lastDigest() });
    var active = supported() ? navigator.serviceWorker.getRegistration().then(function (registration) {
      if (!registration) return null;
      if (registration.scope !== new URL('./', location.href).href) return false;
      return registration.pushManager.getSubscription();
    }).catch(function () { return null; }) : Promise.resolve(null);
    return active.then(function (sub) {
      if (sub === false) return null;
      var endpoint = sub ? sub.endpoint : (previous && previous.endpoint) || store.get(REMOVE_KEY);
      if (!endpoint) return null;
      store.set(REMOVE_KEY, endpoint);
      // Запрос удаления отправляется сразу, поскольку о локальной отписке сервер узнает лишь при HTTP 410.
      // При сбое адрес остаётся для повтора при следующей синхронизации.
      return request('/v2/push/remove', { endpoint: endpoint }).then(function () {
        store.remove(REMOVE_KEY);
      }, function () {
        store.set(REMOVE_KEY, endpoint);
      }).then(function () { return sub ? sub.unsubscribe() : null; });
    }).then(function () { return choice(); }, function () { return choice(); });
  });
}

/** При сбое удаления подписки на сервере запрос повторяется. */
function retryRemove() {
  var endpoint = store.get(REMOVE_KEY);
  if (!endpoint || enabled()) {
    if (endpoint) store.remove(REMOVE_KEY);
    return Promise.resolve();
  }
  return request('/v2/push/remove', { endpoint: endpoint }).then(function () {
    store.remove(REMOVE_KEY);
  }, function () { /* повтор при следующей синхронизации */ });
}

function selectionDiffers(saved, who) {
  return saved.kind !== who.kind || saved.id !== who.id ||
    JSON.stringify(saved.extras || {}) !== JSON.stringify(who.extras || {});
}

/** Текущий выбор отличается от последней подтверждённой подписки. */
export function behind(who) {
  var saved = store.get(KEY);
  return !!(saved && enabled() && who && selectionDiffers(saved, who));
}

/**
 * Фоновая синхронизация подписки при открытии и смене группы.
 * true — данные отправлены, false — отправка пропущена, 'failed' — нужен повтор.
 */
export function sync(who) {
  var revision = nextRevision();
  // Задержавшаяся отписка не должна стереть повторную подписку на тот же адрес.
  return serial(function () {
    return retryRemove().then(function () { return syncSubscription(who, revision); });
  });
}

function syncSubscription(who, revision) {
  var saved = store.get(KEY);
  if (!saved || !enabled() || !who || blocker() || Notification.permission !== 'granted') return false;
  if (saved.revision > revision) return false;
  function resend(checkedKey) {
    return subscribe(choice(), who, Promise.resolve(Notification.permission), revision, checkedKey)
      .then(function () { return true; }, function () { return 'failed'; });
  }
  // При смене группы А → Б → А в другой вкладке может оставаться незавершённый запрос для Б.
  if (saved.site !== store.CHANNEL || selectionDiffers(saved, who) || !saved.key ||
      store.get('pushRevision') > (saved.revision || 0) ||
      Date.now() - (saved.sent || 0) >= RESYNC_MS) return resend();
  // Если браузер сменил адрес подписки, синхронизация нужна до очередной плановой проверки.
  return ownRegistration().then(function (registration) {
    return registration ? registration.pushManager.getSubscription() : null;
  }).then(function (sub) {
    if (!sub || !saved.endpoint || sub.endpoint !== saved.endpoint) return resend();
    if (Date.now() - (store.get('pushKeyAt') || 0) < KEY_CHECK_MS) return false;
    return request('/v2/push/key').then(function (body) {
      if (body.key !== saved.key || (body.extraGone === true) !== !!saved.extraGone) return resend(body);
      store.set('pushKeyAt', Date.now());
      return false;
    }, function () { return false; });
  }, function () { return 'failed'; });
}
