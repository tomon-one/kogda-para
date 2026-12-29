import test from 'node:test';
import assert from 'node:assert/strict';

import * as repo from '../assets/js/repo.js';
import * as store from '../assets/js/store.js';
import { HOUR, MONDAY_NOON, healthy, mock, reset, schedule } from './mock-api.mjs';

test('404 — пропажа только повтором через час и при здоровом сервере', async () => {
  mock.server = healthy('G1', []);
  repo.selectGroup({ id: 'old', name: 'Старая' });
  let result = await repo.refresh(true);
  assert.equal(result.kind, 'failed');
  assert.equal(repo.gone(), false);
  mock.clock += 59 * 60 * 1000;
  assert.equal((await repo.refresh(true)).kind, 'failed');
  mock.clock += 60 * 1000;
  assert.equal((await repo.refresh(true)).kind, 'gone');
  assert.equal(repo.gone(), true);
  // Новый выбор снимает отметку.
  repo.selectGroup({ id: 'new', name: 'Новая' });
  assert.equal(repo.gone(), false);
});

test('после первого 404 прежний gen не мешает подтвердить пропажу через час', async () => {
  const own = ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]];
  const extra = ['/v2/schedule/isp-2?', [200, schedule('isp-2', 'ИСП-2', 'G1')]];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);
  mock.server = healthy('G1', [own, extra]);
  await repo.refresh(false);
  mock.server = healthy('G1', [own]);
  await repo.refresh(true);
  mock.clock += HOUR;
  await repo.refresh(false);
  assert.equal(repo.extras()[0].gone, true);
  mock.server = healthy('G1', []);
  await repo.refresh(true);
  mock.clock += HOUR;
  assert.equal((await repo.refresh(false)).kind, 'gone');
});

test('по уведомлению «выберите заново» пропажа — с первого 404, служба уже ждала час', async () => {
  mock.server = healthy('G1', []);
  repo.selectGroup({ id: 'old', name: 'Старая' });
  repo.expectGone('group:old');
  assert.equal((await repo.refresh(true)).kind, 'gone');
  assert.equal(repo.gone(), true);
  // Подсказка — один раз: следующая группа снова ждёт час.
  repo.selectGroup({ id: 'other', name: 'Другая' });
  assert.equal((await repo.refresh(true)).kind, 'failed');
});

test('подсказка уведомления снимается ответом своего и новым выбором', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.expectGone('group:isp-1');
  // Опечатку исправили, пока уведомление висело: группа ответила.
  assert.equal((await repo.refresh(true)).kind, 'updated');
  // Новая короткая пропажа через пять часов — снова час ожидания.
  mock.clock += 5 * HOUR;
  mock.server = healthy('G1', []);
  assert.equal((await repo.refresh(true)).kind, 'failed');
  assert.equal(repo.gone(), false);
  // Нажали, но выбрали заново ещё до запроса — новой группе подсказка не достаётся.
  reset();
  mock.server = healthy('G1', []);
  repo.selectGroup({ id: 'old', name: 'Старая' });
  repo.expectGone('group:old');
  repo.selectGroup({ id: 'new', name: 'Новая' });
  assert.equal((await repo.refresh(true)).kind, 'failed');
});

test('запоздалое уведомление и уведомление без выбора не подтверждают 404 новой группы', async () => {
  mock.server = healthy('G1', []);
  repo.selectGroup({ id: 'new', name: 'Новая' });
  repo.expectGone('group:old');
  assert.equal((await repo.refresh(true)).kind, 'failed');
  repo.expectGone();
  assert.equal((await repo.refresh(true)).kind, 'failed');
  assert.equal(repo.gone(), false);
});

test('сервер молчит — сбой через полчаса цепочки', async () => {
  mock.server = () => 'down';
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(false);
  assert.equal(repo.serverBroken(), false);
  mock.clock += 29 * 60 * 1000;
  await repo.refresh(false);
  assert.equal(repo.serverBroken(), false);
  mock.clock += 60 * 1000;
  await repo.refresh(false);
  assert.equal(repo.serverState().status, 'unreachable');
  assert.equal(repo.serverState().since, new Date(MONDAY_NOON).toISOString());
  // Ответил — снова ok.
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  await repo.refresh(false);
  assert.equal(repo.serverBroken(), false);
  assert.equal(repo.serverState().src_url, 'https://sheet#gid=1');
});

test('404 прежнего выбора не помечает новую группу пропавшей', async () => {
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  mock.server = (url) => url === '/v2/meta' ? [200, { gen: 'G1', status: 'ok' }] : [404, { error: 'нет' }];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (url) => (url === '/v2/meta' ? realFetch(url) : slow.then(() => realFetch(url)));
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  const pending = repo.refresh(true);
  await new Promise((r) => setTimeout(r, 0));
  repo.selectGroup({ id: 'isp-9', name: 'ИСП-9' });
  release();
  await pending;
  globalThis.fetch = realFetch;
  assert.equal(repo.goneSuspected(), false);
});

