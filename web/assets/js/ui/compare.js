import { h, icon, dialog, closeDialog } from './dom.js';
import { addDays, dayTitle, isDate, weekday, weekStart } from '../time.js';
import { DAYS, currentLessonNumber, daysWithGaps, freeDay, hasCredit, isNeighbours, startsFreePair, stateDayText } from '../schedule.js';
import { dayCaption, isCancelled, isOnline, onlineLabel, roomLabel } from '../format.js';
import { same } from '../group-merge.js';
import { extraSchedule } from '../repo.js';
import * as store from '../store.js';

/** Пустой id — общий список, без выбора показываем первую доступную группу. */
export function comparisonView(app, today) {
  var main = app.saved();
  if (!main) return null;
  var groups = app.extras().filter(function (g) { return g.id !== main.g; });
  if (!groups.length) return null;
  var pref = store.get('comparison');
  var selected = pref && pref.right;
  var group = groups.find(function (g) { return g.id === selected; });
  if (selected !== '' && !group) group = groups.find(function (g) { return !g.gone; }) || groups[0];
  var other = group && !group.gone ? extraSchedule(group.id) : null;
  return {
    comparison: group ? { main: main, group: group, other: other, days: comparisonDays(main, other, today) } : null,
    picker: groupPicker(main.gn, groups, group, function (id) {
      store.set('comparison', { right: id });
      app.state.comparisonAt = Date.now();
      app.render();
    }),
  };
}

