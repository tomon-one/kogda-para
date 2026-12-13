// Списки групп и преподавателей и закреплённые в них: сохранённые, свежие с
// сервера и закреплённые за переименованием. Наружу — через repo.js.

import * as api from './api.js';
import * as store from './store.js';

export function cachedGroups() {
  return store.get('groups') || [];
}

export function cachedTeachers() {
  return store.get('teachers') || [];
}

/** Свежий список: {list} или {busy} — сервер занят (429), или {} — не ответил. */
function freshList(key, request) {
  return request().then(function (list) {
    if (!Array.isArray(list)) return {};
    var clean = list.filter(function (x) {
      return x && typeof x.id === 'string' && typeof x.name === 'string';
    });
    if (list.length && !clean.length) return {};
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
export function followRenamedPins(teachers) {
  var ids = new Set(teachers.map(function (teacher) { return teacher.id; }));
  return pinned('teachers').filter(function (id) { return !ids.has(id); }).reduce(function (chain, old) {
    return chain.then(function () {
      return api.teacherOne(old).then(function (body) {
        if (body && ids.has(body.g)) {
          // Пока шёл запрос, человек мог снять или поставить звезду.
          var now = pinned('teachers').map(function (id) { return id === old ? body.g : id; });
          store.set('pinnedTeachers', Array.from(new Set(now)));
        }
      }, function () { /* повтор при следующем обновлении списка */ });
    });
  }, Promise.resolve());
}

export function pinned(kind) {
  return store.get(kind === 'teachers' ? 'pinnedTeachers' : 'pinnedGroups') || [];
}

export function togglePin(kind, id) {
  var key = kind === 'teachers' ? 'pinnedTeachers' : 'pinnedGroups';
  var list = store.get(key) || [];
  store.set(key, list.indexOf(id) >= 0 ? list.filter(function (x) { return x !== id; }) : list.concat([id]));
}
