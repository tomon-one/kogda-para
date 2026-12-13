import { h, icon, actionButton, actionLink, snackbar, standalone, isIos, isAndroid, dialog, disclosure, closeDialog, copyText, section, fitLabels } from './dom.js';
import { sheetLink } from '../format.js';
import { MAX_GROUPS, shortLabels, subgroupsOf, withoutCredit } from '../schedule.js';
import { groupMark } from './days.js';
import { notifications } from './notifications.js';
import { VERSION, build } from '../version.js';
import { CHANNEL, get, set } from '../store.js';
import { capitalize, viceActive, viceAvailable } from '../time.js';

function glassToggle(app) {
  var input = h('input', { type: 'checkbox', role: 'switch', class: 'switch', 'aria-label': 'Стекло', 'data-key': 'theme-glass' });
  input.checked = app.glass() && !viceActive(app.vice(), app.now());
  input.addEventListener('change', function () { app.setGlass(input.checked); });
  return h('label', { class: 'glass-toggle' },
    input,
    h('span', { class: 'glass-preview', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'), icon('check', 'theme-check')),
    h('span', { class: 'glass-text' },
      h('span', { class: 'glass-name' }, 'Стекло'),
      h('span', { class: 'glass-note' },
        'Почти как Liquid Glass на iPhone.')));
}

function viceToggle(app) {
  var now = app.now();
  if (!viceAvailable(now)) return null;
  var input = h('input', { type: 'checkbox', role: 'switch', class: 'switch', 'aria-label': 'Vice', 'data-key': 'theme-vice' });
  input.checked = viceActive(app.vice(), now);
  input.addEventListener('change', function () { app.setVice(input.checked); });
  return h('label', { class: 'vice-toggle' },
    input,
    h('span', { class: 'vice-preview', 'aria-hidden': 'true' }, icon('check', 'theme-check')),
    h('span', { class: 'vice-text' },
      h('span', { class: 'vice-name' }, 'Vice', h('span', { class: 'badge' }, 'до 1 января')),
      h('span', { class: 'vice-note' },
        'Тёплый свет города, где не бывает зимы.')));
}

function segmented(options, selected, onPick) {
  var group = h('div', { class: 'segmented', role: 'radiogroup' });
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
      class: 'segment' + (on ? ' on' : ''),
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

var SITE = 'https://kogda-para-nsk.ru';
var REPO = 'https://github.com/tomon-one/kogda-para';

function share() {
  var text = '«Когда пара?» — расписание НГОК';
  var canSend = typeof navigator.share === 'function';
  var send = canSend ? h('button', { type: 'button', class: 'primary-button', onclick: function () {
    navigator.share({ title: 'Когда пара?', text: text, url: SITE }).then(closeDialog, function () { /* передумали */ });
  } }, 'Отправить') : null;
  var copy = h('button', { type: 'button', class: canSend ? 'text-button' : 'primary-button', onclick: function () {
    copyText(SITE).then(function (ok) { snackbar(ok ? 'Скопировано' : 'Скопировать не вышло'); });
  } }, 'Скопировать ссылку');
  dialog('Поделиться', h('div', { class: 'share-content' },
    h('img', { class: 'share-qr', src: 'assets/qr.png', width: '200', height: '200',
      alt: 'QR-код со ссылкой на сайт' }),
    h('div', { class: 'share-address' }, SITE.replace('https://', '')),
    h('div', { class: 'share-actions' }, send, copy)
  ), [], { close: true, cls: 'share-dialog' });
}

function switchLine(label, on, onchange, hint) {
  var input = h('input', { type: 'checkbox', role: 'switch', class: 'switch', 'aria-label': label });
  input.checked = on;
  input.addEventListener('change', function () { onchange(input.checked); });
  return h('label', { class: 'switch-row' },
    h('span', null, label, hint ? h('span', { class: 'switch-hint' }, hint) : null),
    input);
}

/** Таблица сокращений: своё название предмета — этому браузеру. */
function openSubjects(app) {
  var own = app.chosen();
  var custom = app.subjectShorts();
  var catalog = app.subjectCatalog(custom);
  var items = catalog.rows;
  var sources = new Map(catalog.sources.map(function (source) { return [source.id, source.name]; }));
  var filter = catalog.sources.length ? catalog.sources[0].id : 'all';
  var hasUnknown = items.some(function (item) { return item.source === null; });
  if (hasUnknown && !catalog.sources.length) filter = 'unknown';
  var choices = [['all', 'Все предметы']].concat(Array.from(sources));
  if (hasUnknown) choices.push(['unknown', 'Без источника']);

  var drafts = app.state.subjectDrafts || (app.state.subjectDrafts = Object.create(null));
  var key = own ? (app.isTeacher() ? 'teacher:' : 'group:') + own.id : 'catalog';
  var edits = drafts[key] || (drafts[key] = Object.create(null));
  var list = h('div', { class: 'subject-table' });
  var save;
  function updateSave() {
    save.disabled = !items.some(function (item) { return item.s in edits; });
    save.hidden = save.disabled;
  }
  function showRows() {
    var visible = items.filter(function (item) {
      return filter === 'all' || (item.source || 'unknown') === filter;
    });
    card.classList.toggle('has-rows', visible.length > 0);
    list.textContent = '';
    if (!visible.length) list.appendChild(h('p', { class: 'muted small' }, 'В этом списке пока нет предметов.'));
    visible.forEach(function (item) {
      var saved = '';
      item.names.forEach(function (name) {
        if (!saved && Object.prototype.hasOwnProperty.call(custom, name)) saved = withoutCredit(custom[name]);
      });
      var suggested = item.sn ? capitalize(item.sn) : '';
      var input = h('input', {
        type: 'text', class: 'subject-input', value: item.s in edits ? edits[item.s] : saved,
        placeholder: suggested && suggested !== item.s ? suggested : 'Сокращение', 'aria-label': 'Как показывать «' + item.s + '»',
      });
      input.addEventListener('input', function () {
        if (input.value === saved) delete edits[item.s];
        else edits[item.s] = input.value;
        updateSave();
      });
      list.appendChild(h('label', { class: 'subject-row' },
        h('span', { class: 'subject-full' }, item.s),
        h('span', { class: 'muted small' }, sources.get(item.source) || 'Без источника'),
        input));
    });
  }
  function saveEdits() {
    var changes = Object.create(null);
    items.forEach(function (item) {
      if (!(item.s in edits)) return;
      item.names.forEach(function (name) { changes[name] = withoutCredit(edits[item.s]); });
      delete edits[item.s];
    });
    app.setSubjectShorts(changes);
    closeDialog();
    snackbar('Сохранено');
  }
  var select = choices.length > 2 || hasUnknown ? h('select', {
    class: 'subject-input subject-filter', 'aria-label': 'Источник предметов',
    onchange: function (event) { filter = event.target.value; showRows(); },
  }, choices.map(function (choice) { return h('option', { value: choice[0] }, choice[1]); })) : null;
  if (select) select.value = filter;
  var card = dialog('Таблица сокращений', [
    select,
    h('p', { class: 'muted small' },
      'Сокращения видны только в этом браузере. Чтобы вернуть название по умолчанию, очистите поле.'),
    list,
  ], [{ label: 'Сохранить', onClick: saveEdits }], { close: true, cls: 'subjects-dialog' });
  save = card.querySelector('.dialog-buttons button');
  showRows();
  updateSave();
}

function scheduleSettings(app) {
  var teacherMode = app.isTeacher();
  var own = app.chosen();
  var extras = app.extras();
  var marks = teacherMode || !extras.length ? null
    : shortLabels([own ? own.name : ''].concat(extras.map(function (g) { return g.name; })));

  var subs = !teacherMode && own ? subgroupsOf(own.name, app.state.groups || []) : [];
  function groupRow(text, mark, caption, ownMarked, action) {
    return h('div', { class: 'group-setting-row' + (teacherMode ? ' teacher' : '') },
      h('div', { class: 'group-setting-name' },
        h('div', { class: 'group-name-line' },
          h(ownMarked ? 'strong' : 'span', { class: 'group-name-text' }, text),
          caption ? h('div', { class: 'muted small' }, caption) : null),
        mark ? groupMark(mark, ownMarked, text) : null),
      action);
  }
  function groupAction(symbol, label, key, onClick) {
    return h('button', { type: 'button', class: 'icon-button group-action',
      'aria-label': label, title: label, 'data-key': key, onclick: onClick }, icon(symbol));
  }
  function change() { app.go(teacherMode ? 'pick/self' : 'pick'); }
  var group = [groupRow(own ? own.name : 'не выбрано', marks && own ? marks[0] : null,
    teacherMode ? null : 'Основная группа', true,
    teacherMode ? actionButton('Выбрать заново', change) : groupAction('edit', 'Сменить основную группу', 'change-group', change))];
  if (!teacherMode) {
    var added = Object.create(null);
    extras.forEach(function (g, i) { added[g.id] = i; });
    var room = MAX_GROUPS - 1 - extras.length;
    function selectedRow(g, i) {
      return groupRow(g.name, marks ? marks[i + 1] : null, g.gone ? 'Нет в таблице' : null, false,
        groupAction('close', 'Убрать ' + g.name, 'remove:' + g.id, function () { app.removeExtra(g.id); }));
    }
    subs.forEach(function (g) {
      var i = added[g.id];
      if (i != null) {
        group.push(selectedRow(extras[i], i));
        return;
      }
      if (!room) return;
      room--;
      group.push(groupRow(g.name, null, null, false,
        groupAction('add', 'Добавить ' + g.name, 'add:' + g.id, function () { app.addExtras([g]); })));
    });
    extras.forEach(function (g, i) {
      if (!subs.some(function (s) { return s.id === g.id; })) group.push(selectedRow(g, i));
    });
    if (extras.length < MAX_GROUPS - 1) {
      group.push(h('button', { type: 'button', class: 'group-setting-row group-add',
        'data-key': 'add-group', onclick: function () { app.go('pick/extra'); },
      }, h('span', null, 'Добавить группу'), icon('add')));
    }
    if (!extras.length) {
      group.push(h('p', { class: 'muted small' }, 'Пары других групп можно видеть в расписании рядом со своими.'));
    }
  }

  var link = sheetLink(app.saved(), app.now().date, app.server().src_url);
  return h('div', { class: 'schedule-settings' },
    section('Исходная таблица', [
      // Дня нет в ответе (воскресенье, каникулы) — ссылка ведёт на ближайший
      // следующий; у преподавателя — колонка группы первой пары, без пар —
      // только строка дня (sheetLink).
      h('p', null, 'Ваше устройство обращается к серверу каждый час и при каждом открытии, ' +
        'забирая разобранные данные таблицы. Также можно открыть таблицу на своей группе и ' +
        'текущем дне кнопкой ниже.'),
      link ? actionLink('Открыть таблицу колледжа', link, 'natural-action')
        : actionButton('Открыть таблицу колледжа', function () { snackbar('Адрес таблицы ещё не получен от сервера'); }, 'natural-action'),
    ]),
    section(teacherMode ? 'Преподаватель' : 'Группы и подгруппы', group),
    section('Названия предметов', [
      switchLine('Короткие названия предметов', app.shortSubjects(), app.setShortSubjects,
        'Короткие имена вместо длинных: например, «Алгоритмы» вместо «Основы алгоритмизации ' +
        'и программирования».'),
      app.shortSubjects() || Object.keys(app.subjectShorts()).length ? [
        actionButton('Таблица сокращений', function () { openSubjects(app); }, 'natural-action', 'subject-table'),
      ] : null,
    ]));
}

function siteSettings(app) {
  var install = app.installPrompt();
  var ios = isIos();
  var android = !ios && isAndroid();

  var installBlock = standalone() || (!install && !ios && !android) ? null : [
    h('div', { class: 'setting-sub' }, 'Значок на экране'),
    h('p', null, 'Сайт можно открыть значком с домашнего экрана, как приложение.'),
    install ? actionButton('Добавить значок', app.install) : null,
    // На iOS 26 кнопки «Поделиться» на панели по умолчанию нет — она в
    // меню «•••» у адреса.
    !install && ios ? h('p', null, 'В Safari: кнопка «Поделиться» — на панели или в меню «•••» у ' +
      'адреса → «На экран „Домой“»; «Открыть как веб-приложение» не выключайте.') : null,
    !install && android ? h('p', null, 'Меню браузера → «Добавить на главный экран».') : null,
  ];
  var androidBlock = ios ? null : [
    h('div', { class: 'setting-sub' }, 'Приложение для Android'),
    h('p', null, 'Виджеты на домашнем экране, напоминания о парах и уведомления об отменах и заменах.'),
    h('div', { class: 'about-actions' },
      actionLink('Скачать', '/download/latest.apk'),
      actionLink('Как поставить', REPO + '/blob/master/docs/install.md')),
  ];

  return h('div', null,
    section('Оформление', [
      segmented([['Системная', 'system'], ['Тёмная', 'dark'], ['Светлая', 'light']], app.theme(), app.setTheme),
      viceToggle(app),
      glassToggle(app),
      h('div', { class: 'appearance-options' },
        switchLine('Компактный вид', app.compact(), app.setCompact,
          'Тесные карточки: время и место с преподавателем в одну строку. ' +
          'Включается сам, если экран у́же 360 px.')),
    ]),
    section('О сайте', [
      h('p', null, 'Неофициальный сайт для студентов и преподавателей НГОК.'),
      installBlock,
      androidBlock,
      h('div', { class: 'about-actions' },
        actionLink('Новости в Telegram', 'https://t.me/kogda_para_news'),
        actionLink('Новости во ВКонтакте', 'https://vk.com/kogda_para_nsk'),
        actionLink('Написать автору', 'https://t.me/toomonn'),
        actionButton([icon('share'), 'Поделиться'], share, null, 'share')),
      h('div', { class: 'about-details' },
        disclosure('Код и диагностика', 'site-diagnostics',
          h('div', { class: 'about-actions' },
            actionLink('Исходный код', REPO),
            actionLink('GitHub автора', 'https://github.com/tomon-one'),
            actionButton('Сведения для отчёта', app.showReport, null, 'report')))),
      h('p', { class: 'muted small' }, 'Версия ' + VERSION + (CHANNEL === 'tested' ? ' tested' : '') + ', сборка ' + build()),
      h('p', { class: 'signature' }, 'Создано Tomon'),
      h('p', { class: 'signature' }, 'Собрано задолго до рассвета'),
    ]));
}

function beforeFirstClass() {
  return section('Перед первой парой', ['Во сколько выйти', 'Пропускать гимн'].map(function (label) {
    return h('div', { class: 'upcoming-setting', 'aria-disabled': 'true' },
      h('span', null, label), h('span', { class: 'upcoming-tag' }, 'скоро, 2027'));
  }));
}

export function settingsScreen(app) {
  var tabs = {
    schedule: scheduleSettings,
    notifications: function () {
      return h('div', null, app.chosen() ? notifications(app, app.isTeacher())
        : section('Уведомления', h('p', null, 'Сначала выберите группу или себя в расписании.')), beforeFirstClass());
    },
    site: siteSettings,
  };
  var selected = get('settingsTab');
  if (!Object.prototype.hasOwnProperty.call(tabs, selected)) selected = 'schedule';
  var order = Object.keys(tabs);
  var panes = {};
  panes[selected] = tabs[selected](app);
  var content = h('main', { class: 'content cards' }, panes[selected]);
  var navigation = segmented([
    ['Расписание', 'schedule'], ['Уведомления', 'notifications'], ['Сайт', 'site'],
  ], selected, function (tab) {
    if (tab === selected) return;
    var forward = order.indexOf(tab) > order.indexOf(selected);
    panes[selected].hidden = true;
    selected = tab;
    set('settingsTab', tab);
    if (!panes[tab]) {
      panes[tab] = tabs[tab](app);
      content.appendChild(panes[tab]);
    }
    var pane = panes[tab];
    pane.hidden = false;
    pane.classList.remove('settings-pane-forward', 'settings-pane-back');
    fitLabels(pane);
    window.scrollTo(0, 0);
    pane.classList.add(forward ? 'settings-pane-forward' : 'settings-pane-back');
  });
  navigation.setAttribute('aria-label', 'Разделы настроек');
  return h('div', { class: 'screen settings' },
    h('header', { class: 'settings-head' },
      h('div', { class: 'topbar' },
        h('button', { type: 'button', class: 'icon-button', 'aria-label': 'Назад', onclick: app.back }, icon('back')),
        h('h1', { class: 'topbar-title' }, 'Настройки')),
      h('div', { class: 'content settings-tabs' }, navigation)),
    content);
}
