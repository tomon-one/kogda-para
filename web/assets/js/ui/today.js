// Главный экран с вкладками и расписаниями групп и преподавателей (TodayScreen.kt, TeacherScreen.kt).

import { h, icon, actionButton, actionLink, dialog, closeDialog, spinner, shiftBack, standalone, isIos, installKind, loadFailed, segmented, sectionView } from './dom.js';
import { dayCards } from './days.js';
import { comparisonView } from './compare.js';
import { othersList } from './lists.js';
import { weekStrip } from './week.js';
import { assessment, formatCheckedAt, formatDurationLong, formatFetchedAt, formatSince, plural, sinceShort, tallySince } from '../time.js';
import { sheetLink } from '../format.js';
import { STATUS_UNREACHABLE, STATUS_EDITING, openingDate } from '../repo.js';
import { teacherNow } from '../schedule.js';
import { isSection, tabOrder } from '../state.js';

var CHANNEL_URL = 'https://t.me/kogda_para_news';

/** Оценка времени загрузки таблицы для счётчика сэкономленного времени. */
var SHEET_SECONDS = 8;

export function mainScreen(app) {
  var teacherMode = app.isTeacher();
  var own = app.chosen();
  var route = app.route;
  // Личное расписание открывается на вкладке, соответствующей выбранной роли.
  var tab = isSection(route.kind) ? route.kind
    : route.kind === 'teachers' ? 'teachers'
    : route.kind === 'groups' ? 'students'
    : teacherMode ? 'teachers' : 'students';
  // Для каждой роли сохраняется свой путь на вкладке. Переход из «Пересдач» к преподавателю его не меняет.
  var viaRetakes = route.kind === 'teachers' && route.id && app.state.viaRetakes === route.id;
  if (!viaRetakes) {
    app.state.viaRetakes = null;
    app.state.opened[teacherMode + tab] = route.kind ? route.kind + (route.id ? '/' + route.id : '') : '';
  }

  app.loadRetakes(false);
  app.loadExams(false);
  var now = app.now();
  var session = assessment(app.state.exams, app.state.retakes, now.date);
  app.state.assessment = session;
  var live = session.live;
  // Календарь нужен только при наличии дней в расписании.
  var view = !route.kind && !teacherMode ? comparisonView(app, now.date) : null;
  var comparison = view && view.comparison;
  var picker = view && view.picker;
  var schedule = route.kind ? null : comparison ? comparison.main : app.shown();
  var ownDays = comparison ? comparison.days : schedule && schedule.days;
  var strip = ownDays && ownDays.length ? weekStrip(app.scrollTarget(), now.date) : null;
  if (strip && picker) {
    strip.classList.add('with-comparison');
    strip.appendChild(picker);
  }
  // В компактном режиме при прокрутке закреплены только шапка и календарь.
  // В обычном режиме в шапку входят и вкладки.
  var compact = app.compact();
  var firstRow = tabs(app, tab, teacherMode);
  var head = h('div', { class: 'head' }, topbar(app, own), channelPlate(app),
    compact ? null : firstRow,
    live && !compact ? secondTabs(app, tab, session) : null);
  var content = h('main', { class: 'content' }, strip ? null : picker);
  // При открытии у выбранного дня ряд разделов остаётся видимым до прокрутки вниз.
  // Внутри самих разделов он нужен постоянно для переключения.
  var row = live && !compact ? null : secondTabs(app, tab, session);
  // При просмотре группы или преподавателя ряд разделов закреплён над именем.
  if (row && !compact && route.kind && route.id) {
    head.appendChild(row);
    row = null;
  }
  var rowStays = isSection(tab);
  if (row && !compact && (strip || rowStays)) row.classList.add('float');
  if (row && !compact && rowStays) row.classList.add('stays');
  // Календарь закрепляется под шапкой.
  var screen = h('div', { class: 'screen main' + (teacherMode && !route.kind ? ' with-bottom' : '') },
    head, compact ? [firstRow, row] : row, strip, content);

  // Предупреждения о сбое или пропаже расписания нужны на всех вкладках, в том числе при просмотре других групп.
  if (route.kind && !route.id) {
    var top = plates(app);
    if (top) content.appendChild(top);
  }
  if (route.kind && route.id) {
    // Имя включено в шапку для общего слоя размытия.
    var box = chosenView(app, route.kind, route.id);
    head.appendChild(box.querySelector('.chosen-head'));
    if (box.querySelector('[data-day]')) screen.insertBefore(weekStrip(now.date, now.date), content);
    content.appendChild(box);
  } else if (route.kind === 'teachers') {
    if (teacherMode) {
      content.appendChild(h('div', { class: 'back-row' },
        h('button', { type: 'button', class: 'text-button', onclick: app.toOwn },
          'Вернуться к своему расписанию')));
    }
    content.appendChild(othersList(app, 'teachers', teacherMode && own ? own.id : null));
  } else if (route.kind === 'groups') {
    content.appendChild(othersList(app, 'groups', null));
  } else if (tab === 'rooms') {
    content.appendChild(sectionView(app, tab));
  } else if (isSection(tab)) {
    var other = tab === 'exams' ? app.state.retakes : app.state.exams;
    var shown = app.state[tab];
    if (shown && shown.rows && !shown.rows.length && other && other.rows && !other.rows.length) {
      content.appendChild(explanation('Графиков пока нет', 'В таблице колледжа пока нет экзаменов и пересдач.'));
    } else {
      if (!other || !other.rows || other.rows.length) {
        var pickerTabs = segmented([['Экзамены', 'exams'], ['Пересдачи', 'retakes']], tab, function (next) {
          if (next !== tab) app.go(next, true);
        });
        pickerTabs.setAttribute('aria-label', 'Графики аттестации');
        content.appendChild(pickerTabs);
      }
      content.appendChild(sectionView(app, tab));
    }
  } else {
    ownView(app, content, comparison, schedule);
    if (teacherMode) {
      // Личное расписание преподавателя открывается сразу, список остальных доступен по кнопке.
      screen.appendChild(h('div', { class: 'bottom-bar' },
        h('button', { type: 'button', class: 'text-button', onclick: function () { app.go('teachers'); } },
          'Посмотреть других преподавателей')));
    }
  }
  return screen;
}

