import { h, actionLink, snackbar, copyText, icon } from './dom.js';
import { apiFetch } from '../api.js';
import * as store from '../store.js';
import { dayTitle, capitalize, weekday } from '../time.js';
import { comparisonCard, comparisonImage } from './compare.js';
import { currentLessonNumber, dayBells, daySummary, daysWithGaps, freeDay, hasCredit, lessonTime, onlyAt, possibleAnthem, shortLabels, startsFreePair, stateDayText, subjectKey, unreadNotes, withoutCredit } from '../schedule.js';
import {
  dayCaption, dayImageLink, isCancelled, isKnownWebinar, isOnline, isWebLink, kindName, linkEnd, linkHost, onlineLabel,
  roomLabel, shortenName,
} from '../format.js';

/**
 * Список карточек. `now` — {date, sec} по часам колледжа; `before` — что
 * вставить перед днём `beforeDay` (плашки сбоя — рядом с сегодняшним днём,
 * куда страница и прокручивается).
 */
export function dayCards(schedule, now, before, beforeDay, comparison) {
  var days = comparison ? comparison.days : daysWithGaps(schedule);
  var teacher = schedule.kind === 'teacher';
  var groups = schedule.groupNames || [];
  var view = {
    teacher: teacher, subject: subjectFormatter(), groups: groups, labels: shortLabels(groups),
    anthem: store.get('showAnthem') === true ? anthemMark : null,
    // У преподавателя день собран из разных групп, общей картинки нет.
    groupIds: teacher ? [] : schedule.groupIds || [schedule.g],
  };
  var placed = false;
  var list = h('div', { class: 'days' });
  days.forEach(function (day, i) {
    if (before && !placed && beforeDay && day.d >= beforeDay) {
      list.appendChild(before);
      placed = true;
    }
    // Новая неделя — тонкой строкой, а не ещё одной карточкой.
    if (startsNextWeek(i > 0 ? days[i - 1].d : null, day.d)) {
      list.appendChild(h('div', { class: 'week-next' }, 'Следующая неделя'));
    }
    if (comparison) {
      list.appendChild(comparisonCard(day, now, comparison, view.subject, comparisonImageButton, onlineLink, view.anthem));
    } else {
      list.appendChild(dayCard(day, dayBells(schedule, day), now, view, startsFreePair(days, i, groups)));
    }
  });
  // Если сохранённое окно целиком в прошлом, предупреждение должно быть на виду.
  if (before && !placed) list.insertBefore(before, list.firstChild);
  return list;
}

/** Перед понедельником, если в списке уже был более ранний день. */
export function startsNextWeek(prev, date) {
  return prev != null && date > prev && weekday(date) === 0;
}

var BIRTHDAY = '🎂 Сегодня у автора день рождения. Он не вправе отменить пары, но очень хотел бы';

var HOLIDAYS = {
  '01-07': '⭐ С Рождеством!',
  '02-23': '🎖️ С Днём защитника Отечества!',
  '03-08': '🌷 С 8 Марта!',
  '05-01': '🌱 С Первомаем!',
  '05-09': '🕊️ С Днём Победы!',
  '06-12': '🇷🇺 С Днём России!',
  '11-04': '🤝 С Днём народного единства!',
};

export function holidayNote(date) {
  var day = date.slice(5);
  if (HOLIDAYS[day]) return HOLIDAYS[day];
  return day >= '01-01' && day <= '01-08' ? '🎄 С Новым годом!' : null;
}

