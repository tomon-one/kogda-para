// Вокруг расписания: тема, окно тестового режима, счёт открытий, сервис-воркер.

import * as store from './store.js';
import { collegeNow, viceActive } from './time.js';
import { h, closeDialog, dialog, externalLink, compactOn } from './ui/dom.js';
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
  // Полоса браузера и строка состояния — в цвет выбранной темы, а не системной:
  // у двух тегов свои media, при ручной теме оба — её.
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

/** Компактный вид: включает сам на экране уже 360 px, выбор человека — сильнее. */
export function compactView() {
  var narrow = window.matchMedia ? window.matchMedia('(max-width: 359px)').matches : false;
  return compactOn(store.get('compact'), narrow);
}

/** Класс на html — его читают правила days.css. */
export function applyCompact() {
  if (compactView()) document.documentElement.classList.add('compact');
  else document.documentElement.classList.remove('compact');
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
 * Счёт — только настоящее открытие: переход на страницу, а не перезагрузка и
 * не возврат «назад». Считается по виду перехода, а не раз за сеанс: вкладку
 * держат открытой месяцами — возвращение к ней считает countReturn.
 */
export function countOpen() {
  var type = 'navigate';
  try {
    var entry = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
    if (entry) type = entry.type;
    else if (performance.navigation) type = ['navigate', 'reload', 'back_forward'][performance.navigation.type] || 'navigate';
  } catch (e) { /* старый браузер — считать */ }
  if (type !== 'navigate') return;
  countReturn();
}

/** Вкладка снова на экране — тоже ответ вместо таблицы. */
export function countReturn() {
  var tally = app.tally();
  store.set('tally', { opens: tally.opens + 1, since: tally.since || Date.now() });
}

export var workerUpdated = false;
var workerCheckedAt = 0;

export function checkWorkerUpdate() {
  if (!('serviceWorker' in navigator) || Date.now() - workerCheckedAt < 30 * 60 * 1000) return;
  workerCheckedAt = Date.now();
  navigator.serviceWorker.getRegistration().then(function (registration) {
    if (registration) registration.update().then(null, function () { /* без сети — в другой раз */ });
  }, function () { /* нет — и не надо */ });
}

export function registerWorker() {
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return;
  // В разработке кэш мешает: воркер, оставшийся от проверки сборки на том же
  // адресе, снять.
  if (build() === 'разработка') {
    navigator.serviceWorker.getRegistrations().then(function (all) {
      all.forEach(function (r) { r.unregister(); });
    }, function () { /* нет — и не надо */ });
    return;
  }
  // Сменился воркер при уже работавшем — вышла новая сборка; первый — нет.
  // Только свой: /tested/ до установки своего воркера обслуживает воркер
  // основного сайта, и его смена на свой — первый воркер, а не новая сборка.
  var controller = navigator.serviceWorker.controller;
  var hadController = !!controller && controller.scriptURL === new URL('sw.js', location.href).href;
  // Первое открытие после выкладки отдаёт прежняя сборка из кэша, а новая
  // встаёт за ним через секунды. Пока страницу не трогали — показать новую
  // сразу: иначе она дойдёт только при следующем открытии, а при быстрой
  // перезагрузке — и не при нём.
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
  // После первого показа: файлы воркера не спорят за сеть с расписанием.
  var start = function () {
    setTimeout(function () {
      navigator.serviceWorker.register('sw.js').then(null, function () { /* без него работает, только без сети — нет */ });
    }, 3000);
  };
  if (document.readyState === 'complete') start();
  else window.addEventListener('load', start);
}

/**
 * «Расписание изменилось» о прошедших днях — прочь (приложение снимает его в
 * полночь): у воркера своих часов нет, страница открыта — напоминает она.
 */
export function closeStaleChanges(today) {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.getRegistration().then(function (registration) {
    if (!registration || !registration.getNotifications) return null;
    return registration.getNotifications({ tag: 'changes' }).then(function (open) {
      open.forEach(function (n) {
        var lines = (n.data && n.data.lines) || [];
        if (lines.length && lines.every(function (l) { return l[0] && l[0] < today; })) n.close();
      });
    });
  }).then(null, function () { /* нечего закрывать */ });
}

/** Сменили свою группу — напоминание о паре прежней больше не про человека. */
export function closeReminders() {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.getRegistration().then(function (registration) {
    if (!registration || !registration.getNotifications) return null;
    return registration.getNotifications({ tag: 'lesson' }).then(function (open) {
      open.forEach(function (n) { n.close(); });
    });
  }).then(null, function () { /* нечего закрывать */ });
}