/** Причина ошибки используется и для индикатора, и для экранного диктора. При успехе результат — null. */
export function refreshLabel(app) {
  if (app.state.refreshFailed) return 'Не удалось обновить расписание';
  if (app.state.partial) {
    return app.state.partial.length === 1 ? 'Не обновилась группа ' + app.state.partial[0]
      : 'Не обновились группы ' + app.state.partial.join(', ');
  }
  if (app.gone()) return app.isTeacher() ? 'Вас нет в таблице' : 'Группы нет в таблице';
  var status = app.server().status;
  if (status === STATUS_UNREACHABLE) return 'Сервер расписания не отвечает';
  if (status === STATUS_EDITING) return 'Колледж правит таблицу';
  if (app.serverBroken()) return 'Сервер не смог обновить расписание';
  return null;
}

/**
 * Строка состояния показывает время проверки таблицы на сервере или начало сбоя.
 * Если этих данных нет, fetchedAt указывает время последней проверки в браузере.
 */
export function serviceLine(app) {
  var server = app.server();
  if (server.status === 'ok' && server.checked) {
    var ms = Date.parse(server.checked);
    if (!isNaN(ms)) return 'Последняя проверка на сервере: ' + formatCheckedAt(ms, true);
  }
  if (server.status === STATUS_EDITING) {
    var edited = sinceShort(server.since);
    if (edited) return 'Колледж правит таблицу ' + edited;
  }
  if (server.status === 'stale') {
    var broken = sinceShort(server.since);
    if (broken) return 'Сервер не читает таблицу ' + broken;
  }
  return formatFetchedAt(app.fetchedAt());
}

