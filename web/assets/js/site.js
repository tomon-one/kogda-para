// Тема сайта, предупреждение о тестовом режиме, счётчик открытий и сервис-воркер.

import * as store from './store.js';
import { collegeNow, viceActive } from './time.js';
import { h, closeDialog, dialog, externalLink, compactOn } from './ui/dom.js';
import { ownRegistration } from './push.js';
import { build } from './version.js';
import { app } from './state.js';

var THEME_COLOR = { light: '#f1f2f4', dark: '#000000' };

export function applyTheme() {
  var theme = app.theme();
  if (theme === 'system') document.documentElement.removeAttribute('data-theme');
  else document.documentElement.setAttribute('data-theme', theme);
  var vice = viceActive(app.vice(), collegeNow());
  var glass = !vice && app.glass();
  if (vice) document.documentElement.setAttribute('data-vice', '');
  else document.documentElement.removeAttribute('data-vice');
  if (glass) document.documentElement.setAttribute('data-glass', '');
  else document.documentElement.removeAttribute('data-glass');
  var viceSwitch = document.querySelector('[data-key="theme-vice"]');
  var glassSwitch = document.querySelector('[data-key="theme-glass"]');
  if (viceSwitch) viceSwitch.checked = vice;
  if (glassSwitch) glassSwitch.checked = glass;
  // При ручном выборе темы оба тега theme-color должны задавать один цвет независимо от системной темы.
  var metas = document.querySelectorAll('meta[name="theme-color"]');
  for (var i = 0; i < metas.length; i++) {
    var own = /dark/.test(metas[i].getAttribute('media') || '') ? 'dark' : 'light';
    metas[i].setAttribute('content', THEME_COLOR[theme === 'system' ? own : theme]);
  }
}

var themeTransition = null;

export function changeTheme() {
  if (!document.startViewTransition || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    applyTheme();
    return;
  }
  if (themeTransition) themeTransition.skipTransition();
  var transition = document.startViewTransition(applyTheme);
  themeTransition = transition;
  function finish() { if (themeTransition === transition) themeTransition = null; }
  transition.ready.catch(function () { /* быстрый повтор может прервать переход */ });
  transition.finished.then(finish, finish);
}

/** На экранах уже 360 px компактный вид включён по умолчанию. Настройка пользователя имеет приоритет. */
export function compactView() {
  var narrow = window.matchMedia ? window.matchMedia('(max-width: 359px)').matches : false;
  return compactOn(store.get('compact'), narrow);
}

/** Правила days.css определяют компактный режим по классу на html. */
export function applyCompact() {
  document.documentElement.classList.toggle('compact', compactView());
}

/** Окно «Тестовый режим» — только на /tested/, проверочной копии сайта. */
export function testNotice() {
  if (store.CHANNEL !== 'tested') return;
  var key = store.CHANNEL + ':test-notice';
  try {
    if (sessionStorage.getItem(key)) return;
    sessionStorage.setItem(key, '1');
  } catch (e) { /* без хранилища — показывать каждый раз */ }
  dialog('Тестовый режим', [
    h('p', null, 'Это проверочная копия сайта: новое попадает сюда раньше, чем на ' +
      'kogda-para-nsk.ru, и может показываться не так. Сверяйтесь с таблицей колледжа, когда это важно.'),
    h('p', null, 'Нашли ошибку — напишите автору в Telegram: ',
      externalLink('@toomonn', 'https://t.me/toomonn'), '.'),
  ], [{ label: 'Понятно', onClick: closeDialog }]);
}

/**
 * Перезагрузка и переход по истории не увеличивают счётчик открытий.
 * Возврат к уже открытой вкладке учитывается отдельно через countReturn.
 */
export function countOpen() {
  var type = 'navigate';
  try {
    var entry = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
    if (entry) type = entry.type;
    else if (performance.navigation) type = ['navigate', 'reload', 'back_forward'][performance.navigation.type] || 'navigate';
  } catch (e) { /* без типа перехода считаем открытием */ }
  if (type !== 'navigate') return;
  countReturn();
}

/** Возврат на вкладку тоже учитывается как открытие. */
export function countReturn() {
  var tally = app.tally();
  store.set('tally', { opens: tally.opens + 1, since: tally.since || Date.now() });
}

export var workerUpdated = false;
var workerCheckedAt = 0;

export function checkWorkerUpdate() {
  if (!('serviceWorker' in navigator) || Date.now() - workerCheckedAt < 30 * 60 * 1000) return;
  workerCheckedAt = Date.now();
  ownRegistration().then(function (registration) {
    if (registration) registration.update().then(null, function () { /* повтор при следующей проверке */ });
  }, function () { /* пропускаем проверку обновления */ });
}

export function registerWorker() {
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return;
  // При разработке воркер предыдущей сборки может подменить локальные файлы кэшированными.
  if (build() === 'разработка') {
    ownRegistration().then(function (registration) {
      if (registration) return registration.unregister();
    }).catch(function () { /* локальный запуск возможен и без отмены регистрации */ });
    return;
  }
  // На /tested/ первый собственный воркер может заменить корневой. Обновлением считается смена воркера того же канала.
  var controller = navigator.serviceWorker.controller;
  var hadController = !!controller && controller.scriptURL === new URL('sw.js', location.href).href;
  // При первом открытии после публикации в кэше может быть предыдущая сборка.
  // Автоперезагрузка допустима только до взаимодействия со страницей и при отсутствии диалогов.
  var touched = false;
  ['pointerdown', 'keydown', 'wheel'].forEach(function (type) {
    window.addEventListener(type, function () { touched = true; }, { capture: true, passive: true });
  });
  navigator.serviceWorker.addEventListener('controllerchange', function () {
    if (hadController) {
      workerUpdated = true;
      if (!touched && document.visibilityState === 'visible' && !document.querySelector('.overlay')) {
        location.reload();
        return;
      }
    }
    hadController = true;
  });
  // Отложенная регистрация отдаёт приоритет загрузке расписания.
  var start = function () {
    setTimeout(function () {
      navigator.serviceWorker.register('sw.js').then(null, function () { /* без воркера сайт работает только с сетью */ });
    }, 3000);
  };
  if (document.readyState === 'complete') start();
  else window.addEventListener('load', start);
}

function closeNotifications(tag, matches) {
  if (!('serviceWorker' in navigator)) return;
  return ownRegistration().then(function (registration) {
    if (!registration || !registration.getNotifications) return;
    return registration.getNotifications({ tag: tag }).then(function (open) {
      open.forEach(function (n) { if (!matches || matches(n)) n.close(); });
    });
  }).catch(function () { /* очистка уведомлений не должна прерывать работу страницы */ });
}

export function closeStaleChanges(today) {
  return closeNotifications('changes', function (n) {
    var lines = (n.data && n.data.lines) || [];
    return lines.length && lines.every(function (l) { return l[0] && l[0] < today; });
  });
}

export function closeReminders(previous) {
  // В уведомлениях старой версии получателя нет.
  return Promise.all(['lesson', 'digest', 'changes'].map(function (tag) {
    return closeNotifications(tag, function (n) {
      return !previous || !n.data || !n.data.who || n.data.who === previous;
    });
  }));
}
