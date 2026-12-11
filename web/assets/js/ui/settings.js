// Настройки (SettingsScreen.kt) — без того, чего у сайта нет: виджетов, работы
// в фоне и обновления приложения. Разделы: «Исходная таблица», «Группы и
// подгруппы», «Оформление», «Уведомления», «О сайте». Раздел уведомлений —
// notifications.js.

import { h, icon, actionButton, actionLink, externalLink, snackbar, standalone, isIos, isAndroid, dialog, closeDialog, copyText, section } from './dom.js';
import { sheetLink } from '../format.js';
import { MAX_GROUPS, shortLabels, subgroupsOf, withoutCredit } from '../schedule.js';
import { groupMark } from './days.js';
import { notifications } from './notifications.js';
import { VERSION, build } from '../version.js';
import { CHANNEL } from '../store.js';
import { capitalize, viceActive, viceAvailable } from '../time.js';

/**
 * Плашка «Стекла»: превью темы, название,
 * пояснение и выключатель; нажимается целиком.
 */
function glassToggle(app) {
  var input = h('input', { type: 'checkbox', role: 'switch', class: 'switch', 'aria-label': 'Стекло' });
  input.checked = app.glass();
  input.addEventListener('change', function () { app.setGlass(input.checked); });
  return h('label', { class: 'glass-toggle' },
    h('span', { class: 'glass-preview', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
    h('span', { class: 'glass-text' },
      h('span', { class: 'glass-name' }, 'Стекло'),
      h('span', { class: 'glass-note' },
        'Почти как Liquid Glass на iPhone.')),
    input);
}

/**
 * Плашка «Vice»: квадрат заката с галочкой, название с меткой срока и
 * пояснение; нажимается целиком. После срока плашки нет.
 */
function viceToggle(app) {
  var now = app.now();
  if (!viceAvailable(now)) return null;
  var input = h('input', { type: 'checkbox', role: 'switch', class: 'switch', 'aria-label': 'Vice' });
  input.checked = viceActive(app.vice(), now);
  input.addEventListener('change', function () { app.setVice(input.checked); });
  return h('label', { class: 'vice-toggle' },
    input,
    h('span', { class: 'vice-preview', 'aria-hidden': 'true' }, h('span', { class: 'vice-check' })),
    h('span', { class: 'vice-text' },
      h('span', { class: 'vice-name' }, 'Vice', h('span', { class: 'badge' }, 'до 1 января')),
      h('span', { class: 'vice-note' },
        'Тёплый свет города, где не бывает зимы.')));
}

function segmented(options, selected, onPick) {
  var group = h('div', { class: 'segmented', role: 'radiogroup' });
  options.forEach(function (o) {
    var on = o[1] === selected;
    group.appendChild(h('button', {
      type: 'button', role: 'radio', 'aria-checked': on ? 'true' : 'false',
      class: 'segment' + (on ? ' on' : ''),
      onclick: function (e) {
        var buttons = group.querySelectorAll('.segment');
        for (var i = 0; i < buttons.length; i++) {
          var mine = buttons[i] === e.currentTarget;
          buttons[i].classList.toggle('on', mine);
          buttons[i].setAttribute('aria-checked', mine ? 'true' : 'false');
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

/** Выключатель строкой: тот же вид, что у «Стекла», но без картинки. */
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
      return filter === 'all' ? item.source !== null : (item.source || 'unknown') === filter;
    });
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

export function settingsScreen(app) {
  var teacherMode = app.isTeacher();
  var own = app.chosen();
  var extras = app.extras();
  var byName = app.groupsByName();
  // С другими группами у каждой — её значок, как под временем пар: номер или
  // короткое название.
  var marks = teacherMode || !extras.length ? null
    : byName ? shortLabels([own ? own.name : ''].concat(extras.map(function (g) { return g.name; })))
      : extras.concat([null]).map(function (g, i) { return String(i + 1); });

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
    } else {
      // Названия или номера под временем пар.
      group.push(h('div', { class: 'setting-sub' }, 'Подписи у пар'));
      group.push(segmented([['Названия', 'names'], ['Номера', 'numbers']], byName ? 'names' : 'numbers',
        function (value) { app.setGroupsByName(value === 'names'); }));
      // Что значат значки — здесь, где их выбирают.
      group.push(h('p', { class: 'muted small' },
        'Под часами пары — группы, у которых она есть: ваша закрашена, остальные более бледные. ' +
        'Пары, которых у вашей группы нет, — на сером фоне.'));
    }
  }

  var link = sheetLink(app.saved(), app.now().date, app.server().src_url);
  var install = app.installPrompt();
  var ios = isIos();
  var android = !ios && isAndroid();

  // Своё у сайта и о сайте — в последней карточке: значок и сборка для Android.
  // Только во вкладке браузера: открытому значком он ни к чему. Есть кнопка
  // браузера — она вместо шагов; шаги — для этого телефона, а на компьютере без
  // кнопки раздела нет.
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
  // На айфоне его не поставить.
  var androidBlock = ios ? null : [
    h('div', { class: 'setting-sub' }, 'Приложение для Android'),
    h('p', null, 'Виджеты на домашнем экране, напоминания о парах и уведомления об отменах и заменах.'),
    h('div', { class: 'about-actions' },
      actionLink('Скачать', '/download/latest.apk'),
      actionLink('Как поставить', REPO + '/blob/master/docs/install.md')),
  ];

  var tabs = {
    schedule: h('div', null,
      section(teacherMode ? 'Преподаватель' : 'Группы и подгруппы', group),
      section('Названия предметов', [
        switchLine('Короткие названия предметов', app.shortSubjects(), app.setShortSubjects,
          'Короткие имена вместо длинных: например, «Алгоритмы» вместо «Основы алгоритмизации ' +
          'и программирования».'),
        app.shortSubjects() || Object.keys(app.subjectShorts()).length ? [
          actionButton('Таблица сокращений', function () { openSubjects(app); }, null, 'subject-table'),
        ] : null,
      ]),
      section('Исходная таблица', [
        // Дня нет в ответе (воскресенье, каникулы) — ссылка ведёт на ближайший
        // следующий; у преподавателя — колонка группы первой пары, без пар —
        // только строка дня (sheetLink).
        h('p', null, 'Ваше устройство обращается к серверу каждый час и при каждом открытии, ' +
          'забирая разобранные данные таблицы. Также можно открыть таблицу на своей группе и ' +
          'текущем дне кнопкой ниже.'),
        link ? actionLink('Открыть таблицу колледжа', link)
          : actionButton('Открыть таблицу колледжа', function () { snackbar('Адрес таблицы ещё не получен от сервера'); }),
      ])),
    notifications: h('div', null, own ? notifications(app, teacherMode)
      : section('Уведомления', h('p', null, 'Сначала выберите группу или себя в расписании.'))),
    site: h('div', null,
      section('Оформление', [
        segmented([['Системная', 'system'], ['Тёмная', 'dark'], ['Светлая', 'light']], app.theme(), app.setTheme),
        // «Vice» и «Стекло» вместе не работают: при включённой «Vice» плашки
        // стекла нет, а его флаг в хранилище не трогается.
        viceToggle(app),
        viceActive(app.vice(), app.now()) ? null : glassToggle(app),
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
        h('details', { class: 'about-details' },
          h('summary', null, 'Код и диагностика'),
          h('div', { class: 'about-actions' },
            actionLink('Исходный код', REPO),
            actionLink('GitHub автора', 'https://github.com/tomon-one'),
            actionButton('Сведения для отчёта', app.showReport, null, 'report'))),
        h('p', { class: 'muted small' }, 'Версия ' + VERSION + (CHANNEL === 'tested' ? ' tested' : '') + ', сборка ' + build()),
        h('p', { class: 'signature' }, 'Создано Tomon'),
        h('p', { class: 'signature' }, 'Собрано задолго до рассвета'),
      ])),
  };
  var selected = app.state.settingsTab || 'schedule';
  function showTab(tab) {
    Object.keys(tabs).forEach(function (name) { tabs[name].hidden = name !== tab; });
  }
  showTab(selected);
  var navigation = segmented([
    ['Расписание', 'schedule'], ['Уведомления', 'notifications'], ['Сайт', 'site'],
  ], selected, function (tab) {
    app.state.settingsTab = tab;
    showTab(tab);
    window.scrollTo(0, 0);
  });
  navigation.setAttribute('aria-label', 'Разделы настроек');
  return h('div', { class: 'screen settings' },
    h('header', { class: 'settings-head' },
      h('div', { class: 'topbar' },
        h('button', { type: 'button', class: 'icon-button', 'aria-label': 'Назад', onclick: app.back }, icon('back')),
        h('h1', { class: 'topbar-title' }, 'Настройки')),
      h('div', { class: 'content settings-tabs' }, navigation)),
    h('main', { class: 'content cards' }, tabs.schedule, tabs.notifications, tabs.site));
}
