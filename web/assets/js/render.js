// При перестройке экрана сохраняем фокус, поиск и прокрутку.

import * as repo from './repo.js';
import * as store from './store.js';
import { h, clear, fitLabels, shiftBack } from './ui/dom.js';
import { mainScreen, refreshButton, serviceLine } from './ui/today.js';
import { dayCardAt, forgetPick, headHeight, syncRow } from './ui/week.js';
import { pickerScreen } from './ui/lists.js';
import { settingsScreen } from './ui/settings.js';
import { welcomeScreen } from './ui/welcome.js';
import { root, state, nav, app, OPENING } from './state.js';

var appearAt = 0;
var pendingFrame = null;

/** Все ответы, полученные до следующего кадра, требуют только одной перерисовки. */
export function renderSoon() {
  if (pendingFrame !== null) return;
  pendingFrame = window.requestAnimationFrame(function () {
    pendingFrame = null;
    render();
  });
}

/** Сдвиг на прошедшее время продолжает анимацию с прежнего места после ответа сервера. */
function continueAnimation(el, cls, startedAt, longest) {
  var since = Date.now() - startedAt;
  if (!cls || since >= longest) return;
  el.classList.add(cls);
  shiftBack(el, since);
}

function screenFor(route) {
  if (!store.get('welcome') && !repo.chosen()) return welcomeScreen(app);
  if (route.screen === 'pick') return pickerScreen(app, route.mode);
  if (route.screen === 'settings') return settingsScreen(app);
  return mainScreen(app);
}

/**
 * При переходе на другой адрес (navigated) позиция прокрутки зависит от нового экрана.
 * Ошибка за пределами личного расписания не должна удалять его офлайн-копию.
 */
export function render(navigated) {
  if (pendingFrame !== null) {
    window.cancelAnimationFrame(pendingFrame);
    pendingFrame = null;
  }
  try {
    renderScreen(navigated);
  } catch (error) {
    if (window.console) console.error(error);
    if (app.route.screen === 'main' && !app.route.kind) repo.forgetSchedule();
    try {
      renderScreen(true);
    } catch (again) {
      clear(root);
      root.appendChild(h('p', { class: 'boot' }, 'Расписание не показалось. Обновите страницу; не поможет — ' +
        'напишите автору в Telegram: @toomonn.'));
    }
  }
}

/**
 * Фокус восстанавливается по data-key. Без ключа нужно единственное совпадение по тегу, классу и подписи.
 * Иначе Enter может закрепить другую группу.
 */
function focusSignature(el) {
  if (!el || el === document.body || !root.contains(el)) return null;
  var key = el.getAttribute('data-key');
  if (key) return { key: key };
  var label = el.getAttribute('aria-label') || (el.textContent || '').trim().slice(0, 80);
  return label ? { tag: el.tagName, cls: el.className, label: label } : null;
}

function findBySignature(signature) {
  if (!signature) return null;
  if (signature.key) {
    var keyed = root.querySelectorAll('[data-key]');
    for (var k = 0; k < keyed.length; k++) if (keyed[k].getAttribute('data-key') === signature.key) return keyed[k];
    return null;
  }
  var found = [];
  var all = root.querySelectorAll(signature.tag);
  for (var i = 0; i < all.length; i++) {
    var sig = focusSignature(all[i]);
    if (sig && !sig.key && sig.cls === signature.cls && sig.label === signature.label) found.push(all[i]);
  }
  return found.length === 1 ? found[0] : null;
}


/** Фокус — на кнопку с этим data-key, если она есть. */
export function focusKey(key) {
  focusInPlace(findBySignature({ key: key }));
}

function focusInPlace(el) {
  if (!el) return;
  try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); }
}

