// Браузер и служба заменены заглушками для проверки синхронизации подписки и повторной отписки.
import test from 'node:test';
import assert from 'node:assert/strict';

let current = null;
globalThis.location = new URL('https://kogda-para-nsk.ru/');
const registration = {
  scope: 'https://kogda-para-nsk.ru/',
  active: { state: 'activated' },
  pushManager: {
    getSubscription: () => Promise.resolve(current),
    subscribe: () => Promise.resolve(current),
  },
};
globalThis.window = { isSecureContext: true, PushManager: function () {}, Notification: {} };
globalThis.Notification = { permission: 'granted' };
Object.defineProperty(globalThis, 'navigator', {
  value: {
    userAgent: 'Mozilla/5.0 (Linux; Android 12) Chrome/129.0',
    serviceWorker: {
      getRegistration: () => Promise.resolve(registration),
      ready: Promise.resolve(registration),
    },
  },
  configurable: true,
});

let calls = [];
let down = false;
let extraGone = false;
globalThis.fetch = (url, init) => {
  const { origin, pathname: path } = new URL(url);
  assert.equal(origin, 'https://api.kogda-para-nsk.ru');
  assert.equal(init.credentials, 'omit');
  assert.equal(init.redirect, 'error');
  calls.push({ path, body: init && init.body ? JSON.parse(init.body) : null });
  if (down) return Promise.reject(new TypeError('Failed to fetch'));
  const body = path === '/v2/push/key' ? { key: 'AAAA', extraGone } : {};
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
};

const store = await import('../assets/js/store.js');
const push = await import('../assets/js/push.js');

function browserSubscription(endpoint) {
  return {
    endpoint,
    toJSON: () => ({ endpoint, keys: { p256dh: 'p', auth: 'a' } }),
    unsubscribe: () => { current = null; return Promise.resolve(true); },
  };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

test('выключили без сети — отписка у службы повторяется при следующем открытии', async () => {
  store.set('push', { changes: true, remind: 0, kind: 'group', id: 'isp-1', site: 'main', sent: Date.now(),
    endpoint: 'https://fcm.googleapis.com/a', key: 'AAAA' });
  current = browserSubscription('https://fcm.googleapis.com/a');
  calls = [];
  down = true;
  await push.disable();
  assert.deepEqual(calls.map((c) => c.path), ['/v2/push/remove']);
  assert.equal(current, null, 'браузер отписан и без ответа службы');

  down = false;
  calls = [];
  assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), false);
  await tick();
  assert.deepEqual(calls, [{ path: '/v2/push/remove', body: { endpoint: 'https://fcm.googleapis.com/a' } }]);
  // Успешная отписка прекращает повторы.
  calls = [];
  await push.sync({ kind: 'group', id: 'isp-1' });
  await tick();
  assert.deepEqual(calls, []);
});

test('браузер сменил подписку сам — новый адрес пересылается сразу, не через сутки', async () => {
  store.set('push', { changes: true, remind: 0, kind: 'group', id: 'isp-1', site: 'main', sent: Date.now(),
    endpoint: 'https://fcm.googleapis.com/old', key: 'AAAA' });
  current = browserSubscription('https://fcm.googleapis.com/new');
  calls = [];
  assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), true);
  const sent = calls.filter((c) => c.path === '/v2/push/subscribe');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].body.endpoint, 'https://fcm.googleapis.com/new');
  assert.equal(store.get('push').endpoint, 'https://fcm.googleapis.com/new');
  // При том же адресе повторная отправка нужна только через сутки.
  calls = [];
  assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), false);
  assert.deepEqual(calls, []);
});

test('добавление и удаление группы обновляют подписку в порядке выбора', async () => {
  const own = { kind: 'group', id: 'isp-1' };
  store.set('push', { ...own, changes: true, site: 'main', sent: Date.now(),
    endpoint: 'https://fcm.googleapis.com/a', key: 'AAAA' });
  current = browserSubscription('https://fcm.googleapis.com/a');
  calls = [];
  const withExtra = { ...own, extras: { 'isp-2': 'ИСП-2' } };
  assert.equal(push.behind(withExtra), true);
  // Старый API принимает одну подписку без списка.
  assert.equal(await push.sync(withExtra), true);
  assert.equal(calls.find((c) => c.path === '/v2/push/subscribe').body.extras, undefined);
  extraGone = true;
  store.remove('pushKeyAt');
  calls = [];
  try {
    assert.deepEqual(await Promise.all([push.sync(withExtra), push.sync(own)]), [true, true]);
  } finally {
    extraGone = false;
  }
  assert.deepEqual(calls.filter((c) => c.path === '/v2/push/subscribe').map((c) => c.body.extras),
    [withExtra.extras, {}]);
  assert.equal(push.behind(own), false);
  assert.equal(await push.sync(own), false);
});

test('служба сменила ключ — подписка обновляется в течение часа, не через сутки', async () => {
  store.set('push', { changes: true, remind: 0, kind: 'group', id: 'isp-1', site: 'main', sent: Date.now(),
    endpoint: 'https://fcm.googleapis.com/a', key: 'OLD' });
  current = browserSubscription('https://fcm.googleapis.com/a');
  store.remove('pushKeyAt');
  calls = [];
  down = false;
  // После смены ключа браузер заменяет подписку.
  const subscribe = registration.pushManager.subscribe;
  registration.pushManager.subscribe = () => Promise.resolve(current = browserSubscription('https://fcm.googleapis.com/b'));
  try {
    assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), true);
    assert.deepEqual(calls.map((c) => c.path), ['/v2/push/key', '/v2/push/subscribe']);
  } finally {
    registration.pushManager.subscribe = subscribe;
  }
  assert.equal(store.get('push').key, 'AAAA');
  assert.equal(store.get('push').endpoint, 'https://fcm.googleapis.com/b');
  // После сверки ключа следующее открытие обходится без запросов.
  calls = [];
  assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), false);
  assert.deepEqual(calls, []);
});

