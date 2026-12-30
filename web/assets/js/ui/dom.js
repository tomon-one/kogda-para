// Разметка без библиотек: h('div', {class: 'x', onclick: f}, детей сколько угодно).

export function h(tag, attrs) {
  var el = document.createElement(tag);
  if (attrs) {
    var keys = Object.keys(attrs);
    for (var j = 0; j < keys.length; j++) {
      var key = keys[j];
      var value = attrs[key];
      if (value == null || value === false) continue;
      // Текст — только детьми, через createTextNode: ключа для innerHTML нет
      // нарочно.
      if (key === 'class') el.className = value;
      else if (key.indexOf('on') === 0) el.addEventListener(key.slice(2), value);
      else el.setAttribute(key, value === true ? '' : value);
    }
  }
  for (var i = 2; i < arguments.length; i++) append(el, arguments[i]);
  return el;
}

function append(el, child) {
  if (child == null || child === false) return;
  if (Array.isArray(child)) {
    for (var i = 0; i < child.length; i++) append(el, child[i]);
    return;
  }
  el.appendChild(typeof child === 'string' || typeof child === 'number'
    ? document.createTextNode(String(child)) : child);
}

export function clear(el) {
  el.textContent = '';
}

// Значки Material (Apache 2.0).
var PATHS = {
  refresh: 'M17.65 6.35A7.96 7.96 0 0 0 12 4a8 8 0 1 0 7.73 10h-2.08A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z',
  settings: 'M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.49.49 0 0 0-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54a.48.48 0 0 0-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96a.49.49 0 0 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32a.49.49 0 0 0-.12-.61l-2.01-1.58zM12 15.6A3.6 3.6 0 1 1 12 8.4a3.6 3.6 0 0 1 0 7.2z',
  check: 'M9 16.17 4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z',
  close: 'M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z',
  add: 'M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6z',
  edit: 'M3 17.25V21h3.75l11-11-3.75-3.75-11 11zM20.71 7.04a1 1 0 0 0 0-1.42l-2.34-2.33a1 1 0 0 0-1.42 0l-1.83 1.83 3.75 3.75 1.84-1.83z',
  back: 'M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z',
  share: 'M18 16.08c-.76 0-1.44.3-1.96.77L8.91 12.7a3.27 3.27 0 0 0 0-1.4l7.05-4.11A3 3 0 1 0 15 5c0 .24.03.47.09.7L8.04 9.81a3 3 0 1 0 0 4.38l7.12 4.16a2.92 2.92 0 0 0-.08.65A2.92 2.92 0 1 0 18 16.08z',
};

export function icon(name, cls) {
  var span = document.createElement('span');
  span.className = 'icon' + (cls ? ' ' + cls : '');
  span.setAttribute('aria-hidden', 'true');
  span.innerHTML = '<svg viewBox="0 0 24 24" width="24" height="24" focusable="false">' +
    '<path fill="currentColor" d="' + PATHS[name] + '"/></svg>';
  return span;
}

/**
 * Кнопка на подложке (ActionButton в приложении). `key` — для фокуса после
 * перестройки экрана (data-key), `spoken` — подпись для чтеца вместо надписи:
 * «Убрать ИСП-924/2», а не «Убрать».
 */
export function actionButton(label, onClick, cls, key, spoken) {
  return h('button', {
    type: 'button', class: 'action' + (cls ? ' ' + cls : ''), 'data-key': key || null,
    'aria-label': spoken || null, onclick: onClick,
  }, label);
}

/** Ссылка, которая выглядит как кнопка: переход — настоящей ссылкой, без window.open. */
export function actionLink(label, href, cls, key) {
  return h('a', {
    class: 'action' + (cls ? ' ' + cls : ''), href: href, 'data-key': key,
    target: '_blank', rel: 'noopener noreferrer',
  }, label);
}

export function externalLink(label, href, cls) {
  return h('a', { class: cls || 'link', href: href, target: '_blank', rel: 'noopener noreferrer' }, label);
}

export function section(title, body) {
  return h('section', { class: 'card' }, h('h2', { class: 'card-title' }, title), body);
}


export function disclosure(label, id, body) {
  // Фоновая проверка расписания не должна закрывать раскрытый раздел.
  var previous = document.getElementById(id);
  var expanded = !!previous && !previous.hasAttribute('inert');
  var panel = h('div', { class: 'disclosure-panel', id: id, inert: !expanded }, body);
  var button = h('button', { type: 'button', class: 'disclosure-toggle',
    'aria-expanded': String(expanded), 'aria-controls': id, onclick: function () {
      expanded = !expanded;
      button.setAttribute('aria-expanded', String(expanded));
      if (expanded) panel.removeAttribute('inert');
      else panel.setAttribute('inert', '');
    } }, label);
  return [button, panel];
}

