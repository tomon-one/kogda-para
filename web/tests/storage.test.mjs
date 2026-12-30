import test from 'node:test';
import assert from 'node:assert/strict';

// Хранилище общее для вкладок. Запись запрещена уже при загрузке модуля.
const records = new Map();
let full = true;
const storage = {
  getItem: key => records.get(key) ?? null,
  setItem(key, text) {
    if (full) throw new DOMException('Full', 'QuotaExceededError');
    records.set(key, text);
  },
  removeItem: key => records.delete(key),
};
Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true });
const store = await import('../assets/js/store.js');
const repo = await import('../assets/js/repo.js');
const { healthy, mock, schedule } = await import('./mock-api.mjs');
const a = { id: 'a', name: 'А' };
const b = { id: 'b', name: 'Б' };
const saved = schedule('a', 'А', 'G1');
test.beforeEach(() => { full = false; });

test('при полной квоте после запуска и без сети доступны прежний выбор и пары', async () => {
  records.set('wc:group', JSON.stringify(a));
  records.set('wc:schedule', JSON.stringify(saved));
  full = true;
  mock.server = () => 'down';
  assert.deepEqual(repo.chosen(), a);
  assert.equal((await repo.refresh(false)).kind, 'failed');
  assert.equal(repo.shown().g, 'a');
  assert.equal(repo.shown().days[0].l[0].r, '101');
  assert.ok(records.has('wc:schedule'));
});

test('новая запись другой вкладки заменяет оставшийся в памяти снимок', () => {
  repo.selectGroup(a);
  full = true;
  store.set('schedule', saved);
  assert.equal(repo.shown().gen, 'G1');
  assert.equal(records.has('wc:schedule'), false);
  records.set('wc:schedule', JSON.stringify(schedule('a', 'А', 'G2')));
  assert.equal(repo.shown().gen, 'G2');
  records.set('wc:group', JSON.stringify(b));
  records.set('wc:schedule', JSON.stringify(schedule('b', 'Б', 'G2')));
  assert.equal(repo.saved().g, 'b');
  assert.equal(repo.shown().g, 'b');
});

test('если запретили также удаление, прежние данные не вытесняют выбор из памяти', t => {
  store.set('group', a);
  full = true;
  t.mock.method(storage, 'removeItem', () => { throw new DOMException('Denied', 'SecurityError'); });
  store.set('group', b);
  assert.deepEqual(repo.chosen(), b);
  const read = t.mock.method(storage, 'getItem', () => { throw new DOMException('Denied', 'SecurityError'); });
  assert.deepEqual(repo.chosen(), b);
  read.mock.restore();
  store.remove('group');
  assert.equal(repo.chosen(), null);
});

test('смена id или роли скрывает прежние пары даже до записи нового снимка', async () => {
  repo.selectGroup(a);
  store.set('schedule', saved);
  assert.equal(repo.shown().g, 'a');
  store.set('group', b);
  assert.equal(repo.saved(), null);
  assert.equal(repo.shown(), null);
  store.set('teacher', a);
  store.set('role', 'teacher');
  assert.equal(repo.shown(), null);
  mock.server = healthy('G1', [['/v2/teacher/a?', [200, schedule('a', 'А', 'G1', { kind: 'teacher' })]]]);
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.equal(repo.shown().kind, 'teacher');
  store.set('role', 'student');
  store.set('group', a);
  assert.equal(repo.shown(), null);
  store.set('extraSchedules', { b: saved, a: store.get('schedule') });
  assert.equal(repo.extraSchedule('b'), null);
  assert.equal(repo.extraSchedule('a'), null);
});

test('свежая отметка gen не делает старый снимок актуальным', async () => {
  repo.selectGroup(a);
  mock.server = healthy('G2', [['/v2/schedule/a?', [200, schedule('a', 'А', 'G2')]]]);
  await repo.refresh(false);
  store.set('schedule', saved);
  assert.equal((await repo.refresh(false)).kind, 'updated');
  assert.equal(repo.saved().gen, 'G2');
});

test('повреждённый список занятий не подменяет исправный и не означает выходной', async () => {
  repo.selectGroup(a);
  const damaged = schedule('a', 'А', 'G1', { days: [{ d: '2026-09-28', l: {} }] });
  mock.server = healthy('G1', [['/v2/schedule/a?', [200, saved]]]);
  await repo.refresh(false);
  store.set('schedule', damaged);
  assert.equal(repo.shown(), null);
  assert.equal((await repo.refresh(false)).kind, 'updated');
  mock.server = healthy('G1', [['/v2/schedule/a?', [200, damaged]]]);
  assert.equal((await repo.refresh(true)).kind, 'failed');
  assert.equal(repo.shown().days[0].l[0].s, 'Физика');
});

test('сигнал перерисовки от другой вкладки ограничен своим каналом и расписанием', () => {
  const changed = key => store.scheduleChanged({ storageArea: storage, key });
  for (const key of [null, 'wc:role', 'wc:group', 'wc:teacher', 'wc:schedule', 'wc:extras', 'wc:extraSchedules']) {
    assert.equal(changed(key), true);
  }
  assert.equal(changed('wct:schedule'), false);
  assert.equal(changed('wc:lastOk'), false);
  assert.equal(store.scheduleChanged({ storageArea: {}, key: 'wc:schedule' }), false);
});