test('если браузер уже потерял подписку, сервер получает сохранённый адрес', async () => {
  const endpoint = 'https://fcm.googleapis.com/lost';
  store.set('push', { changes: true, remind: 0, endpoint });
  current = null;
  calls = [];
  down = false;
  await push.disable();
  assert.deepEqual(calls, [{ path: '/v2/push/remove', body: { endpoint } }]);
  assert.equal(store.get('push-remove'), null);
});

test('на /tested/ до своего воркера подписка основного сайта не трогается', async () => {
  // До установки воркера /tested/ браузер может вернуть регистрацию основного сайта (scope /).
  // Отключение уведомлений в tested не должно затрагивать основную подписку.
  globalThis.location = new URL('https://kogda-para-nsk.ru/tested/');
  try {
    store.set('push', { changes: true, remind: 0, kind: 'group', id: 'isp-1', site: 'tested', sent: Date.now(),
      endpoint: 'https://fcm.googleapis.com/main', key: 'AAAA' });
    current = browserSubscription('https://fcm.googleapis.com/main');
    calls = [];
    down = false;
    await push.disable();
    assert.deepEqual(calls, []);
    assert.notEqual(current, null, 'подписка основного сайта цела');
  } finally {
    globalThis.location = new URL('https://kogda-para-nsk.ru/');
  }
});

test('если ready уже указывает на корневой воркер, tested не меняет его подписку', async () => {
  const worker = navigator.serviceWorker;
  const pending = new EventTarget();
  pending.state = 'installing';
  const tested = browserSubscription('https://fcm.googleapis.com/tested');
  const own = {
    scope: registration.scope + 'tested/', installing: pending,
    pushManager: { getSubscription: () => Promise.resolve(tested) },
  };
  const getRegistration = worker.getRegistration;
  globalThis.location = new URL(own.scope);
  worker.getRegistration = () => Promise.resolve(own);
  current = browserSubscription('https://fcm.googleapis.com/main');
  calls = [];
  try {
    const updating = push.update({ changes: true }, { kind: 'group', id: 'isp-1' });
    await tick();
    assert.deepEqual(calls, []);
    pending.state = 'activated';
    pending.dispatchEvent(new Event('statechange'));
    await updating;
    assert.equal(calls.find(c => c.path.endsWith('/subscribe')).body.endpoint, tested.endpoint);
    assert.equal(current.endpoint, 'https://fcm.googleapis.com/main');
  } finally {
    worker.getRegistration = getRegistration;
    globalThis.location = new URL(registration.scope);
  }
});

test('повторная подписка ждёт окончания отложенной отписки', async () => {
  const endpoint = 'https://fcm.googleapis.com/a';
  const who = { kind: 'group', id: 'isp-1' };
  store.set('push', {});
  store.set('push-remove', endpoint);
  current = browserSubscription(endpoint);
  calls = [];
  const request = globalThis.fetch;
  let finish;
  globalThis.fetch = (path, init) => path.endsWith('/remove')
    ? new Promise((resolve) => { finish = () => resolve(request(path, init)); })
    : request(path, init);
  try {
    const removing = push.sync(who);
    const subscribing = push.update({ changes: true }, who);
    await tick();
    assert.deepEqual(calls, []);
    finish();
    await Promise.all([removing, subscribing]);
    assert.deepEqual(calls.map((c) => c.path), ['/v2/push/remove', '/v2/push/key', '/v2/push/subscribe']);
    assert.equal(store.get('push').endpoint, endpoint);
  } finally {
    globalThis.fetch = request;
  }
});

test('последний выбор второй вкладки сохраняется и при позднем успешном ответе первой', async (t) => {
  const other = await import('../assets/js/push.js?second');
  const a = { kind: 'group', id: 'a' };
  current = browserSubscription('https://fcm.googleapis.com/synthetic');
  t.mock.method(Date, 'now', () => 1800000000000);
  await push.update({ changes: true }, a);
  const request = globalThis.fetch;
  for (const latest of [a, { kind: 'teacher', id: 'a' }]) {
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    const requests = [];
    globalThis.fetch = async (path, init) => {
      const response = await request(path, init);
      if (path.endsWith('/subscribe')) {
        requests.push(JSON.parse(init.body));
        if (requests.length === 1) await pending;
      }
      return response;
    };
    try {
      const first = push.sync({ kind: 'group', id: 'b' });
      await tick();
      assert.equal(requests.length, 1);
      assert.equal(await other.sync(latest), true);
      release();
      await first;
      assert.equal(requests.length, 2);
      assert.ok(requests[0].revision < requests[1].revision);
      assert.equal(store.get('push').revision, requests[1].revision);
      assert.equal(push.behind(latest), false);
      assert.equal(await push.sync(latest), false);
    } finally {
      release();
      globalThis.fetch = request;
    }
  }
});

test('при смене выбора закрываются прежние сводка, отмены и напоминание', async () => {
  globalThis.document = { getElementById: () => null };
  const { closeReminders } = await import('../assets/js/site.js');
  const closed = [];
  registration.getNotifications = async ({ tag }) => ['group:a', 'teacher:a', undefined].map(who => ({
    data: { who }, close() { closed.push([tag, who]); },
  }));
  try {
    await closeReminders('group:a');
    for (const tag of ['lesson', 'changes', 'digest']) {
      assert.deepEqual(closed.filter(row => row[0] === tag).map(row => row[1]), ['group:a', undefined]);
    }
  } finally {
    delete registration.getNotifications;
    delete globalThis.document;
  }
});
