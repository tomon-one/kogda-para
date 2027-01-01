import test from 'node:test';
import assert from 'node:assert/strict';

import * as repo from '../assets/js/repo.js';
import * as api from '../assets/js/api.js';
import { dayImageLink } from '../assets/js/format.js';
import * as store from '../assets/js/store.js';
import { HOUR, healthy, mock, schedule } from './mock-api.mjs';

test('оба канала сайта читают все разделы на поддомене с сессией', async () => {
  const date = '2027-01-11';
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push([url, init.credentials, init.redirect]);
    return { ok: true, json: async () => ({}) };
  };
  try {
    for (const path of ['/', '/tested/']) {
      globalThis.location = new URL(path, 'https://kogda-para-nsk.ru');
      calls.length = 0;
      await Promise.all([api.meta(), api.groups(), api.teachers(), api.rooms(date), api.exams(), api.retakes(),
        api.schedule('a', date, 14), api.teacher('b', date, 14), api.teacherOne('b'),
        api.apiFetch(dayImageLink('a', date))]);
      assert.deepEqual(calls, ['meta', 'groups', 'teachers', 'rooms?date=' + date, 'exams', 'retakes',
        'schedule/a?from=' + date + '&days=14&marks=1', 'teacher/b?from=' + date + '&days=14&marks=1',
        'teacher/b?days=1', 'day-image/a/' + date + '.png'].map(p =>
        ['https://api.kogda-para-nsk.ru/v2/' + p, 'include', 'error']));
    }
  } finally { delete globalThis.location; }
});

test('первый заход качает, второй с тем же gen — нет', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.ok(mock.requests.includes('/v2/schedule/isp-1?from=2026-09-28&days=14&marks=1'));
  assert.equal(store.get('window'), '2026-09-28/14');
  assert.equal(repo.saved().gn, 'ИСП-1');

  mock.requests = [];
  mock.clock += HOUR;
  assert.equal((await repo.refresh(false)).kind, 'fresh');
  assert.deepEqual(mock.requests, ['/v2/meta']);
  assert.equal(repo.fetchedAt(), mock.clock);

  // Принудительное обновление загружает расписание даже при прежнем gen.
  mock.requests = [];
  assert.equal((await repo.refresh(true)).kind, 'updated');
  assert.equal(mock.requests.length, 2);
});

test('без сохранённого расписания запрос пар уходит до ответа meta', async () => {
  let resolveMeta;
  const meta = new Promise((resolve) => { resolveMeta = resolve; });
  mock.server = (url) => url === '/v2/meta' ? meta : [200, schedule('isp-1', 'ИСП-1', 'G1')];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });

  const pending = repo.refresh(false);
  try {
    assert.equal(mock.requests.length, 2);
    assert.equal(mock.requests[0], '/v2/meta');
    assert.match(mock.requests[1], /^\/v2\/schedule\/isp-1\?/);
  } finally {
    resolveMeta([200, { gen: 'G1', status: 'ok' }]);
    assert.equal((await pending).kind, 'updated');
  }
});

test('при первом открытии свой ответ виден до meta и сохраняется при перегрузке', async () => {
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  mock.server = (url) => url.endsWith('/meta') ? slow : [200, schedule('isp-1', 'ИСП-1', 'G1')];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  let shown = 0;
  const pending = repo.refresh(false, () => { shown++; });
  try {
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(shown, 1);
    assert.equal(repo.saved().g, 'isp-1');
    assert.equal(repo.isRefreshing(), true);
  } finally {
    release([429, {}]);
    assert.equal((await pending).kind, 'updated');
  }
  assert.equal(mock.requests.length, 2);
  assert.equal(repo.serverBroken(), false);
});

test('свои пары видны, пока ответ соседней группы задерживается', async () => {
  let resolveExtra;
  const extra = new Promise((resolve) => { resolveExtra = resolve; });
  mock.server = (url) => url.startsWith('/v2/schedule/isp-2?') ? extra
    : healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]])(url);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);

  let drawn;
  const firstRender = new Promise((resolve) => { drawn = resolve; });
  const pending = repo.refresh(false, drawn);
  await Promise.race([firstRender, pending]);
  try {
    assert.equal(repo.isRefreshing(), true);
    assert.deepEqual(repo.shown().days[0].l.map((lesson) => lesson.s), ['Физика']);
    assert.equal(store.get('window'), null);
  } finally {
    resolveExtra([200, schedule('isp-2', 'ИСП-2', 'G1', {
      days: [{ d: '2026-09-28', l: [{ n: 2, s: 'Алгоритмы' }] }],
    })]);
    assert.equal((await pending).kind, 'updated');
  }
  assert.deepEqual(repo.shown().days[0].l.map((lesson) => lesson.s), ['Физика', 'Алгоритмы']);
  assert.equal(store.get('window'), '2026-09-28/14');
});

