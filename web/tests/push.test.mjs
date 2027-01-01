// Проверка настроек уведомлений до ответа службы.
import test from 'node:test';
import assert from 'node:assert/strict';

// Браузер разрешил уведомления, но воркер ещё не ответил.
globalThis.Notification = { permission: 'granted' };
Object.defineProperty(globalThis, 'navigator', {
  value: { serviceWorker: { getRegistration: () => new Promise(() => {}) } },
  configurable: true,
});

const push = await import('../assets/js/push.js');

test('второй выключатель до ответа службы — от выбора первого, а не от сохранённого', () => {
  assert.deepEqual(push.intended(), push.choice());
  push.update({ changes: true, remind: 0 }, { kind: 'group', id: 'isp-1' });
  // До подтверждения intended отражает новый выбор, choice хранит прежний.
  assert.deepEqual(push.choice(), { changes: false, remind: 0, digest: 0 });
  assert.deepEqual(push.intended(), { changes: true, remind: 0 });
});

test('вечерняя сводка: по умолчанию выключена, время — 20:00', () => {
  assert.equal(push.choice().digest, 0);
  assert.equal(push.lastDigest(), 20 * 60);
  assert.equal(push.DIGEST_MIN, 16 * 60);
  assert.equal(push.DIGEST_MAX, 23 * 60 + 59);
});