function dayCard(day, bells, now, view, freePairStart) {
  var groups = view.groups, groupIds = view.groupIds, teacher = view.teacher;
  var isToday = day.d === now.date;
  var past = day.d < now.date;
  var current = isToday ? currentLessonNumber(bells, day.d, now) : null;
  var lessons = day.l || [];
  var shareSlot = groupIds.findIndex(function (id, slot) {
    return id && lessons.some(function (l) { return shareLesson(l, slot); });
  });
  var stateText = stateDayText(day.st);
  var chips = [];
  if (stateText) chips.push(stateText);
  if (day.un) chips.push('Не прочитан');
  var summary = daySummary(lessons, groups, bells);
  var card = h('section', {
    class: 'day' + (isToday ? ' today' : '') + (past ? ' past' : ''),
    'data-day': day.d,
  }, h('div', { class: 'day-title' },
    h('div', { class: 'day-heading' },
      h('h2', { class: 'day-name' }, dayTitle(day.d, now.date)),
      shareSlot >= 0 ? dayImageButton(groupIds[shareSlot], day, shareSlot, bells, shareSlot > 0 ? groups[shareSlot] : null) : null),
    chips.length ? h('div', { class: 'day-states' },
      chips.map(function (chip) { return h('span', { class: 'day-state' }, chip); })) : null,
    summary ? h('span', { class: 'day-summary' }, summary) : null));

  var unknown = day.un === 'missing';
  var notes = unreadNotes(day);
  if (unknown && !(day.ug && day.ug.length)) notes.shift();
  if (isToday && !teacher && day.d.slice(5) === '04-02') notes = notes.concat(BIRTHDAY);
  if (isToday && holidayNote(day.d)) notes = notes.concat(holidayNote(day.d));
  notes.forEach(function (note) {
    card.appendChild(h('p', { class: 'day-note' }, note));
  });
  // Для непрочитанного дня и дня с отметкой графика состояние уже в шапке.
  if (!lessons.length) {
    if (!unknown && !stateText) card.appendChild(h('p', { class: 'day-empty' },
      freeDay(day, teacher, freePairStart, now)));
    return card;
  }

  // Своих пар нет, а у выбранных групп есть: это уже сказала сводка под датой
  // («Пары только у …»), у самих пар подпись не повторяем. Отменённые сводка
  // не считает — у них подпись остаётся.
  var own = groups.length ? lessons.filter(function (l) { return !isForeign(l, groups); }) : lessons;
  lessons.forEach(function (lesson, index) {
    // С порядком: у одного номера бывают две пары — подгруппы в разных кабинетах.
    var key = day.d + ':' + lesson.n + ':' + (lesson.gr || (lesson.slots || []).join('-')) + ':' + index;
    card.appendChild(lessonRow(lesson, bells, current, key, view, !own.length));
  });
  if (own.length && own.every(isCancelled)) {
    // Преподавателю отмена всех пар — сорванные часы, не удача.
    card.appendChild(h('p', { class: 'day-cancelled' }, teacher ? 'Все пары отменены' : 'Всё отменили. Повезло'));
  }
  return card;
}

function timeBlock(time) {
  var parts = time.split('–');
  return h('div', { class: 'time', 'aria-label': time },
    h('span', { class: 'time-start' }, parts[0]),
    parts[1] ? h('span', { class: 'time-end' }, parts[1]) : null);
}

/** Один словарь на весь экран. Точное имя важнее общего для зачётного и обычного вариантов. */
export function subjectFormatter() {
  var custom = store.get('subjectShorts') || {};
  var short = store.get('shortSubjects') === true;
  var bySubject = new Map();
  Object.keys(custom).forEach(function (name) {
    var key = subjectKey(name);
    if (!bySubject.has(key)) bySubject.set(key, custom[name]);
  });
  return function (lesson) {
    if (bySubject.size) {
      var name = Object.prototype.hasOwnProperty.call(custom, lesson.s) ? custom[lesson.s] : bySubject.get(subjectKey(lesson.s));
      if (name) return withoutCredit(name);
    }
    var text = short && lesson.sn ? capitalize(lesson.sn) : lesson.s;
    return hasCredit(lesson) ? withoutCredit(text) : text;
  };
}

function shareLesson(lesson, slot) {
  var slots = lesson.slots || [];
  return !isCancelled(lesson) && (slots.indexOf(slot) >= 0 || (slot === 0 && !slots.length));
}

function isForeign(lesson, groups) {
  return groups.length > 0 && (lesson.slots || []).indexOf(0) < 0;
}

function anthemMark(lesson, bells) {
  return possibleAnthem(lesson, bells) ? h('div', { class: 'anthem-mark' }, 'Возможен гимн') : null;
}