test('смена графика — перезапрос при том же gen', async () => {
  let calendar = '2026-09-28T00:00:00Z';
  let mark;
  mock.server = (url) => url === '/v2/meta'
    ? [200, { gen: 'G1', status: 'ok', calendar }]
    : [200, schedule('isp-1', 'ИСП-1', 'G1', { days: [{ d: '2026-09-28', l: [], st: mark }] })];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.equal((await repo.refresh(false)).kind, 'fresh');
  calendar = '2026-09-28T01:00:00Z';
  mark = 'practice';
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.equal(repo.saved().days[0].st, 'practice');
  assert.equal((await repo.refresh(false)).kind, 'fresh');
});

test('новая неделя — перезапрос при том же gen', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1', {
    days: [{ d: '2026-09-28', l: [] }, { d: '2026-10-05', l: [] }],
  })]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(false);
  mock.clock += 7 * 24 * HOUR;
  mock.requests = [];
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.ok(mock.requests.includes('/v2/schedule/isp-1?from=2026-10-05&days=14&marks=1'));
});

test('предмет из прежнего окна остаётся в каталоге после обновления', async () => {
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1', {
    days: [{ d: '2026-09-28', l: [{ n: 1, s: 'Экономика ЗАЧЕТ', sn: 'экон. (зачёт)' }] }],
  })]]]);
  assert.equal((await repo.refresh(false)).kind, 'updated');
  mock.clock += 7 * 24 * HOUR;
  mock.server = healthy('G2', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G2', {
    cov: ['2026-10-05', '2026-10-10'], days: [{ d: '2026-10-05', l: [{ n: 1, s: 'Физика' }] }],
  })]]]);
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.equal(repo.saved().days[0].l[0].s, 'Физика');
  assert.deepEqual(store.get('subjectCatalogBySource'), {
    'group:isp-1': { 'Экономика ЗАЧЕТ': 'экон.', Физика: null },
  });
  assert.equal(repo.subjectCatalog().rows.find(row => row.s === 'Экономика').source, 'group:isp-1');
});

test('переименование группы — выбор переписывается', async () => {
  mock.server = healthy('G2', [['/v2/schedule/old?', [200, schedule('new', 'Новое имя', 'G2')]]]);
  repo.selectGroup({ id: 'old', name: 'Старое имя' });
  await repo.refresh(true);
  assert.deepEqual(store.get('group'), { id: 'new', name: 'Новое имя' });
});

test('другие группы: отдельно от своей, без ответа — прежний снимок, пропажа через час', async () => {
  const theirs = schedule('isp-2', 'ИСП-2', 'G1', { days: [{ d: '2026-09-28', l: [{ n: 2, s: 'Химия', r: '5' }] }] });
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-2?', [200, theirs]],
  ]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(true);
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }, { id: 'isp-1', name: 'ИСП-1' }, { id: 'isp-2', name: 'ИСП-2' }]);
  assert.deepEqual(repo.extras(), [{ id: 'isp-2', name: 'ИСП-2' }], 'своя и повтор — не добавляются');
  // Для новой группы без снимка нужен запрос даже при прежнем gen.
  mock.requests = [];
  await repo.refresh(false);
  assert.ok(mock.requests.some((u) => u.indexOf('/v2/schedule/isp-2?') === 0));
  // Расписания объединяются только для показа. Сохранённый снимок содержит только свои пары.
  assert.equal(repo.saved().days[0].l.length, 1);
  assert.deepEqual(repo.shown().days[0].l.map((l) => l.slots), [[0], [1]]);

  // После первого ответа 404 для другой группы её прежние пары остаются на экране.
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  await repo.refresh(true);
  assert.equal(repo.shown().days[0].l.length, 2);
  assert.equal(repo.extras()[0].gone, undefined);

  // Повторный ответ 404 через час скрывает пары группы, но сохраняет её в списке.
  mock.clock += HOUR;
  await repo.refresh(true);
  assert.equal(repo.extras()[0].gone, true);
  assert.equal(repo.shown().days[0].l.length, 1);
  assert.deepEqual(repo.shown().groupNames, ['ИСП-1', 'ИСП-2']);

  // После успешного ответа пометка gone снимается.
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-2?', [200, theirs]],
  ]);
  await repo.refresh(true);
  assert.deepEqual(repo.extras(), [{ id: 'isp-2', name: 'ИСП-2' }]);

  // При удалении группы удаляется и её снимок.
  repo.removeExtra('isp-2');
  assert.deepEqual(repo.extras(), []);
  assert.equal(store.get('extraSchedules'), null);
  assert.equal(repo.shown().days[0].l.length, 1);
});

