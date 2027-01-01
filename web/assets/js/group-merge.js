import { hasCredit, isCancelled, isOnline } from './format.js';

/**
 * В снимках до веб-0.2.0 при совпадении номера пары подписывались занятия обеих подгрупп.
 * Для преподавателей группа указана у каждой пары, поэтому такая проверка к ним не применяется.
 */
export function isNeighbours(schedule, lesson) {
  return schedule.kind !== 'teacher' && lesson.gr != null && lesson.gr !== schedule.gn;
}

function copy(obj, changes) {
  return Object.assign({}, obj, changes);
}

/** Миграция снимка до веб-0.2.0 оставляет только свои пары и удаляет из них подпись своей группы. */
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

/** Пары с одинаковым номером в разных кабинетах считаются разными. */
export function same(a, b) {
  return a.n === b.n &&
    a.s.trim() === b.s.trim() &&
    trimmed(a.r) === trimmed(b.r) &&
    (a.u || null) === (b.u || null) &&
    isOnline(a) === isOnline(b) &&
    isCancelled(a) === isCancelled(b) &&
    hasCredit(a) === hasCredit(b);
}

/** Лимит учитывает основную группу и позволяет выбрать все шесть подгрупп. */
export var MAX_GROUPS = 6;

/**
 * Объединение только для экрана, в пределах дат основной группы (combineGroups в ScheduleMerge.kt).
 * extras содержит пары [имя, расписание или null] в порядке выбора.
 * Общее занятие занимает одну строку. В slots хранятся индексы из groupNames, где 0 — своя группа.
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
        // Для дня, которого нет в основном расписании, звонки берутся из дополнительного.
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
      // При одинаковом номере сначала идёт своя пара, затем остальные в порядке выбора групп.
      var sorted = rows.map(function (l, i) { return { l: l, i: i }; })
        .sort(function (a, b) { return a.l.n - b.l.n || a.i - b.i; })
        .map(function (x) { return x.l; });
      return others.length ? copy(day, { l: sorted, unOthers: others }) : copy(day, { l: sorted });
    }),
  });
}

var SUBGROUP = /^(.+)\/(\d+)$/;

/** Короткие метки «/1», «/2» используются только внутри своей группы (shortLabels в GroupMarks.kt). */
export function shortLabels(names) {
  var m = SUBGROUP.exec(String(names[0] || '').trim());
  return names.map(function (name) {
    var n = SUBGROUP.exec(String(name).trim());
    return m && n && n[1] === m[1] ? '/' + n[2] : name;
  });
}

/** Если список групп не помещается в подпись «Только у /2, БД-1125», группы видны по значкам под временем. */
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
