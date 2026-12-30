// Полоска дней недели под шапкой (WeekStrip в DayList.kt): неделя дня, который
// сейчас наверху списка, выделен он же, точка — сегодня. Нажатие ведёт к дню.

import { h } from './dom.js';
import { addDays, weekStart } from '../time.js';
import { dayIndex } from '../schedule.js';

var NAMES = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

var rowHidden = false;
var rowArmed = false;
var rowY = 0;
var resized = false;

window.addEventListener('resize', function () { resized = true; });

function applyRow() {
  var row = document.querySelector('.tabs.float');
  if (!row) return;
  var screen = row.parentNode;
  var style = window.getComputedStyle(row);
  var height = row.offsetHeight;
  var shift = rowHidden || style.position !== 'sticky' ? 0 : height + parseFloat(style.marginBottom || 0);
  screen.classList.toggle('row-hidden', rowHidden);
  screen.style.setProperty('--row-h', height + 'px');
  screen.style.setProperty('--row-shift', shift + 'px');
}

/** Экран перестроен. Прокрутка к дню — не листание: ждать, пока человек поведёт страницу сам. */
export function syncRow(navigated) {
  if (navigated || document.querySelector('.tabs.stays')) rowHidden = false;
  rowArmed = false;
  applyRow();
  if (resized) {
    resized = false;
    // После поворота шапку уже измерили, но экран ещё восстанавливает прокрутку.
    window.requestAnimationFrame(function () {
      var strip = document.querySelector('.week-strip');
      if (!strip) return;
      if (picked) go(strip, picked, true);
      else mark(strip, topDay());
    });
  }
}

function armRow() {
  if (rowArmed) return;
  rowArmed = true;
  rowY = window.pageYOffset;
}

window.addEventListener('wheel', armRow, { passive: true });
window.addEventListener('pointerdown', armRow, { passive: true });
window.addEventListener('keydown', armRow);
window.addEventListener('scroll', function () {
  if (!rowArmed || document.querySelector('.tabs.stays')) return;
  var y = window.pageYOffset;
  if (Math.abs(y - rowY) < 6) return;
  var hide = y > rowY && y > 0;
  rowY = y;
  if (hide !== rowHidden) {
    rowHidden = hide;
    var row = document.querySelector('.tabs.float');
    if (row) row.parentNode.classList.add('row-moving');
    applyRow();
  }
}, { passive: true });

/** `day` — с какого дня неделя (тот, к которому открыт список), `today` — дата колледжа. */
export function weekStrip(day, today) {
  var frame = h('div', { class: 'week-frame' });
  var strip = h('nav', { class: 'week-strip', 'aria-label': 'Дни недели' }, frame);
  strip.__frame = frame;
  strip.__today = today;
  // Экран перестраивается и при обновлении: с дня, что уже выделен, иначе плашка
  // каждый раз съезжала бы на день открытия и возвращалась.
  var shown = document.querySelector('.week-days:not(.week-leave) .week-day.on');
  var start = picked || (shown && shown.getAttribute('data-date')) || day;
  mark(strip, start);
  window.requestAnimationFrame(function () {
    if (strip.isConnected) mark(strip, picked || topDay() || day);
  });
  swipeWeeks(strip);
  return strip;
}

