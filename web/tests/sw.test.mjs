// Сервис-воркер сайта: что он показывает по пришедшему уведомлению. Запуск:
// node --test web/tests
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const SOURCE = readFileSync(new URL('../sw.js', import.meta.url), 'utf8');
const SCOPE = 'https://kogda-para-nsk.ru/';

function iso(offset) {
  const d = new Date(Date.now() + offset * 86400000);
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Novosibirsk' }).format(d);
}
const TODAY = iso(0);
const TOMORROW = iso(1);
const YESTERDAY = iso(-1);

test('после отката открытая вкладка остаётся на своей сборке до перезагрузки', async () => {
  const stores = new Map();
  const caches = {
    keys: async () => [...stores.keys()],
    has: async k => stores.has(k),
    delete: async k => stores.delete(k),
    async open(k) {
      if (!stores.has(k)) stores.set(k, new Map());
      const store = stores.get(k);
      return {
        put: async (url, response) => store.set(url, response),
        match: async url => store.get(url)?.clone(),
      };
    },
  };
  async function activate(build, restart = false) {
    const handlers = {};
    const self = {
      registration: { scope: SCOPE },
      clients: { matchAll: async () => [{ id: 'tab' }], claim: async () => {} },
      skipWaiting: async () => {},
      addEventListener(type, fn) { handlers[type] = fn; },
    };
    const fetch = async req => new Response(req.url === SCOPE ? '<meta content="' + build + '">' : build);
    vm.runInNewContext(SOURCE.replace('__BUILD__', build), { self, caches, fetch, Request, Response, URL });
    if (!restart) for (const type of ['install', 'activate']) {
      let done;
      handlers[type]({ waitUntil(p) { done = p; } });
      await done;
    }
    return async clientId => {
      let response;
      handlers.fetch({ clientId, request: new Request(SCOPE + 'assets/js/store.js'), respondWith(p) { response = p; } });
      return (await response).text();
    };
  }
  await activate('A');
  await activate('B');
  await activate('A');
  for (const restart of [false, true]) {
    const read = await activate('C', restart);
    assert.equal(await read('tab'), 'A');
    assert.equal(await read('new'), 'C');
  }
});

/** Воркер с поддельным браузером: уведомления — в списке, окна — в другом. */
function worker(fetch, scope = SCOPE) {
  const shown = [];
  const opened = [];
  const posted = [];
  const handlers = {};
  const self = {
    registration: {
      scope,
      showNotification(title, opts) {
        const n = { title, body: opts.body, tag: opts.tag, data: opts.data, closed: false };
        n.close = () => { n.closed = true; };
        shown.push(n);
        return Promise.resolve();
      },
      getNotifications({ tag }) {
        return Promise.resolve(shown.filter((n) => n.tag === tag && !n.closed));
      },
    },
    clients: {
      matchAll: () => Promise.resolve([]),
      openWindow: (url) => { opened.push(url); return Promise.resolve(); },
    },
    addEventListener(type, fn) { handlers[type] = fn; },
  };
  vm.runInNewContext(SOURCE, { self, URL, Intl, Date, Promise, console, fetch });
  function push(message) {
    let done;
    handlers.push({ data: { json: () => message }, waitUntil(p) { done = p; } });
    return done;
  }
  function click(n) {
    let done;
    handlers.notificationclick({ notification: n, waitUntil(p) { done = p; } });
    return done;
  }
  /** Прошёл ли запрос через воркер: false — он ушёл в сеть мимо кэша. */
  function passesThrough(url) {
    let intercepted = false;
    handlers.fetch({
      request: { method: 'GET', url, mode: 'cors' },
      respondWith() { intercepted = true; },
    });
    return !intercepted;
  }
  return { handlers, registration: self.registration, shown, opened, posted, push, click, passesThrough, live: () => shown.filter((n) => !n.closed) };
}

test('смена подписки уходит на поддомен из обоих воркеров, мимо кэша', async () => {
  for (const scope of [SCOPE, SCOPE + 'tested/']) {
    const calls = [];
    const w = worker((url, init) => calls.push([url, init.method, init.credentials, init.redirect]), scope);
    let done;
    w.handlers.pushsubscriptionchange({
      oldSubscription: { endpoint: 'old' }, newSubscription: { toJSON: () => ({ endpoint: 'new' }) },
      waitUntil(p) { done = p; },
    });
    await done;
    assert.deepEqual(calls, [['https://api.kogda-para-nsk.ru/v2/push/move', 'POST', 'omit', 'error']]);
    assert.ok(w.passesThrough('https://api.kogda-para-nsk.ru/v2/meta'));
  }
});