test('не больше шести групп вместе со своей; новая своя уходит из остальных', () => {
  repo.selectGroup({ id: 'g0', name: 'Г/0' });
  repo.addExtras([1, 2, 3, 4, 5, 6, 7].map((i) => ({ id: 'g' + i, name: 'Г/' + i })));
  assert.deepEqual(repo.extras().map((g) => g.id), ['g1', 'g2', 'g3', 'g4', 'g5']);
  repo.selectGroup({ id: 'g3', name: 'Г/3' });
  assert.deepEqual(repo.extras().map((g) => g.id), ['g1', 'g2', 'g4', 'g5']);
});

test('снимок с соседней подгруппой до веб-0.2.0 переводится один раз', () => {
  store.set('role', 'student');
  store.set('group', { id: 'isp-1', name: 'ИСП-1' });
  store.set('second', { id: 'isp-2', name: 'ИСП-2' });
  store.set('secondGone', { since: 5, confirmed: false });
  store.set('schedule', schedule('isp-1', 'ИСП-1', 'G1', { days: [{ d: '2026-09-28', l: [
    { n: 1, s: 'Физика', r: '101' },
    { n: 2, s: 'Химия', r: '5', gr: 'ИСП-2' },
  ] }] }));
  store.set('partial', false);
  repo.migrateGroups();
  assert.deepEqual(repo.extras(), [{ id: 'isp-2', name: 'ИСП-2', gone: false, goneSince: 5 }]);
  assert.equal(repo.saved().days[0].l.length, 1);
  assert.equal(store.get('second'), null);
  assert.equal(store.get('partial'), null);
  // Повторная миграция сохраняет добавленные группы.
  repo.addExtras([{ id: 'isp-3', name: 'ИСП-3' }]);
  repo.migrateGroups();
  assert.equal(repo.extras().length, 2);
});

test('своя группа, выбранная соседкой в прежней версии, в остальные не переносится', () => {
  store.set('role', 'student');
  store.set('group', { id: 'isp-1', name: 'ИСП-1' });
  store.set('second', { id: 'isp-1', name: 'ИСП-1' });
  repo.migrateGroups();
  assert.deepEqual(repo.extras(), []);
  assert.equal(store.get('second'), null);
});

test('смена группы стирает прежнее расписание, повторный выбор — нет', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(true);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  assert.ok(repo.saved());
  repo.selectGroup({ id: 'isp-9', name: 'ИСП-9' });
  assert.equal(repo.saved(), null);
  assert.equal(repo.fetchedAt(), 0);
});

test('поле не того типа не ломает страницу: приводится при записи и при чтении', async () => {
  const odd = schedule('isp-1', 'ИСП-1', 'G1', {
    bells: { 1: '09:00' },
    days: [null, { d: '2026-09-28', l: [{ n: 1, s: 'Физика', r: 101, t: 'Сильверхенд' }, { s: 'без номера' }] }],
  });
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, odd]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  assert.equal((await repo.refresh(true)).kind, 'updated');
  const saved = repo.saved();
  assert.deepEqual(saved.days, [{ d: '2026-09-28', l: [{ n: 1, s: 'Физика', r: '101' }] }]);
  assert.deepEqual(saved.bells, {});
  // При чтении повреждённый снимок удаляется из хранилища.
  store.set('schedule', { days: 'мусор' });
  assert.equal(repo.saved(), null);
  assert.equal(store.get('schedule'), null);
  // Некорректный ответ не должен заменять сохранённое расписание.
  store.set('schedule', odd);
  mock.server = healthy('G2', [['/v2/schedule/isp-1?', [200, { error: 'странное' }]]]);
  assert.equal((await repo.refresh(true)).kind, 'failed');
  assert.equal(repo.saved().gn, 'ИСП-1');
});

