// Оба канала сайта читают один API. Для локальной разработки остаётся прокси web_dev.py.
//
// ETag и 304 браузер обрабатывает сам: `cache: 'no-cache'` велит каждый раз
// сверяться с сервером.

// Ответы — единицы килобайт: дольше 15 с ждать незачем.
var TIMEOUT_MS = 15000;

export function apiFetch(path, init) {
  var origin = typeof location !== 'undefined' && location.origin === 'https://kogda-para-nsk.ru'
    ? 'https://api.kogda-para-nsk.ru' : '';
  var options = Object.assign({ credentials: 'include', cache: 'no-cache', redirect: 'error' }, init);
  return fetch(origin + path, options);
}

export function HttpError(status) {
  this.name = 'HttpError';
  this.status = status;
  this.message = 'сервер ответил ' + status;
}
HttpError.prototype = Object.create(Error.prototype);
HttpError.prototype.constructor = HttpError;

export function NetError(why, timeout) {
  this.name = 'NetError';
  this.message = why || 'нет связи с сервером';
  this.timeout = !!timeout;
}
NetError.prototype = Object.create(Error.prototype);
NetError.prototype.constructor = NetError;

async function getJson(path) {
  var controller = typeof AbortController === 'function' ? new AbortController() : null;
  var timer = null;
  var timeout = new Promise(function (resolve, reject) {
    timer = setTimeout(function () {
      if (controller) controller.abort();
      reject(new NetError('сервер не ответил за ' + TIMEOUT_MS / 1000 + ' секунд', true));
    }, TIMEOUT_MS);
  });
  try {
    var request = apiFetch(path, controller ? { signal: controller.signal } : {}).then(function (response) {
      if (!response.ok) throw new HttpError(response.status);
      return response.json();
    }, function () {
      throw new NetError();
    });
    return await Promise.race([request, timeout]);
  } finally {
    clearTimeout(timer);
  }
}

// marks=1 — сайт знает пометку непрочитанного дня (docs/api.md).
function query(from, days) {
  return '?from=' + encodeURIComponent(from) + '&days=' + days + '&marks=1';
}

export function meta() {
  return getJson('/v2/meta');
}

export function groups() {
  return getJson('/v2/groups').then(function (body) { return body.groups; });
}

export function teachers() {
  return getJson('/v2/teachers').then(function (body) { return body.teachers; });
}

export function rooms(date) {
  return getJson('/v2/rooms?date=' + encodeURIComponent(date));
}

export function exams() {
  return getJson('/v2/exams');
}

export function retakes() {
  return getJson('/v2/retakes');
}

export function schedule(id, from, days) {
  return getJson('/v2/schedule/' + encodeURIComponent(id) + query(from, days));
}

export function teacher(id, from, days) {
  return getJson('/v2/teacher/' + encodeURIComponent(id) + query(from, days));
}

/** Короткий ответ `days=1` — чтобы узнать, под каким id сервер знает старый. */
export function teacherOne(id) {
  return getJson('/v2/teacher/' + encodeURIComponent(id) + '?days=1');
}