function topbar(app, own) {
  var title = h('h1', { class: 'topbar-title name' }, own ? own.name : '');
  onLongPress(title, function () { showTally(app); });

  return h('header', { class: 'topbar' },
    h('div', { class: 'title-block' },
      title,
      h('div', { class: 'fetched' }, serviceLine(app))),
    refreshButton(app),
    h('button', {
      type: 'button', class: 'icon-button', 'aria-label': 'Настройки', title: 'Настройки',
      onclick: function () { app.go('settings'); },
    }, icon('settings')));
}

/** redrawRefresh в render.js обновляет кнопку отдельно. Перерисовка всего экрана во время анимации может прервать нажатие. */
export function refreshButton(app) {
  var s = app.state;
  var broken = refreshLabel(app);
  var spinning = s.spinning || s.spinningDown;
  var refreshIcon;
  var label;
  if (s.flash) {
    // Полученный ответ может содержать устаревшие данные. Тогда вместо галочки нужна отметка об ошибке.
    refreshIcon = icon(broken ? 'close' : 'check');
    label = broken || 'Расписание обновлено';
    var since = Date.now() - s.flashAt;
    if (since < 320) {
      refreshIcon.classList.add('pop');
      shiftBack(refreshIcon, since);
    }
  } else {
    refreshIcon = icon('refresh', spinning ? 'spin' : '');
    if (spinning) refreshIcon.style.setProperty('--spin-shift', -((Date.now() - s.spinStart) % 450) + 'ms');
    label = 'Обновить расписание';
  }
  // aria-disabled с проверкой нажатия позволяет сохранить фокус клавиатуры во время обновления.
  return h('button', {
    type: 'button', class: 'icon-button', 'aria-label': label, title: label, 'data-key': 'refresh',
    'aria-disabled': spinning ? 'true' : null,
    onclick: function () { if (!spinning) app.refresh(true, true); },
  }, refreshIcon);
}

var TAB_NAMES = {
  students: 'Студентам', teachers: 'Преподавателям', rooms: 'Аудитории',
};

/** Дополнительные атрибуты нужны для подсветки вкладки с опубликованным графиком. */
function tabButton(tab, on, onclick, extra, title) {
  return h('button', Object.assign({
    type: 'button', class: 'tab' + (on ? ' on' : ''), 'aria-current': on ? 'page' : null, 'data-key': 'tab:' + tab,
    onclick: function () { if (!on) onclick(); },
  }, extra || {}), h('span', { class: 'tab-label' }, title || TAB_NAMES[tab]));
}

function tabs(app, current, teacherMode) {
  return h('nav', { class: 'tabs', 'aria-label': 'Разделы' }, tabOrder(teacherMode).map(function (tab) {
    return tabButton(tab, tab === current, function () {
      // Вкладка восстанавливает последний открытый путь (TodayScreen.kt).
      // При первом открытии доступны личное расписание на своей вкладке и список на соседней.
      var mine = teacherMode ? tab === 'teachers' : tab === 'students';
      var opened = app.state.opened[teacherMode + tab];
      var path = opened != null ? opened : mine ? '' : teacherMode ? 'groups' : 'teachers';
      app.state.restoreTop = app.state.openedTop[path] || null;
      app.openTab(path);
    });
  }));
}

function secondTabs(app, current, session) {
  var selected = current === 'retakes' || current === 'exams';
  var label = session.title + ' — график опубликован';
  var extra = session.live ? { class: 'tab live' + (selected ? ' on' : ''), title: label, 'aria-label': label } : null;
  return h('nav', { class: 'tabs soon', 'aria-label': 'Другие разделы' },
    tabButton('assessment', selected, function () { app.go(session.first); }, extra, session.title),
    tabButton('rooms', current === 'rooms', function () { app.go('rooms'); }));
}

/**
 * После выбора расписания в шапке появляется ссылка на канал.
 * Переход по ссылке или закрытие плашки отключает её повторный показ.
 */