var snackTimer = null;

export function snackbar(text) {
  var old = document.querySelector('.snackbar');
  if (old) old.parentNode.removeChild(old);
  var el = h('div', { class: 'snackbar', role: 'status' }, text);
  document.body.appendChild(el);
  clearTimeout(snackTimer);
  snackTimer = setTimeout(function () {
    el.classList.add('hide');
    setTimeout(function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 200);
  }, 4000);
  return el;
}


var openDialog = null;

/** Страница под окном — не для чтеца экрана, пока окно открыто. */
function setBackground(hidden) {
  var app = document.getElementById('app');
  if (!app) return;
  if (hidden) app.setAttribute('aria-hidden', 'true');
  else app.removeAttribute('aria-hidden');
}

// На узком экране сначала ужимаем поля вкладки и шрифт, затем разрешаем перенос.
var FIT = '.action:not(.natural-action), .primary-button, .text-button, .tab-label, .rooms .chip';
var FIT_MIN_PX = 10;

export function fitLabels(container) {
  var squeezed = container.querySelectorAll('.fit-tight');
  for (var j = 0; j < squeezed.length; j++) squeezed[j].classList.remove('fit-tight');
  var nodes = container.querySelectorAll(FIT);
  for (var i = 0; i < nodes.length; i++) {
    nodes[i].style.fontSize = '';
    nodes[i].classList.remove('fit-wrap');
  }
  for (i = 0; i < nodes.length; i++) {
    var el = nodes[i];
    if (!el.getClientRects().length || el.closest('.about-actions')) continue;
    if (shrink(el)) continue;
    var tab = el.classList.contains('tab-label') ? el.parentNode : null;
    if (tab) {
      tab.classList.add('fit-tight');
      if (shrink(el)) continue;
    }
    el.classList.add('fit-wrap');
  }
}

/** Мельчит надпись до FIT_MIN_PX; true — влезла. */
function shrink(el) {
  if (fits(el)) return true;
  var size = parseFloat(window.getComputedStyle(el).fontSize);
  while (size > FIT_MIN_PX) {
    size = Math.max(FIT_MIN_PX, size - 1);
    el.style.fontSize = size + 'px';
    if (fits(el)) return true;
  }
  return false;
}

/**
 * Ширины целые, а текст — нет: «впритык» по ним бывает на долю пикселя шире, и
 * браузер ставит многоточие. Меряется без трансформации: окно въезжает со
 * scale(0.95), и по сжатым ширинам с несжатыми полями надпись «не влезала»
 * никогда — кнопки окон мельчали до 10 px.
 */
function fits(el) {
  if (el.scrollWidth !== el.clientWidth) return el.scrollWidth < el.clientWidth;
  var range = document.createRange();
  range.selectNodeContents(el);
  var style = window.getComputedStyle(el);
  var box = el.getBoundingClientRect().width;
  // Всё в сжатых пикселях: поля — тоже, умноженные на масштаб окна. offsetWidth
  // округлён до целого — разница до пикселя не масштаб.
  var scale = el.offsetWidth && Math.abs(box - el.offsetWidth) > 1 ? box / el.offsetWidth : 1;
  var room = box - (parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)) * scale;
  return range.getBoundingClientRect().width <= room + 0.01;
}

export function closeDialog() {
  if (!openDialog) return;
  var d = openDialog;
  openDialog = null;
  document.removeEventListener('keydown', d.onKey);
  d.el.classList.add('closing');
  d.el.setAttribute('inert', '');
  setTimeout(function () {
    if (d.el.parentNode) d.el.parentNode.removeChild(d.el);
  }, 150);
  document.body.classList.remove('dialog-open');
  setBackground(false);
  var target = d.restore && document.body.contains(d.restore) ? d.restore
    : d.restoreKey ? document.querySelector('[data-key="' + d.restoreKey + '"]') : null;
  if (target && target.focus) {
    try { target.focus({ preventScroll: true }); } catch (e) { target.focus(); }
  }
}

/**
 * Окно с заголовком, телом и кнопками [{label, onClick}]. `opts.close` —
 * крестик справа от заголовка (окно выбора минут): тогда кнопок внизу может
 * не быть вовсе.
 */