function changes(lines, who) {
  return { t: 'changes', title: 'Расписание изменилось', who,
    body: lines.map((l) => l[1]).join('\n'), days: lines.map((l) => l[0]) };
}

test('изменения прежней группы не склеиваются с изменениями новой', async () => {
  const w = worker();
  await w.push(changes([[TODAY, 'отменили 1 пару: Физика']], 'group:a'));
  await w.push(changes([[TODAY, 'убрали 2 пару: Химия']], 'group:b'));
  assert.deepEqual(w.live().map((n) => n.body), ['убрали 2 пару: Химия']);
});

test('строки про прошедшие дни не показываются как новость', async () => {
  const w = worker();
  await w.push(changes([[YESTERDAY, 'отменили 1 пару: Физика']], 'group:a'));
  assert.equal(w.live()[0].body, 'Изменения касались прошедших дней.');
});

test('повторное изменение остаётся последним, сводка без даты открывает завтра', async () => {
  const w = worker();
  await w.push(changes([[TODAY, 'вернули'], [TODAY, 'отменили']], 'group:a'));
  await w.push(changes([[TODAY, 'вернули']], 'group:a'));
  assert.equal(w.live()[0].body, 'отменили\nвернули');
  await w.push({ t: 'digest', title: 'Завтра' });
  await w.click(w.live().find(n => n.tag === 'digest'));
  assert.deepEqual(w.opened, [SCOPE + '?day=' + TOMORROW]);
});

test('доставка после полуночи не меняет день сводки', async () => {
  const w = worker();
  await w.push({ t: 'digest', day: TODAY, title: 'Завтра к 1-й паре' });
  const note = w.live()[0];
  assert.equal(note.title, TODAY.slice(8) + '.' + TODAY.slice(5, 7) + ' к 1-й паре');
  await w.click(note);
  assert.deepEqual(w.opened, [SCOPE + '?day=' + TODAY]);
});

test('отмена дожидается напоминания, обе правки попадают в одну сводку', async () => {
  const w = worker();
  await Promise.all([
    w.push({ t: 'lesson', n: 1, subject: 'Химия', who: 'group:a', end: Date.now() + 60000 }),
    w.push(changes([[TODAY, 'отменили 1 пару: Химия']], 'group:a')),
    w.push(changes([[TODAY, 'отменили 2 пару: Физика']], 'group:a')),
  ]);
  assert.deepEqual(w.live().map(n => n.tag), ['changes']);
  assert.equal(w.live()[0].body, 'отменили 1 пару: Химия\nотменили 2 пару: Физика');
});

test('лишние висящие строки уходят с дальнего дня, а не сегодняшние', async () => {
  const w = worker();
  const older = [];
  for (let i = 0; i < 4; i++) older.push([TODAY, 'сегодня ' + i]);
  for (let i = 0; i < 4; i++) older.push([TOMORROW, 'завтра ' + i]);
  await w.push(changes(older, 'group:a'));
  await w.push(changes([[TODAY, 'свежая']], 'group:a'));
  const body = w.live()[0].body.split('\n');
  assert.equal(body.length, 8);
  for (let i = 0; i < 4; i++) assert.ok(body.includes('сегодня ' + i), 'сегодня ' + i);
  assert.ok(body.includes('свежая'));
  assert.equal(body.filter((l) => l.startsWith('завтра')).length, 3);
});

test('напоминание одно: новое закрывает прежнее, кончившееся закрывается любым приходом', async () => {
  const w = worker();
  await w.push({ t: 'lesson', title: '09:00 — Физика', body: 'Каб. 101', end: Date.now() - 1000 });
  await w.push({ t: 'lesson', title: '10:40 — Химия', body: 'Каб. 102', end: Date.now() + 3600000 });
  assert.deepEqual(w.live().map((n) => n.title), ['10:40 — Химия']);
  const ended = worker();
  await ended.push({ t: 'lesson', title: '09:00 — Физика', body: 'Каб. 101', end: Date.now() - 1000 });
  await ended.push(changes([[TODAY, 'отменили 3 пару: Право']], 'group:a'));
  assert.deepEqual(ended.live().map((n) => n.tag), ['changes']);
});

