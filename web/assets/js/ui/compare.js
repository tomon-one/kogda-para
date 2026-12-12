import { h, icon, dialog, closeDialog } from './dom.js';
import { addDays, dayTitle, isDate, weekday, weekStart } from '../time.js';
import { DAYS, currentLessonNumber, daysWithGaps, freeDay, isNeighbours, startsFreePair, stateDayText } from '../schedule.js';
import { isCancelled, isOnline, onlineLabel, roomLabel } from '../format.js';
import { same } from '../group-merge.js';

export function groupPicker(own, groups, selected, pick) {
  var current = groups.find(function (group) { return group.id === selected; });
  var label = current ? current.name : 'Общий список';
  var button = h('button', {
    type: 'button', class: 'compare-select', 'aria-haspopup': 'dialog',
    'aria-label': 'Вторая группа: ' + label, 'data-key': 'comparison-group',
    onclick: function () {
      function option(id, name, gone) {
        return h('button', {
          type: 'button', class: 'action natural-action compare-option', 'aria-pressed': id === selected ? 'true' : 'false',
          onclick: function () { closeDialog(); if (id !== selected) pick(id); },
        }, h('span', null, name, gone ? h('small', null, 'Нет в таблице') : null), id === selected ? icon('check') : null);
      }
      dialog('Вторая группа', h('div', { class: 'compare-options' },
        groups.map(function (group) { return option(group.id, group.name, group.gone); }),
        option('', 'Общий список')), [], { close: true, cls: 'compare-dialog' });
    },
  }, h('span', null, label), h('span', { class: 'compare-arrow', 'aria-hidden': 'true' }));
  return h('div', { class: 'compare-picker' },
    h('span', { class: 'compare-pair-label' }, 'Пара'),
    h('div', { class: 'compare-own' }, h('span', null, own), h('span', { class: 'compare-own-badge' }, 'Моя группа')),
    button);
}

export function comparisonDays(main, other, today) {
  var left = new Map(daysWithGaps(main).map(function (day) { return [day.d, day]; }));
  var right = new Map((other ? daysWithGaps(other) : []).map(function (day) { return [day.d, day]; }));
  var from = weekStart(today);
  var to = addDays(from, DAYS);
  var dates = Array.from(new Set(Array.from(left.keys()).concat(Array.from(right.keys())))).filter(isDate).sort();
  var current = dates.filter(function (date) { return date >= from && date < to; });
  // Сохранённое старое окно по-прежнему можно прочитать без сети.
  return (current.length ? current : dates).map(function (date) {
    var a = left.get(date), b = right.get(date);
    return { d: date, left: a, right: b };
  });
}

function byNumber(lessons) {
  var map = new Map();
  lessons.forEach(function (lesson) {
    if (!map.has(lesson.n)) map.set(lesson.n, []);
    map.get(lesson.n).push(lesson);
  });
  return map;
}

export function comparisonRows(left, right) {
  var a = byNumber(left), b = byNumber(right);
  return Array.from(new Set(Array.from(a.keys()).concat(Array.from(b.keys()))))
    .sort(function (x, y) { return x - y; }).map(function (number) {
      var here = a.get(number) || [], there = b.get(number) || [];
      var first = here[0], second = there[0];
      var shared = here.length === 1 && there.length === 1 && same(first, second) &&
        JSON.stringify(first.t || []) === JSON.stringify(second.t || []) &&
        first.k === second.k && first.c === second.c;
      return { number: number, left: here, right: there, common: shared ? first : null };
    });
}

function lessons(schedule, day) {
  return day && day.un !== 'missing' ? (day.l || []).filter(function (lesson) {
    return !isNeighbours(schedule, lesson);
  }) : [];
}

function status(date, day, entries, schedule, now) {
  if (!day) return weekday(date) === 6 ? 'Выходной' : 'Ещё не опубликовано';
  if (day.un === 'missing') return 'Не прочитан';
  if (day.un === 'kept') return 'Не прочитан, показано прежнее';
  var state = stateDayText(day.st);
  if (state) return state;
  if (day.absent || !entries.length) {
    var days = schedule.days || [];
    var index = days.findIndex(function (entry) { return entry.d === date; });
    return freeDay(day, false, index >= 0 && startsFreePair(days, index), now);
  }
  return '';
}