export function dialog(title, body, buttons, opts) {
  closeDialog();
  var heading = h('h2', { class: 'dialog-title' }, title);
  var card = h('div', { class: 'dialog' + (opts && opts.cls ? ' ' + opts.cls : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    opts && opts.close
      ? h('div', { class: 'dialog-head' }, heading,
        h('button', { type: 'button', class: 'icon-button dialog-close', 'aria-label': 'Закрыть', onclick: closeDialog }, icon('close')))
      : heading,
    h('div', { class: 'dialog-body' }, body),
    buttons.length ? h('div', { class: 'dialog-buttons' }, buttons.map(function (b) {
      return h('button', { type: 'button', class: 'text-button', onclick: b.onClick || closeDialog }, b.label);
    })) : null);
  var overlay = h('div', { class: 'overlay' }, card);
  overlay.addEventListener('click', function (e) {
    if (e.target === overlay) closeDialog();
  });
  // Окно держит фокус: Tab ходит по его кнопкам и ссылкам, не уходя на
  // страницу под ним.
  var onKey = function (e) {
    if (e.key === 'Escape' || e.key === 'Esc') {
      closeDialog();
      return;
    }
    if (e.key !== 'Tab') return;
    var items = card.querySelectorAll('button:not([disabled]), a[href], input, select');
    if (!items.length) return;
    var first = items[0];
    var last = items[items.length - 1];
    // Фокус ушёл из окна (щелчок по тексту окна) — вернуть внутрь.
    if (document.activeElement === card || !card.contains(document.activeElement)) {
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    } else if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
  document.addEventListener('keydown', onKey);
  // Кнопку, с которой открыли, запомнить ключом: экран под окном могут
  // перестроить, и сам узел пропадёт.
  var from = document.activeElement;
  openDialog = { el: overlay, onKey: onKey, restore: from, restoreKey: from && from.getAttribute && from.getAttribute('data-key') };
  document.body.appendChild(overlay);
  fitLabels(overlay);
  document.body.classList.add('dialog-open');
  setBackground(true);
  // Фокус — на само окно, а не на первую кнопку: иначе на телефоне вокруг неё
  // рамка фокуса, а длинное окно открывается прокрученным к кнопкам.
  card.setAttribute('tabindex', '-1');
  try { card.focus({ preventScroll: true }); } catch (e) { card.focus(); }
  return card;
}


/** Скопировать текст; обещание true — вышло. */
export function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text).then(function () { return true; }, function () {
      return copyFallback(text);
    });
  }
  return Promise.resolve(copyFallback(text));
}

function copyFallback(text) {
  var area = h('textarea', { readonly: true });
  // Свойствами, не атрибутом style: атрибут запрещает политика безопасности страницы.
  area.style.position = 'fixed';
  area.style.top = '0';
  area.style.left = '0';
  area.style.opacity = '0';
  area.value = text;
  document.body.appendChild(area);
  area.focus();
  area.select();
  try { area.setSelectionRange(0, text.length); } catch (e) { /* старый браузер */ }
  var ok = false;
  try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
  document.body.removeChild(area);
  return ok;
}

export function standalone() {
  return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
    navigator.standalone === true;
}

/**
 * Компактный вид: выбор человека сильнее ширины экрана, а пока выбора нет —
 * решает ширина: уже 360 px — теснее.
 */
export function compactOn(choice, narrow) {
  return choice === true || (choice !== false && narrow);
}

/**
 * Что предложить про установку: 'prompt' — кнопка установки, 'ios' — подсказка
 * про «Поделиться», null — ничего: значок уже стоит или ставить нечем.
 */
export function installKind(installed, prompt, ios) {
  if (installed) return null;
  if (prompt) return 'prompt';
  return ios ? 'ios' : null;
}

/** iPhone и iPad; iPadOS называет себя Mac, но с касаниями. */
export function isIos() {
  var ua = navigator.userAgent || '';
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
}

export function isIpad() {
  var ua = navigator.userAgent || '';
  return /iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
}

/** Chrome, а не браузер на его движке: пометку «возможный спам» ставит только он. */
export function isChrome() {
  var ua = navigator.userAgent || '';
  return /Chrome\//.test(ua) && !/SamsungBrowser|YaBrowser|OPR\/|EdgA\/|Edg\/|Firefox\//.test(ua);
}

export function isAndroid() {
  return /Android/.test(navigator.userAgent || '');
}

var sectionViews = Object.create(null);

function sectionEntry(name) {
  return sectionViews[name] || (sectionViews[name] = { attempt: 0 });
}

export function registerSectionView(name, view) {
  sectionEntry(name).view = view;
}