function lessonRow(lesson, bells, current, key, view, allForeign) {
  var groups = view.groups;
  var foreign = isForeign(lesson, groups);
  var cancelled = isCancelled(lesson);
  var isNow = !foreign && !cancelled && lesson.n === current;
  var time = lessonTime(bells, lesson.n);
  var place;
  if (isOnline(lesson)) {
    place = h('span', { class: 'place' }, capitalize(onlineLabel(lesson)));
  } else {
    // Ни кабинета, ни ссылки — так и говорим: пустая строка читается как «не загрузилось».
    var room = roomLabel(lesson.r);
    place = h('span', { class: 'place' + (room ? '' : ' muted') }, room || 'Не указано');
  }
  var kind = hasCredit(lesson) ? h('span', { class: 'lesson-credit' }, 'Зачёт') : kindName(lesson.k);
  // Кабинет и кто ведёт — в одном блоке: в компактном виде они идут одной
  // строкой, в обычном — друг под другом.
  var body = h('div', { class: 'lesson-body' },
    // Чья пара — первой строкой: сначала видно, что она не своя.
    foreign && (!allForeign || cancelled) ? h('div', { class: 'sub only-at' }, onlyAt(lesson.slots, groups)) : null,
    h('div', { class: 'subject' + (cancelled ? ' cancelled' : '') }, view.subject(lesson)),
    h('div', { class: 'lesson-meta' },
      place,
      // Подпись группы — вместо преподавателя: у преподавателя важно, кому
      // читается пара. Чья пара у выбранных групп — видно по значкам.
      // Тип занятия — через точку после последней подписи: рядом с длинным
      // местом он висел бы посреди его строк.
      whoLines(lesson.gr != null ? [lesson.gr] : (lesson.t || []).map(shortenName), kind)
        .map(function (line) { return h('div', { class: 'sub' }, line); })),
    view.anthem ? view.anthem(lesson, bells) : null,
    lesson.u ? onlineLink(lesson.u, key) : null,
    note(lesson));
  return h('div', { class: 'lesson' + (isNow ? ' now' : '') + (foreign ? ' foreign' : '') },
    h('div', { class: 'lesson-time' + (groups.length ? ' with-marks' : '') },
      h('div', { class: 'pair' }, lesson.n + ' пара'),
      time ? timeBlock(time) : null,
      isNow ? nowLabel() : null,
      groups.length ? groupMarks(lesson.slots || [], groups, view.labels) : null),
    body);
}

/** Подписи под парой; [kind] — тип занятия через точку после последней. */
function whoLines(who, kind) {
  if (!kind) return who;
  if (!who.length) return [kind];
  return who.slice(0, -1).concat([[who[who.length - 1], ' · ', kind]]);
}

/**
 * Значки групп под временем (GroupMarks в GroupMarks.kt) — только тех, у кого
 * пара есть (пустые рамки путают): своя — закрашенным, другие — бледным.
 * Подпись — короткое название группы (shortLabels).
 */
function groupMarks(slots, groups, labels) {
  var whose = groups.filter(function (name, i) { return name && slots.indexOf(i) >= 0; });
  var box = h('div', { class: 'marks names', role: 'img', 'aria-label': 'Пара у групп: ' + whose.join(', ') });
  labels.forEach(function (label, i) {
    if (slots.indexOf(i) >= 0) box.appendChild(groupMark(label, i === 0, groups[i]));
  });
  return box;
}

/** Один значок. `name` — полное название во всплывающей подсказке: длинное в значке обрезано. */
export function groupMark(label, own, name) {
  return h('span', { class: 'mark' + (own ? ' own' : ''), 'aria-hidden': 'true', title: name || null }, String(label));
}

/**
 * «Поделиться расписанием дня»: служба рисует день PNG. Где браузер отдаёт файлы
 * системным «Поделиться» — туда, с подписью: во сколько пары и ссылки на
 * занятия. Где нет — файл скачивается. Ошибка — словами: код ответа человеку
 * ни о чём не говорит.
 */
function dayImageButton(group, day, slot, bells, name) {
  var label = name ? 'Поделиться расписанием ' + name : 'Поделиться расписанием дня';
  return imageButton(label, 'share-day-' + group + '-' + day.d, function () {
    var lessons = day.l.filter(function (l) { return shareLesson(l, slot); });
    return sendDayImage(dayImageLink(group, day.d), day.d, dayCaption(lessons, bells));
  });
}

function comparisonImageButton(day, title, names, table, caption) {
  return imageButton('Поделиться расписанием двух групп', 'share-comparison-' + day, function () {
    return comparisonImage(title, names, table).then(function (blob) {
      return sendImage(blob, day, caption());
    }).then(null, function () { snackbar('Картинка расписания не получилась'); });
  });
}

