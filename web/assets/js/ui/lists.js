// Списки групп и преподавателей: выбор себя (PickerScreen.kt) и чужие расписания во вкладке (TeacherScreen.kt).

import { h, clear, icon, actionButton, externalLink, spinner, searchField } from './dom.js';
import { lettered, queryMatcher } from '../search.js';
import { plural } from '../time.js';
import { ordinalGroup } from '../format.js';

var TELEGRAM = 'https://t.me/toomonn';

function listEnd(count, teachers) {
  var total = teachers ? plural(count, 'преподаватель', 'преподавателя', 'преподавателей')
    : plural(count, 'группа', 'группы', 'групп');
  return h('p', { class: 'list-end' }, 'Всё. ' + total + '.');
}

function findRows(list, query) {
  if (!query) return list;
  var matches = queryMatcher(query);
  return list.filter(function (r) { return matches(r.name); });
}

/** Список не загрузился — куда написать, повтор и сведения для отчёта. */
function loadFailed(app, what) {
  return h('div', { class: 'load-failed' },
    h('p', null, what + (app.state.listsBusy ? ' не загрузился: сервер занят. Попробуйте через минуту или напишите автору в Telegram:'
      : ' не загрузился. Проверьте интернет или напишите автору в Telegram:')),
    externalLink('@toomonn', TELEGRAM, 'link strong'),
    h('div', null, actionButton('Повторить', function () { app.loadLists(true); })),
    h('button', { type: 'button', class: 'text-link', 'data-key': 'report', onclick: app.showReport }, 'Сведения для отчёта'));
}

/** Строка смены роли — первой строкой списка, такой же заметной, как остальные. */
function roleRow(text, onClick) {
  return h('button', { type: 'button', class: 'role-row', onclick: onClick },
    h('span', null, text), h('span', { class: 'chevron', 'aria-hidden': 'true' }, '›'));
}

function letteredList(results, rows, renderRow) {
  lettered(rows, function (r) { return r.name; }).forEach(function (section) {
    results.appendChild(h('div', { class: 'letter-section' },
      h('h3', { class: 'letter' }, section.letter),
      h('div', { class: 'list-card' }, section.rows.map(renderRow))));
  });
}

/**
 * Экран выбора: группы (`mode` = 'group' или 'extra' — ещё одна к своей) или
 * себя ('self').
 */
export function pickerScreen(app, mode) {
  var self = mode === 'self';
  var extra = mode === 'extra';
  // «Вторая группа», «Третья группа»: какой по счёту она встанет в значках у пар.
  var title = self ? 'Найдите себя в списке'
    : extra ? ordinalGroup(app.extras().length + 2) : 'Выберите группу';
  var key = 'pick-' + mode;
  var results = h('div', { class: 'results' });

  function fill() {
    clear(results);
    var list = self ? app.state.teachers : app.state.groups;
    if (list == null) {
      results.appendChild(spinner());
      return;
    }
    if (!list.length) {
      results.appendChild(loadFailed(app, self ? 'Список преподавателей' : 'Список групп'));
      return;
    }
    // Своя и уже выбранные — не в списке: дважды одну не показываем.
    if (extra) {
      var own = app.chosen();
      var taken = app.extras();
      list = list.filter(function (r) {
        return (!own || r.id !== own.id) && !taken.some(function (g) { return g.id === r.id; });
      });
    }
    var query = (app.state.queries[key] || '').trim();
    var found = findRows(list, query);
    if (!found.length) results.appendChild(h('p', { class: 'nothing' }, 'Ничего не нашлось'));
    // Приложением пользуются и преподаватели: им нужна не группа, а своё расписание.
    if (mode === 'group') results.appendChild(roleRow('Я преподаватель', function () { app.go('pick/self', true); }));
    if (self) results.appendChild(roleRow('Я студент', function () { app.go('pick', true); }));
    letteredList(results, found, function (row) {
      return h('button', { type: 'button', class: 'list-row', 'data-key': 'pick:' + row.id,
        onclick: function () { app.pick(mode, row); } }, row.name);
    });
    if (!query) results.appendChild(listEnd(list.length, self));
  }
  fill();

  return h('div', { class: 'screen picker' },
    h('header', { class: 'topbar' },
      app.canGoBack() ? h('button', { type: 'button', class: 'icon-button', 'aria-label': 'Назад', onclick: app.back }, icon('back')) : null,
      h('h1', { class: 'topbar-title' }, title)),
    h('div', { class: 'search-wrap' }, searchField(app, key, self ? 'Поиск по фамилии' : 'Поиск по названию', fill)),
    results);
}