/** Палец вбок по полоске — соседняя неделя (влево — следующая). */
function swipeWeeks(strip) {
  var x = null;
  var y = 0;
  strip.__frame.addEventListener('touchstart', function (e) {
    x = e.touches.length === 1 ? e.touches[0].clientX : null;
    if (x !== null) y = e.touches[0].clientY;
  }, { passive: true });
  strip.__frame.addEventListener('touchend', function (e) {
    if (x === null) return;
    var dx = e.changedTouches[0].clientX - x;
    var dy = e.changedTouches[0].clientY - y;
    x = null;
    // Короткое или больше вниз, чем вбок, — это листание страницы, а не недели.
    if (Math.abs(dx) < 48 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
    var on = strip.__days.querySelector('.week-day.on');
    go(strip, addDays(on ? on.getAttribute('data-date') : strip.__monday, dx < 0 ? 7 : -7));
  }, { passive: true });
}

function fill(strip, monday) {
  var old = strip.__days;
  var forward = monday > strip.__monday;
  strip.__monday = monday;
  var days = h('div', { class: 'week-days' });
  days.appendChild(h('span', { class: 'week-pill', 'aria-hidden': 'true' }));
  NAMES.forEach(function (name, i) {
    var date = addDays(monday, i);
    var button = h('button', {
      type: 'button',
      class: 'week-day' + (date === strip.__today ? ' today' : ''),
      'data-date': date,
      // «Сегодня» — для чтеца; выделенный день — нажатая кнопка (ниже).
      'aria-current': date === strip.__today ? 'date' : null,
    }, h('span', { class: 'week-name' }, name), h('span', { class: 'week-num' }, String(Number(date.slice(8)))));
    button.addEventListener('click', function () { go(strip, date); });
    days.appendChild(button);
  });
  strip.__days = days;
  var frame = strip.__frame;
  var leaving = frame.querySelector('.week-leave');
  if (leaving) frame.removeChild(leaving);
  var calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (!old || calm || !strip.isConnected) {
    if (old) frame.removeChild(old);
    frame.appendChild(days);
    return;
  }
  // Новая неделя въезжает со стороны листания: вперёд — справа, назад —
  // слева; прежняя увозит свою плашку, иначе пока новая не въехала, выделения
  // нет вовсе (WeekStrip.kt).
  strip.style.setProperty('--dir', forward ? '1' : '-1');
  old.classList.add('week-leave');
  old.addEventListener('animationend', function () {
    if (old.parentNode) old.parentNode.removeChild(old);
  });
  days.classList.add('week-enter');
  days.addEventListener('animationend', function () { days.classList.remove('week-enter'); });
  frame.appendChild(days);
}

function mark(strip, day) {
  if (!day || strip.__marked === day) return;
  strip.__marked = day;
  var monday = weekStart(day);
  if (monday !== strip.__monday) fill(strip, monday);
  var buttons = strip.__days.querySelectorAll('.week-day');
  var index = -1;
  for (var i = 0; i < buttons.length; i++) {
    var on = buttons[i].getAttribute('data-date') === day;
    if (on) index = i;
    buttons[i].classList.toggle('on', on);
    buttons[i].setAttribute('aria-pressed', on ? 'true' : 'false');
  }
  strip.__days.style.setProperty('--i', String(Math.max(index, 0)));
  strip.classList.toggle('marked', index >= 0);
}

// Нажатый день держит выделение, пока человек сам не поведёт страницу, а у
// конца списка — пока страница стоит в самом низу: последние дни не докрутить
// до верха, и выделение иначе уходило к дню, который наверху.
var picked = null;
var touched = false;

// День встаёт на 8 под полоской (headHeight отдаёт 14): край прошлого дня
// в промежутке не торчит.
var LANDING = 6;

/** Воскресенья и ещё не опубликованные дни могут отсутствовать в списке. */
export function dayCardAt(cards, date) {
  var days = Array.prototype.map.call(cards, function (card) { return { d: card.getAttribute('data-day') }; });
  return cards[dayIndex(days, date)];
}

/** К дню — плавной прокруткой (без неё, если в системе «уменьшить движение»). */
function go(strip, date, instant) {
  var card = dayCardAt(document.querySelectorAll('[data-day]'), date);
  if (!card) return;
  var y = card.getBoundingClientRect().top + window.pageYOffset - headHeight() + LANDING;
  var calm = instant || window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  // Выделен день, к которому пришли: нажатого (воскресенье, невыложенный
  // будень) в списке может не быть.
  picked = card.getAttribute('data-day');
  touched = false;
  mark(strip, picked);
  try {
    window.scrollTo({ top: Math.max(0, y), behavior: calm ? 'auto' : 'smooth' });
  } catch (e) {
    window.scrollTo(0, Math.max(0, y));
  }
}

/** Список повели к дню не пальцем (полночь, уведомление) — выделение за ним. */
export function forgetPick() {
  picked = null;
}

function atBottom() {
  return window.pageYOffset + window.innerHeight >= document.documentElement.scrollHeight - 2;
}

function release() {
  touched = true;
  if (!atBottom()) picked = null;
}
window.addEventListener('touchstart', release, { passive: true });
window.addEventListener('wheel', release, { passive: true });
window.addEventListener('keydown', release);

var pending = false;
window.addEventListener('scroll', function () {
  // Сам повёл страницу от низа — нажатый день больше не держит.
  if (picked && touched && !atBottom()) picked = null;
  if (pending || picked) return;
  pending = true;
  window.requestAnimationFrame(function () {
    pending = false;
    var strip = document.querySelector('.week-strip');
    if (strip && !picked) mark(strip, topDay());
  });
}, { passive: true });

/**
 * Сколько сверху закрыто: шапка (прилипает — с её высотой), ряд разделов, полоска дней
 * и её прилипающий отступ. Одно правило на прокрутку к дню (здесь) и на перестройку
 * экрана (render.js): расходились на зазор полоски, и карточка уезжала под неё.
 */
export function headHeight() {
  var head = document.querySelector('.head') || document.querySelector('.topbar');
  var strip = document.querySelector('.week-strip');
  // Шапка не прилипает (альбомная) — после прокрутки её над полоской не будет.
  var sticky = head && window.getComputedStyle(head).position === 'sticky';
  var top = sticky ? head.getBoundingClientRect().bottom : 0;
  if (!strip) return top;
  // Прилипает полоска не вплотную к шапке, а на свой top (у «Стекла» с зазором).
  var stuck = parseFloat(window.getComputedStyle(strip).top);
  return (isNaN(stuck) ? top : Math.max(top, stuck)) + strip.offsetHeight + 14;
}

/**
 * День наверху — первый, у которого видна хотя бы половина карточки.
 * Для высокой карточки достаточно половины окна под полоской.
 */
export function topDay() {
  var top = headHeight();
  var bottom = window.innerHeight;
  var cards = document.querySelectorAll('[data-day]');
  var best = null;
  var most = 0;
  for (var i = 0; i < cards.length; i++) {
    var rect = cards[i].getBoundingClientRect();
    if (rect.top >= bottom) return best || cards[i].getAttribute('data-day');
    var visible = Math.min(rect.bottom, bottom) - Math.max(rect.top, top);
    if (visible <= 0) continue;
    if (visible >= Math.min(rect.height, bottom - top) / 2) return cards[i].getAttribute('data-day');
    // Между днями может быть плашка. Если половины нет ни у одного,
    // оставляем тот день, от которого видно больше.
    if (visible > most) {
      most = visible;
      best = cards[i].getAttribute('data-day');
    }
  }
  return best || (cards.length ? cards[cards.length - 1].getAttribute('data-day') : null);
}