function channelPlate(app) {
  if (!app.chosen() || app.channelSeen()) return null;
  var channel = actionLink('Открыть канал', CHANNEL_URL);
  channel.addEventListener('click', function () { app.setChannelSeen(); });
  return h('div', { class: 'plate' },
    h('div', { class: 'plate-head' },
      h('div', { class: 'plate-title' }, 'Канал новостей'),
      h('button', { type: 'button', class: 'icon-button dialog-close', 'aria-label': 'Закрыть',
        onclick: function () { app.setChannelSeen(); } }, icon('close'))),
    h('div', { class: 'plate-text' }, 'У «Когда пара?» есть канал в Telegram: обновления, сбои и их починка.'),
    channel);
}

/** Предупреждения об отсутствии расписания, недоступности сети и состоянии сервера. */
function plates(app) {
  var out = [];
  var own = app.chosen();
  var teacherMode = app.isTeacher();
  if (app.gone()) {
    out.push(h('div', { class: 'plate' },
      h('div', { class: 'plate-title' }, teacherMode ? 'Вас больше нет в таблице' : 'Группы больше нет в таблице'),
      h('div', { class: 'plate-text' }, (teacherMode
        ? 'Имя «' + own.name + '» в таблице записали иначе или убрали. '
        : 'Группу «' + own.name + '» переименовали, разделили или убрали. ') +
        (app.saved() ? 'На экране — последнее, что было.' : 'Выберите заново.')),
      actionButton('Выбрать заново', function () { app.go(teacherMode ? 'pick/self' : 'pick'); })));
  }
  // Если дополнительная группа исчезла из таблицы, нужно пояснить отсутствие её пар.
  var goneExtras = teacherMode ? [] : app.extras().filter(function (g) { return g.gone; });
  if (goneExtras.length) {
    var names = goneExtras.map(function (g) { return g.name; });
    var one = names.length === 1;
    out.push(h('div', { class: 'plate' },
      h('div', { class: 'plate-title' }, (one ? 'Группы ' : 'Групп ') + names.join(', ') + ' сейчас нет в таблице'),
      h('div', { class: 'plate-text' }, one
        ? 'Её пары не показываются и вернутся сами, когда она появится. Если её переименовали — выберите заново в настройках.'
        : 'Их пары не показываются и вернутся сами, когда они появятся. Если их переименовали — выберите заново в настройках.'),
      actionButton('Настройки', function () { app.go('settings'); })));
  }
  // Вне сети расписание остаётся доступным без обновлений.
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    out.push(h('div', { class: 'plate' },
      h('div', { class: 'plate-title' }, 'Нет сети'),
      h('div', { class: 'plate-text' }, 'Расписание не обновляется. На экране — последнее, что было скачано.')));
  }
  var server = app.server();
  if (server.status === STATUS_EDITING) {
    // На время редактирования таблицы колледжем достаточно сообщения об ожидании.
    var source = sheetLink(app.saved(), app.now().date, server.src_url);
    out.push(h('div', { class: 'plate' },
      h('div', { class: 'plate-title plate-quiet' }, 'Колледж правит таблицу'),
      h('div', { class: 'plate-text' }, 'Расписание обновится само, когда правка закончится. Пары могли поменяться.'),
      server.since ? h('div', { class: 'plate-since' },
        'С ' + formatSince(server.since) + '. На экране — таблица, какой она была до правки.') : null,
      source ? actionLink('Открыть таблицу колледжа', source) : null));
  } else if (app.serverBroken()) {
    var unreachable = server.status === STATUS_UNREACHABLE;
    var link = sheetLink(app.saved(), app.now().date, server.src_url);
    var receivedAt = unreachable ? app.fetchedAt() : null;
    out.push(h('div', { class: 'plate' },
      h('div', { class: 'plate-title' }, unreachable ? 'Не удалось связаться с сервером' : 'Сбой на сервере'),
      h('div', { class: 'plate-text' },
        (unreachable ? 'Браузер не достучался до сервера. ' : 'Не удалось прочитать таблицу. ') +
        'Пары могли поменяться.'),
      unreachable
        ? receivedAt ? h('div', { class: 'plate-text' },
          'Сохранённое расписание проверено ' + formatCheckedAt(receivedAt) + '.') : null
        : server.since ? h('div', { class: 'plate-since' },
          'Сбой с ' + formatSince(server.since) + '. На экране — таблица, какой она была до сбоя.') : null,
      link ? actionLink('Открыть таблицу колледжа', link) : null));
  }
  return out.length ? h('div', { class: 'plates' }, out) : null;
}