/**
 * Чужие расписания во вкладке: преподаватели (`kind` = 'teachers') или группы
 * ('groups'). Закреплённые — отдельно сверху, сам преподаватель — над всеми.
 */
export function othersList(app, kind, selfId) {
  var teachers = kind === 'teachers';
  var key = 'others-' + kind;
  var results = h('div', { class: 'results' });
  var popped = null;

  function fill() {
    clear(results);
    var list = teachers ? app.state.teachers : app.state.groups;
    if (list == null) {
      results.appendChild(spinner());
      return;
    }
    if (!list.length) {
      results.appendChild(h('p', { class: 'nothing' },
        (teachers ? 'Список преподавателей' : 'Список групп') + (app.state.listsBusy
          ? ' не загрузился: сервер занят. Через минуту нажмите ⟳ вверху.'
          : ' не загрузился. Проверьте интернет и нажмите ⟳ вверху.')));
      return;
    }
    var query = (app.state.queries[key] || '').trim();
    var found = findRows(list, query);
    var pins = new Set(app.pinned(kind));
    var self = null;
    var favourites = [];
    var others = [];
    found.forEach(function (r) {
      if (r.id === selfId) self = r;
      else if (pins.has(r.id)) favourites.push(r);
      else others.push(r);
    });

    function row(item) {
      var on = pins.has(item.id);
      return h('div', { class: 'pin-row' },
        h('button', { type: 'button', class: 'pin-open', 'data-key': 'open:' + item.id, onclick: function () { app.go(kind + '/' + encodeURIComponent(item.id)); } },
          h('span', null, item.name),
          item === self ? h('span', { class: 'self-mark' }, 'это вы') : null),
        h('button', {
          type: 'button', class: 'pin-star' + (on ? ' on' : '') + (item.id === popped ? ' pop' : ''),
          'aria-pressed': on ? 'true' : 'false', 'aria-label': 'Закрепить наверху списка: ' + item.name,
          'data-key': 'star:' + item.id,
          onclick: function () {
            app.togglePin(kind, item.id);
            popped = item.id;
            fill();
            popped = null;
            // Список перестроен — фокус на ту же звезду, а не на body.
            // Без прокрутки: снятая звезда переезжает вниз списка, и страница
            // уехала бы за ней.
            var star = results.querySelector('[data-key="star:' + item.id + '"]');
            if (star) {
              try { star.focus({ preventScroll: true }); } catch (e) { star.focus(); }
            }
          },
        }, on ? '★' : '☆'));
    }

    if (self) {
      results.appendChild(h('h3', { class: 'section-title' }, 'Ваше расписание'));
      results.appendChild(row(self));
    }
    if (favourites.length) {
      results.appendChild(h('h3', { class: 'section-title' }, 'Закреплённые'));
      favourites.forEach(function (r) { results.appendChild(row(r)); });
    }
    if (!found.length) results.appendChild(h('p', { class: 'nothing' }, 'Ничего не нашлось'));
    if (others.length && (self || favourites.length)) {
      results.appendChild(h('h3', { class: 'section-title' }, teachers ? 'Другие преподаватели' : 'Другие группы'));
    }
    // Одна карточка на букву, как в «Найдите себя».
    letteredList(results, others, row);
    if (!query) results.appendChild(listEnd(list.length, teachers));
  }
  fill();

  return h('div', { class: 'others' },
    h('div', { class: 'search-wrap' },
      searchField(app, key, teachers ? 'Поиск по фамилии' : 'Поиск по названию группы', fill)),
    results);
}