function imageButton(label, key, send) {
  var busy = false;
  var button = h('button', {
    type: 'button', class: 'icon-button day-image',
    'aria-label': label, title: label,
    'data-key': key,
    onclick: function () {
      if (busy) return;
      busy = true;
      button.disabled = true;
      var done = function () { busy = false; button.disabled = false; };
      send().then(done, done);
    },
  }, icon('share'));
  return button;
}

function sendDayImage(url, day, caption) {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    snackbar('Нет связи — картинка не скачалась');
    return Promise.resolve();
  }
  var status = 0;
  return apiFetch(url).then(function (response) {
    status = response.status;
    if (!response.ok) throw new Error('ответ ' + status);
    return response.blob();
  }).then(function (blob) {
    return sendImage(blob, day, caption);
  }).then(null, function () {
    if (status === 404) snackbar('Картинки за этот день нет');
    else if (status) snackbar('Картинка не получилась — сбой на сервере');
    else snackbar('Нет связи — картинка не скачалась');
  });
}

function sendImage(blob, day, caption) {
  var name = 'raspisanie-' + day + '.png';
  var file = typeof File === 'function' ? new File([blob], name, { type: 'image/png' }) : null;
  if (file && navigator.canShare && navigator.canShare({ files: [file] })) {
    return navigator.share({
      files: [file], title: 'Расписание на ' + day.split('-').reverse().join('.'), text: caption || undefined,
    }).then(null, function (error) {
      // Передумали в «Поделиться» — это не сбой.
      if (error && error.name === 'AbortError') return;
      saveFile(blob, name);
      snackbar('Картинка скачана — её можно отправить');
    });
  }
  saveFile(blob, name);
  snackbar('Картинка скачана — её можно отправить');
}

/** Файл в загрузки — из уже полученных байтов, без второго запроса. */
function saveFile(blob, name) {
  var href = URL.createObjectURL(blob);
  var link = h('a', { href: href, download: name });
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(function () { URL.revokeObjectURL(href); }, 1000);
}

// Точка у «идёт сейчас» дышит по часам страницы, а не от отрисовки строки:
// после перестройки экрана новая точка продолжает с той же фазы. Период — как
// у pulse в motion.css.
var PULSE_MS = 2400;

function nowLabel() {
  var el = h('div', { class: 'now-label' }, 'идёт');
  var now = window.performance && performance.now ? performance.now() : Date.now();
  el.style.setProperty('--pulse-shift', -(now % PULSE_MS) + 'ms');
  return el;
}

function note(lesson) {
  if (isCancelled(lesson)) {
    return h('div', { class: 'cancel-note' }, lesson.c ? 'Отменена — ' + lesson.c : 'Отменена');
  }
  // У замены — «Вместо: Математика»: без неё новая пара выглядела бы ошибкой таблицы.
  return lesson.c ? h('div', { class: 'sub' }, capitalize(lesson.c)) : null;
}

/**
 * Ссылка на занятие: куда ведёт и две кнопки. Хост не с площадки вебинаров
 * колледжа — красным: ссылку мог вписать кто угодно, кто правит таблицу.
 */
export function onlineLink(url, key) {
  var known = isKnownWebinar(url);
  var end = linkEnd(url);
  var copy = h('button', { type: 'button', class: 'link-button', 'data-key': 'copy:' + key }, 'Копировать');
  copy.addEventListener('click', function () {
    copyText(url).then(function (ok) {
      snackbar(ok ? 'Ссылка скопирована' : 'Скопировать не вышло');
    });
  });
  // Адрес — только чужой, как предупреждение.
  return h('div', { class: 'online-link' },
    known ? null : h('div', { class: 'link-where foreign' },
      'чужой адрес: ',
      h('span', { class: 'link-host' }, linkHost(url)),
      // Обычный пробел: перенос — между хостом и хвостом, а не посреди хоста.
      end ? ' ' : null,
      end ? h('span', { class: 'link-end' }, '· …/' + end) : null),
    h('div', { class: 'link-buttons' },
      isWebLink(url) ? actionLink('Открыть', url, 'link-button open', 'open-link:' + key) : null,
      copy));
}