/** Пояснение для пустого расписания или null, если оно не требуется. */
function explainMissing(app, schedule, loading, fallback) {
  // Первый 404 от исправного сервера можно показать сразу, если сохранённых пар нет.
  // Час ожидания защищает уже загруженный снимок от временных изменений в таблице.
  if (!schedule && !loading && fallback !== null && app.goneSuspected() && !app.gone()) {
    var teacherMode = app.isTeacher();
    return explanation(teacherMode ? 'Вас с таким именем нет в таблице' : 'Группы с таким названием нет в таблице',
      teacherMode ? 'Имя в таблице записали иначе или убрали. Найдите себя заново.'
        : 'Её переименовали, разделили или убрали. Выберите заново.', null, false,
      actionButton('Выбрать заново', function () { app.go(teacherMode ? 'pick/self' : 'pick'); }));
  }
  if (!schedule && loading) {
    return explanation('Расписание загружается', 'Обычно это несколько секунд.', null, true);
  }
  if (!schedule) {
    return explanation('Расписание ещё не загружено',
      'Проверьте интернет и нажмите ⟳ вверху. Не помогает — напишите автору в Telegram: @toomonn.');
  }
  if (!(schedule.days || []).length) {
    return explanation('На эти дни расписания нет',
      'Колледж их ещё не выложил — или расписание застряло на сервере. Проверить можно в таблице колледжа.',
      sheetLink(schedule, app.now().date, fallback));
  }
  return null;
}

function explanation(title, text, link, busy, action) {
  return h('div', { class: 'explanation' },
    busy ? h('div', { class: 'spinner', role: 'progressbar', 'aria-label': 'Загрузка' }) : null,
    h('h2', null, title),
    h('p', null, text),
    link ? actionLink('Открыть таблицу колледжа', link) : null,
    action || null);
}

function ownView(app, content, comparison, schedule) {
  var platesEl = plates(app);
  var missing = comparison && comparison.days.length ? null
    : explainMissing(app, schedule, app.state.refreshing, app.server().src_url);
  if (missing) {
    if (platesEl) content.appendChild(platesEl);
    content.appendChild(missing);
  } else {
    // Расписания дополнительных групп объединяются с основным только для отображения.
    content.appendChild(dayCards(schedule, app.now(), platesEl, app.scrollTarget(), comparison));
  }
  var bar = installBar(app);
  if (bar) content.appendChild(bar);
}

/** Под личным расписанием доступна кнопка установки или инструкция для iOS. */
function installBar(app) {
  var kind = installKind(standalone(), !!app.installPrompt(), isIos());
  if (!kind) return null;
  return h('div', { class: 'install-bar' },
    kind === 'prompt' ? actionButton('Установить', app.install, null, 'install') : null,
    kind === 'ios' ? h('p', { class: 'install-note' },
      'В Safari — «Поделиться» (на панели или в «•••» у адреса) → «На экран „Домой“».') : null,
    h('button', { type: 'button', class: 'text-button', onclick: function () { app.go('settings'); } }, 'Настройки'));
}