test('ответ на прежний выбор не записывается', async () => {
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  mock.server = (url) => url === '/v2/meta' ? [200, { gen: 'G1', status: 'ok' }] : [200, schedule('isp-1', 'ИСП-1', 'G1')];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (url) => (url === '/v2/meta' ? realFetch(url) : slow.then(() => realFetch(url)));
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  const pending = repo.refresh(true);
  await new Promise((r) => setTimeout(r, 0));
  repo.selectGroup({ id: 'isp-9', name: 'ИСП-9' });
  release();
  await pending;
  globalThis.fetch = realFetch;
  assert.equal(repo.saved(), null);
});

test('404 при сбое сервера — не пропажа: опечатку в таблице не путать с переименованием', async () => {
  mock.server = (url) => url === '/v2/meta' ? [200, { gen: 'G1', status: 'stale', since: '2026-09-28T01:00:00Z' }] : [404, {}];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(true);
  mock.clock += 2 * HOUR;
  assert.equal((await repo.refresh(true)).kind, 'failed');
  assert.equal(repo.gone(), false);
});

test('чужое расписание: 404 — «нет в таблице», а не «нет связи»', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-2?', [200, schedule('isp-2', 'ИСП-2', 'G1')]]]);
  assert.equal((await repo.otherSchedule('groups', 'nope')).notFound, true);
  assert.equal((await repo.otherSchedule('groups', 'isp-2')).schedule.gn, 'ИСП-2');
  mock.server = () => 'down';
  assert.deepEqual(await repo.otherSchedule('groups', 'isp-2'), {});
});

test('редкие заходы: сбой — от последнего ответа сервера, а не от цепочки неудач', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(true);
  const answered = mock.clock;
  // Двое суток спустя сервер молчит. Одна неудача — ещё не сбой (своя сеть
  // могла пропасть); повтор через минуту — «не отвечает», с давностью от
  // последнего ответа.
  mock.clock += 48 * HOUR;
  mock.server = () => 'down';
  await repo.refresh(false);
  assert.equal(repo.serverBroken(), false);
  mock.clock += 60 * 1000;
  await repo.refresh(false);
  assert.equal(repo.serverState().status, 'unreachable');
  assert.equal(repo.serverState().since, new Date(answered).toISOString());
});

test('meta сорвался, а расписание пришло — сервер отвечает, «не отвечает» снимается', async () => {
  store.set('server', { status: 'unreachable', since: '2026-09-28T01:00:00Z' });
  mock.server = (url) => url === '/v2/meta' ? 'down' : [200, schedule('isp-1', 'ИСП-1', 'G1')];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  assert.equal((await repo.refresh(true)).kind, 'updated');
  assert.equal(repo.serverBroken(), false);
});

test('сервер занят (429 на meta) — ни своего, ни других групп не просим', async () => {
  // При лимите nginx каждая попытка стоила N+2 запросов.
  mock.server = (url) => (url === '/v2/meta' ? [429, { error: 'занят' }] : [200, schedule('isp-1', 'ИСП-1', 'G1')]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);
  mock.requests = [];
  const result = await repo.refresh(true);
  assert.equal(result.kind, 'failed');
  assert.equal(result.error.status, 429);
  assert.deepEqual(mock.requests, ['/v2/meta']);
});

test('только что добавленная группа не пришла — «её пары придут», первое 404 — не «не обновилась»', async () => {
  // У новой группы прежних пар нет, а неподтверждённое 404
  // гоняло обновление каждую минуту.
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-2?', [429, { error: 'занят' }]],
  ]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);
  assert.deepEqual(await repo.refresh(true), { kind: 'partial', missed: ['ИСП-2'], fresh: ['ИСП-2'] });

  // Группу переименовали: первое 404 — подозрение, заход удачный.
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  assert.equal((await repo.refresh(true)).kind, 'updated');
});

test('неудача вечером и утром через ночь — не «не отвечает»', async () => {
  // Цепочка рвётся после трёх часов без проверок.
  mock.server = () => 'down';
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  store.set('lastOk', mock.clock - 11 * HOUR);
  await repo.refresh(false);
  mock.clock += 10 * HOUR;
  await repo.refresh(false);
  assert.notEqual(repo.serverState().status, repo.STATUS_UNREACHABLE);
  mock.clock += 60 * 1000;
  await repo.refresh(false);
  assert.equal(repo.serverState().status, repo.STATUS_UNREACHABLE);
});

test('непрочитанные дни: прежним версиям stale, сайту — пометка у дня, без плашки сбоя', async () => {
  const meta = { gen: 'G1', status: 'stale', refresh: 'ok', unread: ['2026-09-29'], since: '2026-09-28T01:00:00Z' };
  const body = schedule('isp-1', 'ИСП-1', 'G1', {
    days: [{ d: '2026-09-28', l: [{ n: 1, s: 'Физика', r: '101' }], un: 'kept' }],
  });
  mock.server = (url) => url === '/v2/meta' ? [200, meta] : [200, body];
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  await repo.refresh(true);
  assert.equal(repo.serverBroken(), false);
  assert.equal(repo.serverState().since, undefined);
  assert.equal(repo.saved().days[0].un, 'kept');
  // Само обновление стоит — это сбой, как и был.
  meta.refresh = 'stale';
  await repo.refresh(true);
  assert.equal(repo.serverBroken(), true);
  assert.equal(repo.serverState().since, '2026-09-28T01:00:00Z');
});
