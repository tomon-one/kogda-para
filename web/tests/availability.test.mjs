import test from 'node:test';
import assert from 'node:assert/strict';
import { setImmediate as flush, setTimeout as wait } from 'node:timers/promises';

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
  // Подсказка действует один раз. Для следующей группы час отсчитывается заново.
  repo.selectGroup({ id: 'other', name: 'Другая' });
  assert.equal((await repo.refresh(true)).kind, 'failed');
});

test('подсказка уведомления снимается ответом своего и новым выбором', async () => {
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.expectGone('group:isp-1');
  // К моменту открытия уведомления опечатку исправили, группа снова доступна.
  assert.equal((await repo.refresh(true)).kind, 'updated');
  // Через пять часов группа снова пропала. Начинается новый час ожидания.
  mock.clock += 5 * HOUR;
  mock.server = healthy('G1', []);
  assert.equal((await repo.refresh(true)).kind, 'failed');
  assert.equal(repo.gone(), false);
  // До отправки запроса группа сменилась. Подсказка относится к прежней группе.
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
  // Успешный ответ восстанавливает статус ok.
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
  // После двух суток без проверок первый сбой может быть локальным.
  // При повторном сбое через минуту срок недоступности считаем от последнего ответа.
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
  // Лимит nginx уже достигнут на запросе meta. Запросы групп только увеличат нагрузку.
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
  // У новой группы нет сохранённых пар, поэтому при 429 она попадает и в fresh.
  mock.server = healthy('G1', [
    ['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]],
    ['/v2/schedule/isp-2?', [429, { error: 'занят' }]],
  ]);
  repo.selectGroup({ id: 'isp-1', name: 'ИСП-1' });
  repo.addExtras([{ id: 'isp-2', name: 'ИСП-2' }]);
  assert.deepEqual(await repo.refresh(true), { kind: 'partial', missed: ['ИСП-2'], fresh: ['ИСП-2'] });

  // Первый ответ 404 ещё не подтверждает исчезновение группы.
  mock.server = healthy('G1', [['/v2/schedule/isp-1?', [200, schedule('isp-1', 'ИСП-1', 'G1')]]]);
  assert.equal((await repo.refresh(true)).kind, 'updated');
});

test('неудача вечером и утром через ночь — не «не отвечает»', async () => {
  // После трёх часов без проверок начинается новая серия ошибок.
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
  // Статус refresh=stale указывает на сбой обновления всей таблицы.
  meta.refresh = 'stale';
  await repo.refresh(true);
  assert.equal(repo.serverBroken(), true);
  assert.equal(repo.serverState().since, '2026-09-28T01:00:00Z');
});

// Проверяем состояние открытого раздела до отрисовки кадра.
globalThis.window = { addEventListener() {}, requestAnimationFrame: () => 1 };
globalThis.document = { getElementById: () => null };
const { app, state } = await import('../assets/js/state.js');
const data = await import('../assets/js/data.js');

test('заполненные списки после обрыва: просроченные обновляются сами, свежие — по кнопке', async () => {
  app.route = { screen: 'main', kind: 'teachers' };
  let row = { id: 'a', name: 'А' };
  const lists = () => [200, { groups: [row], teachers: [row] }];
  mock.server = lists;
  data.loadLists(false);
  await flush();
  mock.clock += 13 * HOUR;
  mock.server = () => 'down';
  data.loadLists(false);
  await flush();
  assert.equal(state.teachers[0].id, 'a');
  row = { id: 'b', name: 'Б' };
  mock.server = lists;
  mock.requests = [];
  data.refreshOpenSection(false);
  await flush();
  assert.equal(state.teachers[0].id, 'b');
  data.refreshOpenSection(false);
  assert.deepEqual(mock.requests, ['/v2/groups', '/v2/teachers']);
  row = { id: 'c', name: 'В' };
  data.refreshOpenSection(true);
  await flush();
  assert.equal(state.groups[0].id, 'c');
});

test('сеть вернулась до ошибки запроса: один повтор для карточки и списков, закрытую не трогаем', async () => {
  app.route = { screen: 'main', kind: 'teachers', id: 't' };
  mock.server = () => 'down';
  data.loadLists(false);
  data.loadOther('teachers', 't');
  data.refreshOpenSection(false);
  data.refreshOpenSection(false);
  mock.server = url => url.startsWith('/v2/teacher/') ? [200, schedule('t', 'Вектор', 'G1')]
    : [200, { groups: [{ id: 'g', name: 'Г' }], teachers: [{ id: 't', name: 'Вектор' }] }];
  await flush();
  assert.equal(state.other.schedule.gen, 'G1');
  assert.equal(state.teachers[0].id, 't');
  assert.equal(mock.requests.length, 6);
  mock.requests = [];
  mock.server = () => 'down';
  data.loadOther('teachers', 't', true);
  data.refreshOpenSection(false);
  app.route = { screen: 'main' };
  await flush();
  assert.equal(mock.requests.length, 1);
});

test('после смены сети повтор чужого расписания тоже сорвался — остаётся прежнее без третьей попытки', async () => {
  app.route = { screen: 'main', kind: 'groups', id: 'g' };
  mock.server = () => [200, schedule('g', 'Г', 'G1')];
  data.loadOther('groups', 'g');
  await flush();
  mock.server = url => url.startsWith('/v2/schedule/') ? 'down' : [200, { groups: [], teachers: [] }];
  data.loadOther('groups', 'g', true);
  data.refreshOpenSection(false);
  await flush();
  assert.equal(state.other.schedule.gen, 'G1');
  assert.equal(state.other.failed, true);
  assert.equal(mock.requests.filter(url => url.startsWith('/v2/schedule/')).length, 3);
});

test('аудитории: после смены сети повторяем обрыв только для открытого дня', async () => {
  app.route = { screen: 'main', kind: 'rooms' };
  const date = '2026-09-28';
  for (const change of [true, false]) {
    mock.requests = [];
    mock.server = () => 'down';
    state.roomsUi = { date };
    data.loadRooms(date, false);
    data.refreshOpenSection(false);
    if (change) state.roomsUi.date = '2026-09-29';
    mock.server = () => [200, { date, buildings: [] }];
    await flush();
    await wait(0);
    assert.equal(mock.requests.length, change ? 1 : 2);
    mock.clock += HOUR;
  }
  assert.equal(state.rooms[date].date, date);
});