function chosenView(app, kind, id) {
  var other = app.state.other;
  var platesEl = plates(app);
  var ready = other && other.kind === kind && other.id === id;
  var list = kind === 'teachers' ? app.state.teachers : app.state.groups;
  var known = (list || []).find(function (x) { return x.id === id; });
  var name = known ? known.name : ready && other.schedule ? other.schedule.gn : '';
  var box = h('div', { class: 'chosen' },
    h('div', { class: 'chosen-head' },
      h('div', { class: 'chosen-title' },
        h('h2', { class: 'chosen-name' }, name)),
      h('button', { type: 'button', class: 'text-button', onclick: function () { app.toList(kind); } }, 'К списку')));
  if (!ready || other.loading) {
    box.appendChild(spinner());
  } else if (other.notFound) {
    // При HTTP 404 ссылка могла устареть, хотя связь с сервером есть.
    box.appendChild(explanation(kind === 'teachers' ? 'Такого преподавателя нет в таблице' : 'Такой группы нет в таблице',
      'Ссылка устарела или название в таблице поменяли. Найдите в списке.'));
  } else if (!other.schedule) {
    box.appendChild(h('p', { class: 'nothing' }, other.answered
      ? 'Расписание не загрузилось. Сервер не смог его отдать. Повторите позже.'
      : 'Расписание не загрузилось. Проверьте интернет и нажмите ⟳ вверху.'));
  } else {
    var missing = explainMissing(app, other.schedule, false, null);
    if (other.failed) box.appendChild(h('p', { class: 'nothing' }, 'Не обновилось — на экране прежнее.'));
    // Текущая занятость видна без прокрутки к сегодняшнему дню.
    if (!missing && kind === 'teachers') {
      var line = teacherNow(other.schedule, app.now());
      if (line) {
        box.appendChild(h('div', { class: 'card teacher-now' },
          h('div', { class: 'teacher-now-line' }, line),
          h('div', { class: 'teacher-now-note' }, 'По расписанию — перемен и уходов не знаем.')));
      }
    }
    // Предупреждения предшествуют выбранному дню. Вечером это может быть уже завтра.
    box.appendChild(missing || dayCards(other.schedule, app.now(), platesEl, openingDate(other.schedule)));
  }
  if (platesEl && !platesEl.parentNode) box.insertBefore(platesEl, box.children[1] || null);
  return box;
}

// ——— счёт ответов ———

/** Скрытый счётчик открывается долгим нажатием на заголовок и оценивает сэкономленное время. */
function showTally(app) {
  var tally = app.tally();
  var total = tally.opens;
  var seconds = total * SHEET_SECONDS;
  var spent = seconds < 60 ? plural(seconds, 'секунду', 'секунды', 'секунд')
    : formatDurationLong(Math.floor(seconds / 60));
  dialog('Таблицу вы не открывали', [
    h('p', { class: 'tally-number' }, plural(total, 'раз', 'раза', 'раз')),
    h('p', null, 'Столько раз вместо неё ответил сайт.'),
    h('p', null, 'Она грузится ' + SHEET_SECONDS + ' секунд. Считайте, что ' + spent +
      ' вы потратили на что-то другое.'),
    tally.since ? h('p', { class: 'muted' }, 'Счёт идёт ' + tallySince(tally.since, app.now().date) + '.') : null,
  ], [{ label: 'Ладно', onClick: closeDialog }]);
}

/** Срабатывает при долгом нажатии или щелчке правой кнопкой мыши. */
function onLongPress(el, fire) {
  var timer = null;
  var firedAt = 0;
  function once() {
    cancel();
    // В Android долгое касание может вызвать ещё и contextmenu. Повторный вызов открыл бы второй диалог.
    if (Date.now() - firedAt < 1000) return;
    firedAt = Date.now();
    fire();
  }
  function start() {
    cancel();
    timer = setTimeout(once, 550);
  }
  function cancel() {
    if (timer) clearTimeout(timer);
    timer = null;
  }
  el.addEventListener('touchstart', start, { passive: true });
  el.addEventListener('touchend', cancel);
  el.addEventListener('touchmove', cancel, { passive: true });
  el.addEventListener('touchcancel', cancel);
  el.addEventListener('mousedown', function (e) { if (e.button === 0) start(); });
  el.addEventListener('mouseup', cancel);
  el.addEventListener('mouseleave', cancel);
  el.addEventListener('contextmenu', function (e) {
    e.preventDefault();
    once();
  });
}
