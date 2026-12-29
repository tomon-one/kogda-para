import { hasCredit, isCancelled, isOnline } from './format.js';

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
    isCancelled(a) === isCancelled(b) &&
    hasCredit(a) === hasCredit(b);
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

var SUBGROUP = /^(.+)\/(\d+)$/;

/**
 * Подписи групп для значков (shortLabels в GroupMarks.kt): подгруппы той же
 * группы, что своя, — коротко, «/1», «/2»; остальные — полным названием.
 */
export function shortLabels(names) {
  var m = SUBGROUP.exec(String(names[0] || '').trim());
  return names.map(function (name) {
    var n = SUBGROUP.exec(String(name).trim());
    return m && n && n[1] === m[1] ? '/' + n[2] : name;
  });
}

/**
 * Подпись пары, которой нет у своей группы: «Только у /4», «Только у /2, БД-1125».
 * Длинный список в узкой строке не читается — тогда «Только у других групп»:
 * кто именно, видно по значкам под временем.
 */
export function onlyAt(slots, names) {
  var labels = shortLabels(names);
  var whose = (slots || []).slice().sort(function (a, b) { return a - b; }).map(function (i) { return labels[i]; })
    .filter(Boolean).join(', ');
  return !whose || whose.length > ONLY_AT_MAX ? 'Только у других групп' : 'Только у ' + whose;
}

var ONLY_AT_MAX = 20;

/** Остальные подгруппы своей группы по номеру: для «ИСП-924/1» — «ИСП-924/2», … */
export function subgroupsOf(name, groups) {
  var m = SUBGROUP.exec(String(name || '').trim());
  if (!m) return [];
  return (groups || []).map(function (g) {
    var n = SUBGROUP.exec(String(g.name || '').trim());
    return n && n[1] === m[1] && g.name.trim() !== name.trim() ? { n: Number(n[2]), g: g } : null;
  }).filter(Boolean)
    .sort(function (a, b) { return a.n - b.n; })
    .map(function (x) { return x.g; });
}