test('закреплённые преподаватели — за исправленным именем, без повторов; группы не спрашиваются', async () => {
  store.set('pinnedTeachers', ['old', 'new']);
  store.set('pinnedGroups', ['gone']);
  mock.server = healthy('G1', [['/v2/teacher/old?', [200, schedule('new', 'Новое', 'G1')]]]);
  await repo.followRenamedPins([{ id: 'new', name: 'Новое' }]);
  assert.deepEqual(repo.pinned('teachers'), ['new']);
  assert.deepEqual(repo.pinned('groups'), ['gone'], 'группа осталась закреплённой — вернётся, будет видна');
  repo.togglePin('teachers', 'new');
  assert.deepEqual(repo.pinned('teachers'), []);
});

test('другая группа, не пришедшая с новым gen, перезапрашивается; без сегодняшнего дня — нет', async () => {
  // Актуальность снимка группы определяется по gen независимо от наличия пар сегодня.
  const practice = schedule('isp-2', 'ИСП-2', 'G1', { days: [] });
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-2?', [200, practice]],
  ]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);
  assert.equal((await repo.refresh(true)).kind, 'updated');
  mock.requests = [];
  mock.clock += HOUR;
  assert.equal((await repo.refresh(false)).kind, 'fresh', 'группа на практике — не качается заново');
  assert.deepEqual(mock.requests, ['/v2/meta']);

  // После ошибки 429 нужен повторный запрос расписания группы даже при том же gen.
  mock.server = healthy('G2', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G2')]],
    ['/v2/schedule/isp-2?', [429, { error: 'занят' }]],
  ]);
  const partial = await repo.refresh(false);
  assert.deepEqual(partial, { kind: 'partial', missed: ['ИСП-2'], fresh: [] });
  mock.server = healthy('G2', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G2')]],
    ['/v2/schedule/isp-2?', [200, schedule('isp-2', 'ИСП-2', 'G2')]],
  ]);
  mock.requests = [];
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.ok(mock.requests.some((u) => u.indexOf('/v2/schedule/isp-2?') === 0));
});

test('«Убрать» посреди обновления не выбрасывает своё; роль посреди 404 не стирает группы', async () => {
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-2?', [200, schedule('isp-2', 'ИСП-2', 'G1')]],
  ]);
  const realFetch = globalThis.fetch;
  globalThis.fetch = (url) => (url === '/v2/meta' ? realFetch(url) : slow.then(() => realFetch(url)));
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }, { id: 'isp-3', name: 'ИСП-3' }]);
  const pending = repo.refresh(true);
  await new Promise((r) => setTimeout(r, 0));
  repo.removeExtra('isp-3');
  release();
  await pending;
  globalThis.fetch = realFetch;
  assert.equal(repo.saved().gn, 'ИСП-1');
  assert.deepEqual(repo.extras().map((g) => g.id), ['isp-2']);

  // Ответ 404 для другой группы пришёл уже после переключения на роль преподавателя.
  let release2;
  const slow2 = new Promise((resolve) => { release2 = resolve; });
  mock.server = healthy('G2', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G2')]]]);
  globalThis.fetch = (url) => (url === '/v2/meta' ? realFetch(url) : slow2.then(() => realFetch(url)));
  const second = repo.refresh(true);
  await new Promise((r) => setTimeout(r, 0));
  store.set('role', 'teacher');
  release2();
  await second;
  globalThis.fetch = realFetch;
  store.set('role', 'student');
  assert.deepEqual(repo.extras().map((g) => g.id), ['isp-2']);
});

