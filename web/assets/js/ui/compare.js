import { h } from './dom.js';
import { addDays, dayTitle, isDate, weekday, weekStart } from '../time.js';
import { DAYS, currentLessonNumber, daysWithGaps, isNeighbours, stateDayText } from '../schedule.js';
import { isCancelled, isOnline, onlineLabel, roomLabel } from '../format.js';
import { same } from '../group-merge.js';

export function groupPicker(own, groups, selected, pick) {
  var select = h('select', {
    class: 'compare-select', 'aria-label': 'Вторая группа', 'data-key': 'comparison-group',
    onchange: function (event) { pick(event.target.value); },
  }, groups.map(function (group) { return h('option', { value: group.id }, group.name); }),
  h('option', { value: '' }, 'Общий список'));
  select.value = selected;
  return h('div', { class: 'compare-picker' }, h('span', null, 'Пара'), h('span', null, own), select);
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

function status(date, day, entries) {
  if (!day) return weekday(date) === 6 ? 'Выходной' : 'Ещё не опубликовано';
  if (day.un === 'missing') return 'Не прочитан';
  if (day.un === 'kept') return 'Не прочитан, показано прежнее';
  return stateDayText(day.st) || (day.absent ? 'Выходной' : entries.length ? '' : 'Пар нет');
}

export function comparisonCard(day, now, sources, subject, share, link) {
  var left = lessons(sources.main, day.left);
  var right = lessons(sources.other, day.right);
  var leftStatus = status(day.d, day.left, left);
  var rightStatus = sources.group.gone ? 'Группы нет в таблице'
    : !sources.other ? 'Расписание не загружено' : status(day.d, day.right, right);
  var bells = (day.left && day.left.bl) || (day.right && day.right.bl) || sources.main.bells || {};
  var image = left.filter(function (entry) { return !isCancelled(entry); });
  var target = sources.main;
  if (!image.length) {
    image = right.filter(function (entry) { return !isCancelled(entry); });
    target = sources.other;
  }
  var current = currentLessonNumber(bells, day.d, now);

  function cell(entries, cls, empty, number) {
    return h('div', { class: 'compare-cell ' + cls }, entries.length ? entries.map(function (entry, i) {
      var meta = [cls === 'compare-common' ? 'Обе группы' : null,
        isOnline(entry) ? onlineLabel(entry) : roomLabel(entry.r),
        isCancelled(entry) ? 'Отменена' : null].filter(Boolean).join(' · ');
      return h('div', { class: 'compare-lesson' },
        h('div', { class: isCancelled(entry) ? 'cancelled' : null }, subject(entry)),
        meta ? h('div', { class: 'compare-meta' }, meta) : null,
        entry.u ? link(entry.u, 'compare:' + day.d + ':' + number + ':' + cls + ':' + i) : null);
    }) : h('span', { class: 'compare-meta' }, empty));
  }

  return h('section', { class: 'day compare-day' + (day.d === now.date ? ' today' : ''), 'data-day': day.d },
    h('div', { class: 'day-title' }, h('div', { class: 'day-heading' },
      h('h2', { class: 'day-name' }, dayTitle(day.d, now.date)),
      image.length ? share(target.g, day.d, image, bells, target === sources.other ? sources.group.name : null) : null)),
    leftStatus || rightStatus ? h('div', { class: 'compare-row compare-meta' },
      h('span', null), h('div', { class: 'compare-cell' }, leftStatus), h('div', { class: 'compare-cell' }, rightStatus)) : null,
    comparisonRows(left, right).map(function (row) {
      return h('div', { class: 'compare-row' + (row.number === current && row.left.some(function (l) { return !isCancelled(l); }) ? ' compare-now' : '') },
        h('div', { class: 'compare-time' }, h('strong', null, row.number),
          h('span', { class: 'compare-meta' }, (bells[row.number] || [])[0] || '')),
        row.common ? cell([row.common], 'compare-common', '', row.number) : [
          cell(row.left, 'compare-left', leftStatus ? '' : '—', row.number),
          cell(row.right, 'compare-right', rightStatus ? '' : '—', row.number),
        ]);
    }));
}
