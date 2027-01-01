// У двух каналов сайта общий localStorage, поэтому tested использует собственный префикс.
// При запрете хранилища выбор и расписание остаются в памяти вкладки до закрытия страницы.

export var CHANNEL = typeof location !== 'undefined' && /^\/tested(\/|$)/.test(location.pathname)
  ? 'tested' : 'main';
var PREFIX = CHANNEL === 'tested' ? 'wct:' : 'wc:';

var memory = Object.create(null);
var storage = null;
try {
  // Даже при исчерпанной квоте можно прочитать сохранённый выбор и расписание.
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

/** Сравнение исходных строк позволяет проверить изменения без повторного разбора JSON. */
export function raw(key) {
  var stored = null;
  if (storage) {
    try { stored = storage.getItem(PREFIX + key); } catch (e) {
      return memory[key] ? memory[key].value : null;
    }
  }
  // При исчерпанной квоте снимок оставался в памяти. Запись из другой вкладки должна заменить его.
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