/** Модульный скрипт работает и в браузерах со статическими ES-модулями. */
export function loadSectionView(name) {
  var entry = sectionEntry(name);
  if (entry.view) return Promise.resolve(entry.view);
  if (entry.pending) return entry.pending;
  var script = document.createElement('script');
  script.type = 'module';
  script.src = 'assets/js/ui/' + name + '.js' + (entry.attempt ? '?retry=' + entry.attempt : '');
  entry.attempt++;
  entry.pending = new Promise(function (resolve, reject) {
    var timer = setTimeout(finish, 8000);
    function finish() {
      clearTimeout(timer);
      script.onload = script.onerror = null;
      script.remove();
      entry.pending = null;
      if (entry.view) resolve(entry.view);
      else reject(new Error('Раздел не загрузился'));
    }
    script.onload = script.onerror = finish;
    document.head.appendChild(script);
  });
  return entry.pending;
}

/** Модуль загружаем один раз. После сбоя повторяем только по нажатию. */
export function sectionView(app, name) {
  var entry = sectionEntry(name);
  if (entry.view) return entry.view(app);
  function refresh() {
    if (app.route.kind === name) app.render();
  }
  if (entry.failed) {
    return loadFailed('Раздел не загрузился. Повторите попытку.', function () {
      entry.failed = false;
      refresh();
    });
  }
  if (!entry.pending) loadSectionView(name).then(refresh, function () {
    entry.failed = true;
    refresh();
  });
  return h('div', null, spinner(), h('p', { class: 'muted', role: 'status' }, 'Открываем раздел…'));
}

export function failureText(why) {
  return why === 'server' ? 'Сервер не смог их отдать. Повторите позже.' : 'Нет связи с сервером. Проверьте интернет.';
}

export function spinner() {
  return h('div', { class: 'centered' }, h('div', { class: 'spinner', role: 'progressbar', 'aria-label': 'Загрузка' }));
}

/** Раздел не загрузился: почему и, если есть смысл, «Повторить». */
export function loadFailed(text, onRetry) {
  return h('div', { class: 'load-failed' }, h('p', null, text),
    onRetry ? h('div', null, actionButton('Повторить', onRetry)) : null);
}

/**
 * Поле поиска списка; набранное живёт в app.state.queries[key] и переживает
 * перестройку экрана. [spoken] — для чтеца, если подсказки в поле мало.
 */
export function searchField(app, key, label, onChange, spoken) {
  var input = h('input', {
    type: 'search', class: 'search', placeholder: label, 'aria-label': spoken || label,
    autocomplete: 'off', autocorrect: 'off', autocapitalize: 'off', spellcheck: 'false',
    'data-query': key,
  });
  input.value = app.state.queries[key] || '';
  // Через свойство поля: при перестройке экрана поле переезжает в новый, а
  // список — уже другой узел.
  input.__onChange = onChange;
  input.addEventListener('input', function () {
    app.state.queries[key] = input.value;
    input.__onChange();
  });
  return input;
}

/**
 * Продолжить анимацию с того места, где она была: сдвиг назад на прошедшее
 * время (--shift читают keyframes в motion.css). Иначе каждый ответ сервера
 * обрывал бы въезд и начинал его заново.
 */
export function shiftBack(el, since) {
  if (since > 0) el.style.setProperty('--shift', -since + 'ms');
}

export function segmented(options, selected, onPick, label) {
  var group = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': label });
  group.addEventListener('keydown', function (event) {
    var step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
    if (!step) return;
    var buttons = Array.prototype.slice.call(group.querySelectorAll('.segment'));
    var index = buttons.indexOf(event.target);
    if (index < 0) return;
    event.preventDefault();
    var next = buttons[(index + step + buttons.length) % buttons.length];
    next.focus();
    next.click();
  });
  options.forEach(function (o) {
    var on = o[1] === selected;
    group.appendChild(h('button', {
      type: 'button', role: 'radio', 'aria-checked': on ? 'true' : 'false', tabindex: on ? '0' : '-1',
      class: 'segment' + (on ? ' on' : ''), 'data-key': 'segment:' + o[1],
      onclick: function (e) {
        var buttons = group.querySelectorAll('.segment');
        for (var i = 0; i < buttons.length; i++) {
          var mine = buttons[i] === e.currentTarget;
          buttons[i].classList.toggle('on', mine);
          buttons[i].setAttribute('aria-checked', mine ? 'true' : 'false');
          buttons[i].tabIndex = mine ? 0 : -1;
        }
        onPick(o[1]);
      },
    }, o[0]));
  });
  return group;
}