function renderScreen(navigated) {
  var active = document.activeElement;
  var hadFocus = active && active !== document.body && root.contains(active);
  var signature = focusSignature(active);
  if (navigated && !(signature && signature.key)) signature = null;
  var focusKey = active && active.getAttribute && active.getAttribute('data-query');
  var anchor = navigated ? null : scrollAnchor();
  var scrollY = window.pageYOffset;
  var hadCards = !!root.querySelector('[data-day]');
  var hadPlates = anchor ? plateTitles() : [];
  var platesHigh = !navigated && !anchor && scrollY > 0 ? platesHeight(root.querySelector('.plates')) : 0;

  var screen = screenFor(app.route);
  if (navigated) {
    nav.at = Date.now();
    state.comparisonAt = 0;
  }
  continueAnimation(screen, nav.cls, nav.at, 400);
  // Анимация появления дней нужна при переходе или первом показе данных.
  var days = screen.querySelector('.days');
  if (days && ((navigated && nav.appear) || (!navigated && !hadCards))) appearAt = Date.now();
  var picker = screen.querySelector('.compare-picker');
  if (picker && Date.now() - state.comparisonAt < 240) {
    continueAnimation(picker, 'comparison-change', state.comparisonAt, 240);
    if (days) continueAnimation(days, 'comparison-change', state.comparisonAt, 240);
  } else if (days) continueAnimation(days, 'appear', appearAt, 700);
  // Сохранение исходного поля поиска при перерисовке не даёт мобильной клавиатуре закрыться.
  if (focusKey && !navigated) {
    var fresh = screen.querySelector('[data-query="' + focusKey + '"]');
    if (fresh) {
      active.__onChange = fresh.__onChange;
      fresh.parentNode.replaceChild(active, fresh);
    }
  }
  clear(root);
  root.appendChild(screen);
  fitLabels(screen);
  measureHead(navigated);
  if (focusKey && !navigated && document.activeElement !== active && root.contains(active)) focusInPlace(active);
  if (!focusKey && signature && (!document.activeElement || document.activeElement === document.body)) {
    focusInPlace(findBySignature(signature));
  }
  // Если кнопки больше нет, фокус на заголовке позволяет продолжить навигацию с клавиатуры.
  if (navigated && hadFocus && (!document.activeElement || document.activeElement === document.body)) {
    var heading = root.querySelector('h1, h2');
    if (heading) {
      heading.setAttribute('tabindex', '-1');
      focusInPlace(heading);
    }
  }

  if (!scrollToWanted()) {
    if (nav.returnTo) {
      forgetPick();
      if (!nav.returnTo.anchor || !restoreAnchor(nav.returnTo.anchor)) window.scrollTo(0, nav.returnTo.y);
    } else if (anchor) restoreAnchor(anchor);
    else if (navigated) window.scrollTo(0, 0);
    else window.scrollTo(0, scrollY);
    if (!navigated) {
      if (anchor) showNewPlate(hadPlates, anchor);
      else keepList(platesHigh, scrollY);
    }
  }
  nav.returnTo = null;
}

function plateTitles() {
  return Array.prototype.map.call(root.querySelectorAll('.plate-title'), function (el) { return el.textContent; });
}

/** Из-за схлопывания отступов нижнее поле последней плашки не входит в высоту блока. */
function platesHeight(el) {
  if (!el) return 0;
  var last = el.lastElementChild;
  return el.getBoundingClientRect().height + (last ? parseFloat(window.getComputedStyle(last).marginBottom || 0) : 0);
}

/** В списках без карточек дней изменение высоты плашек компенсируется прокруткой. */
function keepList(before, scrollY) {
  if (scrollY <= 0) return;
  var plates = root.querySelector('.plates');
  var now = platesHeight(plates);
  if (now === before) return;
  // Видимая плашка не требует прокрутки.
  if (now > before && plates.getBoundingClientRect().top >= headHeight()) return;
  window.scrollTo(0, Math.max(0, scrollY + now - before));
}

/**
 * После восстановления позиции карточки новое предупреждение может оказаться под шапкой.
 * В этом случае нужна прокрутка до плашки.
 */
function showNewPlate(had, anchor) {
  var plates = root.querySelector('.plates');
  if (!plates || !plateTitles().some(function (t) { return had.indexOf(t) < 0; })) return;
  var top = plates.getBoundingClientRect().top;
  if (top >= headHeight()) return;
  // Прокрутка допустима только для плашки прямо над видимым днём.
  var next = plates.nextElementSibling;
  if (!next || next.getAttribute('data-day') !== anchor.day) return;
  window.scrollTo(0, Math.max(0, top + window.pageYOffset - headHeight() - 8));
}

