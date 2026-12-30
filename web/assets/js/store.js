// Хранилище браузера: выбор, последнее расписание, списки, состояние сервера.
//
// localStorage один на все адреса сайта, поэтому у tested свой префикс. Браузер
// может запретить хранилище (приватный режим) — тогда всё живёт в памяти до
// закрытия страницы.

export var CHANNEL = typeof location !== 'undefined' && /^\/tested(\/|$)/.test(location.pathname)
  ? 'tested' : 'main';
var PREFIX = CHANNEL === 'tested' ? 'wct:' : 'wc:';

var memory = Object.create(null);
var storage = null;
try {
  // При полной квоте прежние выбор и расписание всё ещё доступны для чтения.
  localStorage.getItem(PREFIX + 'role');
  storage = localStorage;
} catch (e) {
  storage = null;
}

export function persistent() {
  return storage !== null;
}

export function scheduleChanged(event) {
  if (!storage || event.storageArea !== storage) return false;
  if (event.key === null) return true;
  return event.key.indexOf(PREFIX) === 0 &&
    ['role', 'group', 'teacher', 'schedule', 'extras', 'extraSchedules'].indexOf(event.key.slice(PREFIX.length)) >= 0;
}

/** Значение строкой, как лежит: по ней сверяют, не изменилось ли, без разбора. */
export function raw(key) {
  var stored = null;
  if (storage) {
    try { stored = storage.getItem(PREFIX + key); } catch (e) {
      return memory[key] ? memory[key].value : null;
    }
  }
  // Пока места не было, снимок жил только во вкладке. Новая запись из
  // соседней вкладки должна заменить его и здесь.
  if (memory[key]) {
    if (stored === memory[key].previous) return memory[key].value;
    delete memory[key];
  }
  return stored;
}

export function get(key) {
  var text = raw(key);
  if (text == null) return null;
  try { return JSON.parse(text); } catch (e) { return null; }
}

export function set(key, value) {
  if (value == null) return remove(key);
  var raw = JSON.stringify(value);
  if (storage) {
    try {
      storage.setItem(PREFIX + key, raw);
      delete memory[key];
      return;
    } catch (e) { /* переполнено или запрещено */ }
  }
  keepInMemory(key, raw);
}

export function remove(key) {
  keepInMemory(key, null);
}

function keepInMemory(key, value) {
  delete memory[key];
  var previous = null;
  if (storage) {
    // Если браузер запретил и удаление, не возвращать прежнее значение.
    try { storage.removeItem(PREFIX + key); } catch (e) { previous = raw(key); }
  }
  if (value !== null || previous !== null) memory[key] = { value: value, previous: previous };
}
