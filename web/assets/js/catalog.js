// Списки групп и преподавателей и закреплённые в них: сохранённые, свежие с
// сервера и закреплённые за переименованием. Наружу — через repo.js.

import * as api from './api.js';
import * as store from './store.js';

function cleanList(list) {
  if (!Array.isArray(list)) return null;
  var clean = list.filter(function (row) {
    return row && typeof row.id === 'string' && typeof row.name === 'string';
  });
  return list.length && !clean.length ? null : clean;
}

export function cachedGroups() {
  return cleanList(store.get('groups')) || [];
}

export function cachedTeachers() {
  return cleanList(store.get('teachers')) || [];
}

/** Свежий список: {list} или {busy} — сервер занят (429), или {} — не ответил. */
function freshList(key, request) {
  return request().then(function (list) {
    var clean = cleanList(list);
    if (!clean) return {};
    store.set(key, clean);
    return { list: clean };
  }, function (error) {
    return error instanceof api.HttpError && error.status === 429 ? { busy: true } : {};
  });
}

export function freshGroups() {
  return freshList('groups', api.groups);
}

export function freshTeachers() {
  return freshList('teachers', api.teachers);
}

/**
 * Закреплённые преподаватели — за исправленным именем: id, которого нет в
 * свежем списке, спрашиваем у сервера, и он отвечает расписанием
 * исправленного (docs/api.md). Групп сервер так не сводит — переименованная
 * отвечает 404, — поэтому их не спрашиваем: закреплённая остаётся в памяти и
 * снова видна, если группа вернётся.
 */
export async function followRenamedPins(teachers) {
  var ids = new Set(teachers.map(function (teacher) { return teacher.id; }));
  for (var old of pinned('teachers')) {
    if (ids.has(old)) continue;
    var body;
    try { body = await api.teacherOne(old); }
    catch (e) { continue; } // повтор при следующем обновлении списка
    if (!body || !ids.has(body.g)) continue;
    // Пока шёл запрос, человек мог снять или поставить звезду.
    var now = pinned('teachers').map(function (id) { return id === old ? body.g : id; });
    store.set('pinnedTeachers', Array.from(new Set(now)));
  }
}

export function pinned(kind) {
  var list = store.get(kind === 'teachers' ? 'pinnedTeachers' : 'pinnedGroups');
  return Array.isArray(list) ? list : [];
}

export function togglePin(kind, id) {
  var key = kind === 'teachers' ? 'pinnedTeachers' : 'pinnedGroups';
  var list = pinned(kind);
  store.set(key, list.indexOf(id) >= 0 ? list.filter(function (x) { return x !== id; }) : list.concat([id]));
}