/** Когда расписание прежнее, достаточно обновить время проверки. */
export function redrawChecked() {
  var line = root.querySelector('.topbar .fetched');
  if (!line) return;
  var text = serviceLine(app);
  if (line.textContent === text) return;
  line.textContent = text;
  measureHead();
}

/** Кнопка обновления в шапке меняется отдельно от остальной страницы (refreshButton в today.js). */
export function redrawRefresh() {
  var old = root.querySelector('[data-key="refresh"]');
  if (!old) return;
  var fresh = refreshButton(app);
  var focused = document.activeElement === old;
  old.parentNode.replaceChild(fresh, old);
  if (focused) focusInPlace(fresh);
}

/** Положение закреплённого календаря зависит от высоты шапки и ширины окна. */
export function measureHead(navigated) {
  var head = root.querySelector('.head');
  var strip = root.querySelector('.week-strip');
  if (head && strip) {
    // При крупном шрифте шапка может занять несколько строк. Для расписания нужна хотя бы четверть окна.
    var row = root.querySelector('.tabs.float');
    var height = head.offsetHeight + (row ? row.offsetHeight : 0) + strip.offsetHeight;
    head.parentNode.classList.toggle('scroll-head', height > window.innerHeight * 0.75);
  }
  root.style.setProperty('--head-h', stuck(head) + 'px');
  syncRow(navigated);
  // Закреплённые панели не должны перекрывать элемент в фокусе (scroll-padding в app.css).
  document.documentElement.style.setProperty('--covered', headHeight() + 'px');
}

/** Незакреплённая шапка не перекрывает контент при прокрутке. */
function stuck(head) {
  if (!head || !/sticky/.test(window.getComputedStyle(head).position)) return 0;
  return head.getBoundingClientRect().height;
}

/**
 * Смещение первой видимой карточки считается от нижнего края шапки.
 * При изменении высоты шапки карточка остаётся видимой.
 */
export function scrollAnchor() {
  var top = headHeight();
  var cards = root.querySelectorAll('[data-day]');
  for (var i = 0; i < cards.length; i++) {
    var rect = cards[i].getBoundingClientRect();
    if (rect.bottom > top) return { day: cards[i].getAttribute('data-day'), offset: rect.top - top };
  }
  return null;
}

function restoreAnchor(anchor) {
  var card = root.querySelector('[data-day="' + anchor.day + '"]');
  if (!card) return false;
  window.scrollBy(0, card.getBoundingClientRect().top - headHeight() - anchor.offset);
  return true;
}

/**
 * Прокрутка к запрошенной дате или следующему доступному дню.
 * Если все дни раньше, виден последний, а запрос сохраняется до обновления данных.
 */
function scrollToWanted() {
  if (!state.wanted) return false;
  var cards = root.querySelectorAll('[data-day]');
  if (!cards.length) return false;
  // Для выбора дня вечером нужны звонки из загруженного расписания.
  if (state.wanted === OPENING) state.wanted = repo.openingDate(app.route.id && state.other ? state.other.schedule : null);
  forgetPick();
  var card = dayCardAt(cards, state.wanted);
  var hasWantedDay = card.getAttribute('data-day') >= state.wanted;
  // В старом окне предупреждение стоит над всем списком, в обычном — перед нужным днём.
  var previous = (hasWantedDay ? card : cards[0]).previousElementSibling;
  var target = previous && previous.className === 'plates' ? previous : card;
  // Отступ под календарём уже учтён в headHeight.
  var y = target.getBoundingClientRect().top + window.pageYOffset - headHeight();
  // Первый день — с самого верха, вместе со вкладками.
  window.scrollTo(0, card === cards[0] && target === card ? 0 : Math.max(0, y));
  if (hasWantedDay) state.wanted = null;
  return true;
}

// Ручная прокрутка отменяет отложенный переход к дате.
function stopWanting() { state.wanted = null; }
window.addEventListener('touchstart', stopWanting, { passive: true });
window.addEventListener('wheel', stopWanting, { passive: true });
window.addEventListener('keydown', function (e) {
  if (/^(Arrow|Page|Home|End|Space| )/.test(e.key || '')) stopWanting();
});
