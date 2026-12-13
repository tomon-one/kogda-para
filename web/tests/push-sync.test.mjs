// Пересылка подписки и повтор отписки против поддельного браузера и службы.
// Запуск: node --test web/tests
import test from 'node:test';
import assert from 'node:assert/strict';

let current = null;
globalThis.location = { href: 'https://kogda-para-nsk.ru/' };
const registration = {
  scope: 'https://kogda-para-nsk.ru/',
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
globalThis.fetch = (path, init) => {
  calls.push({ path, body: init && init.body ? JSON.parse(init.body) : null });
  if (down) return Promise.reject(new TypeError('Failed to fetch'));
  const body = path === '/v1/push/key' ? { key: 'AAAA', extraGone } : {};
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
  assert.deepEqual(calls.map((c) => c.path), ['/v1/push/remove']);
  assert.equal(current, null, 'браузер отписан и без ответа службы');

  down = false;
  calls = [];
  assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), false);
  await tick();
  assert.deepEqual(calls, [{ path: '/v1/push/remove', body: { endpoint: 'https://fcm.googleapis.com/a' } }]);
  // Дошло — больше не повторяется.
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
  const sent = calls.filter((c) => c.path === '/v1/push/subscribe');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].body.endpoint, 'https://fcm.googleapis.com/new');
  assert.equal(store.get('push').endpoint, 'https://fcm.googleapis.com/new');
  // Адрес тот же и сутки не прошли — молчим.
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
  // Старый API принимает обычную подписку, список на него не уходит.
  assert.equal(await push.sync(withExtra), true);
  assert.equal(calls.find((c) => c.path === '/v1/push/subscribe').body.extras, undefined);
  extraGone = true;
  store.remove('pushKeyAt');
  calls = [];
  try {
    assert.deepEqual(await Promise.all([push.sync(withExtra), push.sync(own)]), [true, true]);
  } finally {
    extraGone = false;
  }
  assert.deepEqual(calls.filter((c) => c.path === '/v1/push/subscribe').map((c) => c.body.extras),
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
  // Старую подписку браузер снимает, новую выдаёт под новый ключ.
  const subscribe = registration.pushManager.subscribe;
  registration.pushManager.subscribe = () => Promise.resolve(current = browserSubscription('https://fcm.googleapis.com/b'));
  try {
    assert.equal(await push.sync({ kind: 'group', id: 'isp-1' }), true);
  } finally {
    registration.pushManager.subscribe = subscribe;
  }
  assert.equal(store.get('push').key, 'AAAA');
  assert.equal(store.get('push').endpoint, 'https://fcm.googleapis.com/b');
  // Ключ только что сверен — следующее открытие без запросов.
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
  assert.deepEqual(calls, [{ path: '/v1/push/remove', body: { endpoint } }]);
  assert.equal(store.get('push-remove'), null);
});

test('на /tested/ до своего воркера подписка основного сайта не трогается', async () => {
  // Пока воркер /tested/ не встал, браузер отдаёт регистрацию основного
  // сайта (scope /): выключение здесь не должно снимать её подписку.
  globalThis.location = { href: 'https://kogda-para-nsk.ru/tested/' };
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
    globalThis.location = { href: 'https://kogda-para-nsk.ru/' };
  }
});