function groupPicker(own, groups, current, pick) {
  var selected = current ? current.id : '';
  var label = current ? current.name : 'Общий список';
  var button = h('button', {
    type: 'button', class: 'compare-select', 'aria-haspopup': 'dialog',
    'aria-label': 'Режим расписания: ' + label, 'data-key': 'comparison-group',
    onclick: function () {
      function option(id, name, gone) {
        return h('button', {
          type: 'button', class: 'action natural-action compare-option', 'aria-pressed': id === selected ? 'true' : 'false',
          onclick: function () { closeDialog(); if (id !== selected) pick(id); },
        }, h('span', null, name, gone ? h('small', null, 'Нет в таблице') : null), id === selected ? icon('check') : null);
      }
      dialog('Режим расписания', h('div', { class: 'compare-options' },
        groups.map(function (group) { return option(group.id, group.name, group.gone); }),
        option('', 'Общий список')), [], { close: true, cls: 'compare-dialog' });
    },
  }, h('span', null, label), h('span', { class: 'compare-arrow', 'aria-hidden': 'true' }));
  if (!current) return h('div', { class: 'compare-picker compare-picker-all' }, button);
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

export function comparisonCard(day, now, sources, subject, share, link, anthem) {
  var left = lessons(sources.main, day.left);
  var right = lessons(sources.other, day.right);
  var leftStatus = status(day.d, day.left, left, sources.main, now);
  var rightStatus = sources.group.gone ? 'Группы нет в таблице'
    : !sources.other ? 'Расписание не загружено' : status(day.d, day.right, right, sources.other, now);
  var leftBells = (day.left && day.left.bl) || sources.main.bells || {};
  var rightBells = (day.right && day.right.bl) || (sources.other && sources.other.bells) || leftBells;
  var current = currentLessonNumber(leftBells, day.d, now);
  var rows = comparisonRows(left, right);
  var leftAllDay = rows.length && !left.length && day.left && !day.left.un &&
    (!day.left.st || day.left.st === 'practice');
  var rightAllDay = rows.length && !right.length && day.right && !day.right.un &&
    (!day.right.st || day.right.st === 'practice');
  var leftNote = leftAllDay ? '' : leftStatus;
  var rightNote = rightAllDay ? '' : rightStatus;

  function statusCell(label, side, colspan, rowspan) {
    return h('td', { class: 'compare-status compare-meta ' + side, colspan: colspan, rowspan: rowspan }, label);
  }

  function cell(entries, cls, empty, number, time) {
    return h('td', { class: 'compare-cell ' + cls, colspan: cls === 'compare-common' ? 2 : null },
      time ? h('div', { class: 'compare-meta compare-cell-time' }, time) : null,
      entries.length ? entries.map(function (entry, i) {
      var meta = [cls === 'compare-common' ? 'Обе группы' : null,
        isOnline(entry) ? onlineLabel(entry) : roomLabel(entry.r),
        hasCredit(entry) ? 'Зачёт' : null, isCancelled(entry) ? 'Отменена' : null].filter(Boolean).join(' · ');
      return h('div', { class: 'compare-lesson' },
        h('div', { class: isCancelled(entry) ? 'cancelled' : null }, subject(entry)),
        meta ? h('div', { class: 'compare-meta' }, meta) : null,
        anthem ? anthem(entry, cls === 'compare-right' ? rightBells : leftBells) : null,
        entry.c ? h('div', { class: 'compare-meta' }, entry.c) : null,
        entry.u ? link(entry.u, 'compare:' + day.d + ':' + number + ':' + cls + ':' + i) : null);
    }) : h('span', { class: 'compare-meta' }, empty));
  }

  var names = [sources.main.gn, sources.group.name];
  var table = h('table', { class: 'compare-table' }, h('colgroup', null, h('col', { class: 'compare-pair-col' }), h('col'), h('col')),
      h('thead', { class: 'sr-only' }, h('tr', null, ['Пара'].concat(names).map(function (name) {
        return h('th', { scope: 'col' }, name);
      }))),
      h('tbody', null,
        leftNote || rightNote ? h('tr', null,
          !rows.length && leftNote === rightNote ? statusCell(leftNote, 'compare-day-status', 3) : [
            h('td'), statusCell(leftNote, 'compare-left'), statusCell(rightNote, 'compare-right'),
          ]) : null,
        rows.map(function (row, index) {
          var leftTime = (leftBells[row.number] || []).join('–');
          var rightTime = (rightBells[row.number] || []).join('–');
          var split = row.left.length && row.right.length && leftTime !== rightTime;
          var time = ((row.left.length ? leftBells : rightBells)[row.number] || [])[0];
          return h('tr', { class: row.number === current && row.left.some(function (l) { return !isCancelled(l); }) ? 'compare-now' : null },
            h('th', { scope: 'row', class: 'compare-time' }, h('strong', null, row.number),
              !split && time ? h('span', { class: 'compare-meta' }, time) : null),
            row.common && !split ? cell([row.common], 'compare-common', '', row.number) : [
              leftAllDay ? index === 0 ? statusCell(leftStatus, 'compare-left', null, rows.length) : null
                : cell(row.left, 'compare-left', leftStatus ? '' : '—', row.number, split ? leftTime : ''),
              rightAllDay ? index === 0 ? statusCell(rightStatus, 'compare-right', null, rows.length) : null
                : cell(row.right, 'compare-right', rightStatus ? '' : '—', row.number, split ? rightTime : ''),
            ]);
        })));
  var title = dayTitle(day.d);
  return h('section', { class: 'day compare-day' + (day.d === now.date ? ' today' : day.d < now.date ? ' past' : ''), 'data-day': day.d },
    h('div', { class: 'day-title' }, h('div', { class: 'day-heading' },
      h('h2', { class: 'day-name' }, dayTitle(day.d, now.date)),
      rows.length ? share(day.d, title, names, table, function () {
        return [dayCaption(left, leftBells), dayCaption(right, rightBells)]
          .map(function (caption, index) { return caption ? names[index] + '\n' + caption : ''; })
          .filter(Boolean).join('\n\n');
      }) : null)), table);
}

export function comparisonImage(title, names, table) {
  return new Promise(function (resolve, reject) {
    var canvas = document.createElement('canvas');
    var ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Нет холста');
    var widths = [120, 432, 432];
    var positions = [48, 168, 600, 1032];
    var occupied = [0, 0, 0];
    var y = 116;
    var rows = [];
    var fg = '#f5f5f5';
    var muted = '#a4a9af';

    function wrap(text, width, font) {
      ctx.font = font;
      var lines = [];
      var line = '';
      text.trim().split(/\s+/).forEach(function (word) {
        var joined = line ? line + ' ' + word : word;
        if (ctx.measureText(joined).width <= width) {
          line = joined;
          return;
        }
        if (line) lines.push(line);
        line = '';
        Array.from(word).forEach(function (letter) {
          if (line && ctx.measureText(line + letter).width > width) {
            lines.push(line);
            line = '';
          }
          line += letter;
        });
      });
      if (line) lines.push(line);
      return lines;
    }

    function linesFor(text, width, quiet, bold, strike) {
      var font = (bold ? 'bold ' : '') + (quiet ? '25px' : '32px') + ' sans-serif';
      return wrap(text, width - 28, font).map(function (line) {
        return { text: line, font: font, color: quiet ? muted : fg, strike: strike };
      });
    }

    function addRow(cells) {
      var height = cells.reduce(function (max, cell) {
        return cell.span === 1 ? Math.max(max, 22 + cell.lines.length * 38) : max;
      }, 62);
      rows.push({ cells: cells, top: y, height: height });
      y += height;
    }

    addRow(['Пара'].concat(names).map(function (name, i) {
      return { from: i, to: i + 1, span: 1, lines: linesFor(name, widths[i], i === 0, true, false) };
    }));
    Array.prototype.forEach.call(table.tBodies[0].rows, function (row, index) {
      var col = 0;
      var cells = Array.prototype.map.call(row.cells, function (cell) {
        while (occupied[col] > index) col++;
        var from = col;
        col += cell.colSpan;
        for (var c = from; c < col; c++) occupied[c] = index + cell.rowSpan;
        var width = positions[col] - positions[from];
        var copy = cell.cloneNode(true);
        Array.prototype.forEach.call(copy.querySelectorAll('.online-link, .anthem-mark'), function (node) {
          node.parentNode.removeChild(node);
        });
        var nodes = copy.querySelectorAll('strong, .compare-lesson > div, .compare-meta');
        var lines = nodes.length ? [] : linesFor(copy.textContent, width, cell.classList.contains('compare-meta'), false, false);
        Array.prototype.forEach.call(nodes, function (node) {
          lines = lines.concat(linesFor(node.textContent, width, node.classList.contains('compare-meta'),
            node.tagName === 'STRONG', node.classList.contains('cancelled')));
        });
        return {
          from: from, to: col, span: cell.rowSpan, lines: lines,
          common: cell.classList.contains('compare-common') || cell.classList.contains('compare-day-status'),
        };
      });
      addRow(cells);
    });

    canvas.width = 1080;
    canvas.height = y + 100;
    ctx.fillStyle = '#070707';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.textBaseline = 'middle';
    ctx.font = 'bold 42px sans-serif';
    ctx.fillStyle = fg;
    ctx.fillText(title, 48, 64, 984);
    ctx.textAlign = 'center';
    rows.forEach(function (row, index) {
      row.cells.forEach(function (cell) {
        var last = rows[index + cell.span - 1];
        var height = last.top + last.height - row.top;
        var x = positions[cell.from];
        var width = positions[cell.to] - x;
        ctx.fillStyle = cell.common || index === 0 ? '#202020' : '#151515';
        ctx.fillRect(x, row.top, width, height);
        ctx.strokeStyle = '#303030';
        ctx.strokeRect(x + 0.5, row.top + 0.5, width, height);
        cell.lines.forEach(function (line, i) {
          var center = x + width / 2;
          var baseline = row.top + (height - (cell.lines.length - 1) * 38) / 2 + i * 38;
          ctx.font = line.font;
          ctx.fillStyle = line.color;
          ctx.fillText(line.text, center, baseline);
          if (line.strike) {
            var length = ctx.measureText(line.text).width;
            ctx.fillRect(center - length / 2, baseline, length, 2);
          }
        });
      });
    });
    ctx.font = '25px sans-serif';
    ctx.fillStyle = muted;
    ctx.fillText('kogda-para-nsk.ru', 540, y + 51);
    canvas.toBlob(function (blob) {
      if (blob) resolve(blob);
      else reject(new Error('Не удалось собрать PNG'));
    }, 'image/png');
  });
}