test('напоминание о паре, которую отменили или сменили ссылку, закрывается строкой об изменении', async () => {
  const w = worker();
  await w.push({ t: 'lesson', title: '10:40 — Химия', body: 'Каб. 102', n: 2, end: Date.now() + 3600000 });
  await w.push(changes([[TODAY, 'отменили 3 пару: Право']], 'group:a'));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(w.live().map((n) => n.tag).sort(), ['changes', 'lesson'], 'чужая пара — напоминание висит');
  await w.push(changes([[TODAY, 'отменили 2 пару: Химия']], 'group:a'));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(w.live().map((n) => n.tag), ['changes']);
});

test('запоздалая отмена не снимает напоминание другого получателя при том же предмете и номере', async () => {
  const w = worker();
  const lesson = { t: 'lesson', n: 1, subject: 'Алгебра', who: 'teacher:a', end: Date.now() + 600000 };
  await w.push({ notification: { title: 'Алгебра', data: lesson } });
  const notice = w.live()[0];
  assert.equal(notice.data.who, 'teacher:a');
  await w.push(changes([[TODAY, 'отменили 1 пару: Алгебра']], 'group:a'));
  assert.equal(notice.closed, false);
  await w.push(changes([[TODAY, 'отменили 1 пару: Алгебра']], 'teacher:a'));
  assert.equal(notice.closed, true);
  await w.push({ t: 'digest', who: 'teacher:a', day: TOMORROW });
  assert.equal(w.live().find(n => n.tag === 'digest').data.who, 'teacher:a');
});

test('у старого напоминания без получателя учитывается предмет из отмены', async () => {
  const w = worker();
  await w.push({ t: 'lesson', n: 1, subject: 'Алгебра', end: Date.now() + 600000 });
  const notice = w.live()[0];
  await w.push(changes([[TODAY, 'пн, 11 января: отменили 1 пару: Биология']], 'group:b'));
  assert.equal(notice.closed, false);
  await w.push(changes([[TODAY, 'пн, 11 января: отменили 1 пару: Алгебра']], 'group:a'));
  assert.equal(notice.closed, true);
});

test('запоздавшее напоминание не предлагает войти и не закрывает действующее', async () => {
  const w = worker();
  const now = Date.now();
  await w.push({ t: 'lesson', subject: 'Химия', start: now - 1000, end: now + 60000 });
  await w.push({ t: 'lesson', subject: 'Физика', start: now - 3600000, end: now - 10000,
    join: 'https://example.org/lesson' });
  assert.deepEqual(w.live().map(n => n.title), ['Пара уже идёт — Химия', 'Пара закончилась — Физика']);
  assert.equal(w.live()[1].data.join, undefined);
  await w.push({ t: 'lesson', title: 'Пару отменили — Химия', end: now - 100 });
  assert.equal(w.live().find(n => n.tag === 'lesson').title, 'Пару отменили — Химия');
});

test('обработка push остаётся активной до закрытия напоминания об отмене', async () => {
  const w = worker();
  await w.push({ t: 'lesson', n: 2, end: Date.now() + 3600000, title: 'Химия' });
  const read = w.registration.getNotifications;
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  let delayed = false;
  w.registration.getNotifications = (options) => {
    if (options.tag !== 'lesson' || delayed) return read(options);
    delayed = true;
    return gate.then(() => read(options));
  };
  let finished = false;
  const done = w.push(changes([[TODAY, 'отменили 2 пару: Химия']], 'group:a')).then(() => { finished = true; });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(delayed, true);
  assert.equal(finished, false);
  release();
  await done;
  assert.deepEqual(w.live().map((n) => n.tag), ['changes']);
});

test('датированная строка об удалении ссылки закрывает прежнюю кнопку «Войти»', async () => {
  const w = worker();
  await w.push({ t: 'lesson', title: '10:40 — Химия', body: 'Онлайн', n: 2,
    join: 'https://my.mts-link.ru/example', end: Date.now() + 3600000 });
  await w.push(changes([[TODAY, 'пн, 14 декабря: у 2 пары убрали ссылку']], 'group:a'));
  assert.deepEqual(w.live().map((n) => n.tag), ['changes']);
});

