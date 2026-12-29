// Часы колледжа и ответы API для проверок расписания и состояния сервера.
import test from 'node:test';
import * as store from '../assets/js/store.js';

// Понедельник, 28 сентября 2026, 12:00 по Новосибирску.
export const MONDAY_NOON = Date.UTC(2026, 8, 28, 5, 0, 0);
export const HOUR = 3600 * 1000;

export const mock = {};
const realNow = Date.now;
const realFetch = globalThis.fetch;

function fetchReply(url) {
  mock.requests.push(url);
  const handler = mock.server(url);
  if (handler === 'down') return Promise.reject(new TypeError('Failed to fetch'));
  return Promise.resolve(handler).then(([status, body]) => ({
    ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body),
  }));
}

export function schedule(id, name, gen, extra) {
  return Object.assign({
    v: 1, g: id, gn: name, gen, cov: ['2026-09-28', '2026-10-03'], bells: { 1: ['09:00', '10:30'] },
    days: [{ d: '2026-09-28', l: [{ n: 1, s: 'Физика', r: '101' }] }],
  }, extra || {});
}

export function reset() {
  ['groups', 'teachers', 'pinnedGroups', 'pinnedTeachers', 'format',
    'role', 'group', 'teacher', 'second', 'schedule', 'gen', 'fetchedAt', 'window', 'partial', 'server',
    'unreachable', 'gone', 'goneHint', 'secondGone', 'lastOk', 'extras', 'extraSchedules',
    'scheduleCalendar', 'subjectCatalog', 'subjectCatalogBySource'].forEach(store.remove);
  mock.clock = MONDAY_NOON;
  mock.server = null;
  mock.requests = [];
}

export function healthy(gen, routes) {
  return (url) => {
    if (url === '/v2/meta') return [200, { v: 1, gen, status: 'ok', src_url: 'https://sheet#gid=1' }];
    for (const [prefix, answer] of routes) if (url.indexOf(prefix) === 0) return answer;
    return [404, { error: 'нет' }];
  };
}

test.beforeEach(() => {
  reset();
  Date.now = () => mock.clock;
  globalThis.fetch = fetchReply;
});

test.afterEach(() => {
  Date.now = realNow;
  globalThis.fetch = realFetch;
});