test('принудительное при идущем принудительном встаёт следом', async () => {
  // Если сразу после смены группы добавить ещё одну, нужны оба обновления.
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-9?', [200, schedule('isp-9', 'ИСП-9', 'G1')]],
  ]);
  const realFetch = globalThis.fetch;
  let first = true;
  globalThis.fetch = (url) => {
    if (url !== '/v2/meta' && first) { first = false; return slow.then(() => realFetch(url)); }
    return realFetch(url);
  };
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  const a = repo.refresh(true);
  await new Promise((r) => setTimeout(r, 0));
  repo.selectGroup({ id: 'isp-9', name: 'ИСП-9' });
  const b = repo.refresh(true);
  release();
  await a;
  assert.equal((await b).kind, 'updated');
  globalThis.fetch = realFetch;
  assert.equal(repo.saved().gn, 'ИСП-9');
});

test('расписание, сохранённое прежней версией, перезапрашивается один раз', async () => {
  store.remove('format');
  const meta = { gen: 'G1', status: 'ok' };
  mock.server = (url) => url === '/v2/meta' ? [200, meta] : [200, schedule('isp-1', 'ИСП-1', 'G1')];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(false);
  // Снимок старой версии с теми же датами и gen, но без метки формата.
  store.remove('format');
  mock.requests = [];
  await repo.refresh(false);
  assert.ok(mock.requests.some((url) => url.startsWith('/v2/schedule')));
  mock.requests = [];
  await repo.refresh(false);
  assert.ok(!mock.requests.some((url) => url.startsWith('/v2/schedule')));
});

test('другая группа, не ответившая при переводе формата, приносится следующим заходом', async () => {
  store.remove('format');
  let theirs = 'down';
  mock.server = (url) => {
    if (url === '/v2/meta') return [200, { gen: 'G1', status: 'ok' }];
    if (url.startsWith('/v2/schedule/isp-1?')) return [200, schedule('isp-1', 'ИСП-1', 'G1')];
    return theirs;
  };
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  theirs = [200, schedule('isp-2', 'ИСП-2', 'G1')];
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);
  await repo.refresh(false);
  // В обоих снимках старой версии тот же gen и нет метки формата.
  store.remove('format');
  theirs = 'down';
  await repo.refresh(false);
  theirs = [200, schedule('isp-2', 'ИСП-2', 'G1', { days: [{ d: '2026-09-28', l: [], un: 'missing' }] })];
  mock.requests = [];
  await repo.refresh(false);
  assert.ok(mock.requests.some((url) => url.startsWith('/v2/schedule/isp-2?')));
  assert.equal(store.get('extraSchedules')['isp-2'].days[0].un, 'missing');
});

test('разобранное расписание запоминается до новой записи в хранилище', () => {
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  store.set('schedule', schedule('isp-1', 'ИСП-1', 'G1'));
  const first = repo.saved();
  assert.equal(repo.saved(), first);
  assert.equal(repo.shown(), repo.shown());
  store.set('schedule', schedule('isp-1', 'ИСП-1', 'G2'));
  assert.notEqual(repo.saved(), first);
  assert.equal(repo.saved().gen, 'G2');
  store.set('extras', [{ id: 'isp-2', name: 'ИСП-2' }]);
  store.set('extraSchedules', { 'isp-2': schedule('isp-2', 'ИСП-2', 'G2') });
  assert.deepEqual(repo.shown().groupNames, ['ИСП-1', 'ИСП-2']);
});

test('неполный ответ каталога сохраняет прежний список, корректный пустой обновляет его', async () => {
  for (const [key, refresh] of [['groups', repo.freshGroups], ['teachers', repo.freshTeachers]]) {
    const saved = [{ id: 'group', name: 'Рисунок' }];
    store.set(key, saved);
    for (const bad of [{}, { [key]: {} }, { [key]: [null] }]) {
      mock.server = () => [200, bad];
      assert.deepEqual(await refresh(), {});
      assert.deepEqual(store.get(key), saved);
    }
    mock.server = () => [200, { [key]: [] }];
    assert.deepEqual(await refresh(), { list: [] });
    assert.deepEqual(store.get(key), []);
  }
});

test('записи с ошибками в сохранённом каталоге не ломают поиск и закрепление', () => {
  const group = { id: 'isp-1', name: 'ИСП-1' };
  store.set('groups', [null, group, { name: 7 }]);
  store.set('teachers', {});
  store.set('pinnedGroups', {});
  assert.deepEqual(repo.cachedGroups(), [group]);
  assert.deepEqual(repo.cachedTeachers(), []);
  repo.togglePin('groups', group.id);
  assert.deepEqual(repo.pinned('groups'), [group.id]);
});