test('напоминание висит, если изменилось не то, что в нём: добавилась группа, правка одной половинки', async () => {
  const w = worker();
  await w.push({ t: 'lesson', title: '10:40 — Химия', body: 'Каб. 102', n: 2, end: Date.now() + 3600000 });
  await w.push(changes([[TODAY, 'добавилась 2 пара (ИСП-924/2): Химия']], 'teacher:a'));
  await w.push(changes([[TODAY, '2 пара (Химия, Сильверхенд Д.) переехала в каб. 5']], 'teacher:a'));
  await w.push(changes([[TODAY, 'убрали 2 пару (ИСП-924/3): Химия']], 'teacher:a'));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(w.live().map((n) => n.tag).sort(), ['changes', 'lesson']);
});

test('отмена группы преподавателя убирает кнопку входа в комнату', async () => {
  const w = worker();
  await w.push({ t: 'lesson', n: 1, subject: 'Химия', who: 'teacher:a', join: 'https://example.invalid/lesson', end: Date.now() + 60000 });
  await w.push(changes([[TODAY, 'отменили 1 пару (ТА-1/1): Химия']], 'teacher:a'));
  assert.deepEqual(w.live().map(n => n.tag), ['changes']);
});

test('отмена первой пары убирает сводку только о ней', async () => {
  const w = worker();
  await w.push({ t: 'digest', who: 'group:a', day: TOMORROW, title: 'Завтра к 2-й паре' });
  await w.push(changes([[TODAY, 'отменили 2 пару: Химия'], [TOMORROW, 'отменили 3 пару: Физика']], 'group:a'));
  assert.ok(w.live().some(n => n.tag === 'digest'));
  await w.push(changes([[TOMORROW, 'отменили 2 пару: Химия']], 'group:a'));
  assert.deepEqual(w.live().map(n => n.tag), ['changes']);
});

test('«изменилось» о прошедших днях закрывается любым приходом', async () => {
  const w = worker();
  w.shown.push({ title: 'Расписание изменилось', tag: 'changes', data: { lines: [['2000-01-01', 'отменили 1 пару: Право']], who: 'group:a' },
    closed: false, close() { this.closed = true; } });
  await w.push({ t: 'lesson', title: '10:40 — Химия', body: 'Каб. 102', n: 2, end: Date.now() + 3600000 });
  assert.deepEqual(w.live().map((n) => n.tag), ['lesson']);
  await w.push({ t: 'other', title: 'Проверка' });
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(w.live().map((n) => n.tag).sort(), ['lesson', 'other']);
});

test('«выберите заново» открывает сайт с подсказкой, что служба уже ждала час', async () => {
  const w = worker();
  await w.push({ t: 'gone', title: 'Группы больше нет в таблице', body: 'Откройте сайт…', who: 'group:a' });
  await w.click(w.live()[0]);
  assert.deepEqual(w.opened, [SCOPE + '?gone=1&who=group%3Aa']);
  const other = worker();
  await other.push({ t: 'hello', title: 'Уведомления включены', body: '' });
  await other.click(other.live()[0]);
  assert.deepEqual(other.opened, [SCOPE]);
});

test('пропажа добавленной группы открывает расписание без отметки о пропаже основной', async () => {
  const w = worker();
  const title = 'Группы ИСП-924/2 сейчас нет в таблице';
  await w.push({ notification: { title, data: { t: 'extras-gone' } } });
  assert.equal(w.live()[0].title, title);
  assert.equal(w.live()[0].tag, 'extras-gone');
  await w.click(w.live()[0]);
  assert.deepEqual(w.opened, [SCOPE]);
});

// Картинка дня — ответ службы со своим кэшем и ETag: воркер её не держит,
// иначе день висел бы картинкой прежней сборки.
test('картинка дня идёт в сеть мимо кэша и не попадает в precache', () => {
  const files = JSON.parse(SOURCE.match(/var FILES = (\[[\s\S]*?\]);/)[1].replace(/'/g, '"').replace(/,\s*\]/, ']'));
  assert.ok(files.every((f) => f.indexOf('day-image') < 0), 'в FILES только файлы сайта');
  const w = worker();
  assert.equal(w.passesThrough(SCOPE + 'v2/day-image/isp-924-2/2026-11-18.png'), true);
});

test('ссылка на экзамен открывает график аттестации', async () => {
  const w = worker();
  await w.push({ notification: { title: 'Ссылка на экзамен', body: 'Физика', data: { t: 'exam-link' } } });
  assert.equal(w.live()[0].title, 'Ссылка на экзамен');
  await w.click(w.live()[0]);
  assert.deepEqual(w.opened, [SCOPE + '#exams']);
});
