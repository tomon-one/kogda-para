import { isCancelled, isOnline } from './format.js';

/**
 * Пара из соседней подгруппы — в снимке до веб-0.2.0, где склейка хранилась
 * вместе со своими парами. Склейка подписывала на общем номере и свою пару
 * своим именем, поэтому «есть подпись» ещё не значит «чужая»; у преподавателя
 * подпись группы стоит у каждой пары.
 */
export function isNeighbours(schedule, lesson) {
  return schedule.kind !== 'teacher' && lesson.gr != null && lesson.gr !== schedule.gn;
}

function copy(obj, changes) {
  return Object.assign({}, obj, changes);
}

/** Только свои пары, без соседней подгруппы и своей подписи: перевод снимка до веб-0.2.0. */
export function ownOnly(schedule) {
  return copy(schedule, {
    days: (schedule.days || []).map(function (day) {
      return copy(day, {
        l: (day.l || []).filter(function (l) { return !isNeighbours(schedule, l); })
          .map(function (l) {
            if (l.gr !== schedule.gn) return l;
            var own = copy(l, {});
            delete own.gr;
            return own;
          }),
      });
    }),
  });
}

function trimmed(value) {
  return value == null ? null : String(value).trim();
}

/** Одна ли это пара в двух колонках. Аудитория входит: разные кабинеты — разные пары. */
export function same(a, b) {
  return a.n === b.n &&
    a.s.trim() === b.s.trim() &&
    trimmed(a.r) === trimmed(b.r) &&
    (a.u || null) === (b.u || null) &&
    isOnline(a) === isOnline(b) &&
    isCancelled(a) === isCancelled(b);
}

/** Сколько групп можно выбрать вместе со своей: любая группа колледжа целиком, больше всего подгрупп — шесть. */
export var MAX_GROUPS = 6;

/**
 * Своё расписание вместе с парами остальных выбранных групп — для экрана
 * (combineGroups в ScheduleMerge.kt). Одинаковая пара у нескольких групп —
 * одна строка, у неё в `slots` все эти группы, своя — 0: так видно
 * совмещённые. Пара, которой у своей нет, — отдельной строкой без 0. В один
 * номер своя выше чужих. `extras` — [[имя, расписание или null], …] по порядку
 * выбора; дни — только внутри своего окна. В `groupNames` — имена по порядку.
 */
export function combineGroups(main, extras) {
  if (!main || !extras.length || main.kind === 'teacher') return main;
  var own = (main.days || []).map(function (d) { return d.d; }).filter(Boolean).sort();
  var first = own[0];
  var last = own[own.length - 1];
  var have = new Set(own);
  var added = new Map();
  var theirs = extras.map(function (pair) {
    var byDate = new Map();
    ((pair[1] && pair[1].days) || []).forEach(function (day) {
      byDate.set(day.d, day);
      if (first && day.d >= first && day.d <= last && !have.has(day.d)) {
        // У отсутствующего в своей группе дня звонки берём из соседнего расписания.
        var extra = added.get(day.d) || { d: day.d, l: [] };
        if (day.bl) extra.bl = day.bl;
        added.set(day.d, extra);
      }
    });
    return byDate;
  });
  var days = (main.days || []).concat(Array.from(added.values()))
    .sort(function (a, b) { return a.d < b.d ? -1 : a.d > b.d ? 1 : 0; });
  return copy(main, {
    groupNames: [main.gn].concat(extras.map(function (pair) { return pair[0]; })),
    groupIds: [main.g].concat(extras.map(function (pair) { return pair[1] ? pair[1].g : null; })),
    days: days.map(function (day) {
      var rows = (day.l || []).map(function (l) { return copy(l, { slots: [0] }); });
      var others = [];
      theirs.forEach(function (byDate, index) {
        var other = byDate.get(day.d);
        if (!other) return;
        if (other.un) others.push({ name: extras[index][0], un: other.un });
        var slot = index + 1;
        (other.l || []).forEach(function (lesson) {
          var match = rows.find(function (row) { return same(row, lesson) && row.slots.indexOf(slot) < 0; });
          if (match) {
            match.slots.push(slot);
          } else {
            var extra = copy(lesson, { slots: [slot] });
            delete extra.gr;
            rows.push(extra);
          }
        });
      });
      // Устойчивая сортировка: в один номер своя выше чужих, чужие — по порядку.
      var sorted = rows.map(function (l, i) { return { l: l, i: i }; })
        .sort(function (a, b) { return a.l.n - b.l.n || a.i - b.i; })
        .map(function (x) { return x.l; });
      return others.length ? copy(day, { l: sorted, unOthers: others }) : copy(day, { l: sorted });
    }),
  });
}