export function comparisonCard(day, now, sources, subject, share, link) {
  var left = lessons(sources.main, day.left);
  var right = lessons(sources.other, day.right);
  var leftStatus = status(day.d, day.left, left, sources.main, now);
  var rightStatus = sources.group.gone ? 'Группы нет в таблице'
    : !sources.other ? 'Расписание не загружено' : status(day.d, day.right, right, sources.other, now);
  var leftBells = (day.left && day.left.bl) || sources.main.bells || {};
  var rightBells = (day.right && day.right.bl) || (sources.other && sources.other.bells) || leftBells;
  var image = left.filter(function (entry) { return !isCancelled(entry); });
  var target = sources.main;
  if (!image.length) {
    image = right.filter(function (entry) { return !isCancelled(entry); });
    target = sources.other;
  }
  var current = currentLessonNumber(leftBells, day.d, now);
  var rows = comparisonRows(left, right);
  var leftPractice = rows.length && !left.length && leftStatus === 'Практика';
  var rightPractice = rows.length && !right.length && rightStatus === 'Практика';
  var mainName = sources.main.gn || sources.main.g;
  var practiceGroup = leftPractice ? mainName : rightPractice ? sources.group.name : null;
  var lessonGroup = leftPractice ? sources.group.name : rightPractice ? mainName : null;
  var singleNote = leftPractice ? rightStatus : rightPractice ? leftStatus : null;

  function statusCell(label, side, colspan) {
    return h('td', { class: 'compare-status compare-meta ' + side, colspan: colspan }, label);
  }

  function cell(entries, cls, empty, number, time) {
    return h('td', {
      class: 'compare-cell ' + cls,
      colspan: cls === 'compare-common' || cls === 'compare-single' ? 2 : null,
    },
      time ? h('div', { class: 'compare-meta compare-cell-time' }, time) : null,
      entries.length ? entries.map(function (entry, i) {
        var meta = [cls === 'compare-common' ? 'Обе группы' : null,
          isOnline(entry) ? onlineLabel(entry) : roomLabel(entry.r),
          isCancelled(entry) ? 'Отменена' : null].filter(Boolean).join(' · ');
        return h('div', { class: 'compare-lesson' },
          h('div', { class: 'compare-lesson-text' },
            h('div', { class: isCancelled(entry) ? 'cancelled' : null }, subject(entry)),
            meta ? h('div', { class: 'compare-meta' }, meta) : null),
          entry.u ? link(entry.u, 'compare:' + day.d + ':' + number + ':' + cls + ':' + i) : null);
      }) : h('span', { class: 'compare-meta' }, empty));
  }

  var notes = null;
  if (practiceGroup !== null) {
    if (singleNote) notes = h('tr', null, statusCell(singleNote, 'compare-day-status', 3));
  } else if (leftStatus || rightStatus) {
    notes = h('tr', null,
      !rows.length && leftStatus === rightStatus ? statusCell(leftStatus, 'compare-day-status', 3) : [
        h('td'), statusCell(leftStatus, 'compare-left'), statusCell(rightStatus, 'compare-right'),
      ]);
  }

  return h('section', { class: 'day compare-day' + (day.d === now.date ? ' today' : day.d < now.date ? ' past' : ''), 'data-day': day.d },
    h('div', { class: 'day-title' }, h('div', { class: 'day-heading' },
      h('h2', { class: 'day-name' }, dayTitle(day.d, now.date)),
      image.length ? share(target.g, day.d, image, target === sources.other ? rightBells : leftBells,
        target === sources.other ? sources.group.name : null) : null),
      practiceGroup !== null ? h('div', { class: 'day-states' },
        h('span', { class: 'day-state compare-practice-label' }, practiceGroup, ' · Практика')) : null),
    h('table', { class: 'compare-table', 'aria-label': lessonGroup },
      h('colgroup', null, h('col', { class: 'compare-pair-col' }), h('col'), h('col')),
      h('tbody', null, notes,
        rows.map(function (row) {
          var leftTime = (leftBells[row.number] || []).join('–');
          var rightTime = (rightBells[row.number] || []).join('–');
          var split = row.left.length && row.right.length && leftTime !== rightTime;
          var time = ((row.left.length ? leftBells : rightBells)[row.number] || [])[0];
          return h('tr', { class: row.number === current && row.left.some(function (l) { return !isCancelled(l); }) ? 'compare-now' : null },
            h('th', { scope: 'row', class: 'compare-time' }, row.number,
              !split && time ? h('span', { class: 'compare-meta' }, time) : null),
            practiceGroup !== null ? cell(leftPractice ? row.right : row.left, 'compare-single', '', row.number)
              : row.common && !split ? cell([row.common], 'compare-common', '', row.number) : [
              cell(row.left, 'compare-left', leftStatus ? '' : '—', row.number, split ? leftTime : ''),
              cell(row.right, 'compare-right', rightStatus ? '' : '—', row.number, split ? rightTime : ''),
            ]);
        }))));
}
