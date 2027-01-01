// Занятость аудиторий и совпадения пар определяются по таблице (docs/api.md, /v2/rooms).
// Фактическая доступность кабинетов может отличаться из-за переносов и мероприятий.

import { h, spinner, loadFailed, shiftBack, failureText, registerSectionView } from './dom.js';
import { addDays, dayTitle, plural } from '../time.js';
import { currentLessonNumber, lessonTime, openingDay, parseTime } from '../schedule.js';

// Момент окончания пары включён в интервал, как и в schedule.js.

/** Для сегодняшнего дня выбирается текущая или ближайшая пара, после занятий — последняя. Для других дат — первая. */
function defaultPair(body, numbers, now) {
  if (!numbers.length) return 1;
  if (body.date !== now.date) return numbers[0];
  for (var i = 0; i < numbers.length; i++) {
    var end = parseTime(body.bells[numbers[i]][1]);
    if (end != null && now.sec <= end) return numbers[i];
  }
  return numbers[numbers.length - 1];
}

function chip(label, on, onclick, key) {
  return h('button', { type: 'button', class: 'chip' + (on ? ' on' : ''), 'aria-pressed': on ? 'true' : 'false', 'data-key': key, onclick: onclick }, label);
}

function dayLabel(date, today) {
  if (date === today) return 'Сегодня';
  if (date === addDays(today, 1)) return 'Завтра';
  return dayTitle(date, today).split(',')[0];
}

/** Каждое занятие в кабинете получает отдельную строку. */
function busyLine(room, entries) {
  return h('div', { class: 'room-busy' },
    h('div', { class: 'room-name' }, room),
    entries.map(function (e) {
      // Неразрывный пробел удерживает разделитель рядом с названием предмета.
      return h('div', { class: 'room-use' },
        h('span', { class: 'room-group' }, e.g),
        ' ' + e.s + (e.t && e.t.length ? '\u00a0· ' + e.t[0] : ''));
    }));
}

/** В списке доступны первые три даты из ответа /v2/rooms. */
var DAYS_SHOWN = 3;
/** Сколько длится появление после смены дня или пары (motion.css, rooms-enter). */
var ENTER_MS = 260;

/** После перерисовки анимация выбора дня или пары продолжается с прежнего места. */
function entering(el, st, cls) {
  var since = Date.now() - st.changedAt;
  if (since < ENTER_MS) {
    el.classList.add(cls || 'rooms-enter');
    shiftBack(el, since);
  }
  return el;
}

export function roomsView(app) {
  var wrap = h('div', { class: 'rooms' });
  var now = app.now();
  var st = app.state.roomsUi || (app.state.roomsUi = { date: null, pair: null, changedAt: 0 });
  // При смене даты выбор сбрасывается, чтобы раздел вновь открывался на текущем дне.
  if (st.on && st.on !== now.date) {
    st.date = null;
    st.pair = null;
  }
  st.on = now.date;
  var date = st.date || now.date;
  var body = app.state.rooms[date];

  function pick(change) {
    change();
    st.changedAt = Date.now();
    app.render();
  }

  /** Пока выбранный день загружается, список дат доступен из кэша других дней. */
  function dayChips(days, selected) {
    return h('div', null, h('span', { class: 'chips-label muted' }, 'День'), h('div', { class: 'chips' }, days.map(function (d) {
      var c = chip(dayLabel(d, now.date), d === selected, function () {
        if (d === selected) return;
        pick(function () { st.date = d; st.pair = null; });
      }, 'room-day:' + d);
      return d === selected && d === st.date && body && typeof body === 'object' ? entering(c, st, 'chip-enter') : c;
    })));
  }

  // Частота повторного запроса определяется ROOMS_FRESH_MS в data.js.
  app.loadRooms(date, false);
  if (body === 'missing' && st.date) {
    st.date = null;
    st.pair = null;
    return roomsView(app);
  }
  if (!body || body === 'failed' || body === 'missing') {
    if (st.date) {
      var other = Object.values(app.state.rooms).find(function (b) {
        return b && b.days && b.days.indexOf(date) >= 0 && b.days[0] >= now.date;
      });
      if (other) wrap.appendChild(dayChips(other.days.slice(0, DAYS_SHOWN), date));
    }
    wrap.appendChild(!body ? spinner() : loadFailed(
      body === 'missing' ? 'Сегодняшнего дня в таблице колледжа нет.' : 'Аудитории не загрузились. ' + failureText(app.state.failedBy['rooms:' + date]),
      body === 'failed' ? function () { app.loadRooms(date, true); } : null));
    return wrap;
  }

  var numbers = Object.keys(body.bells || {}).map(Number).sort(function (a, b) { return a - b; });
  var days = (body.days && body.days.length ? body.days : [body.date]).slice(0, DAYS_SHOWN);
  // После последнего звонка автоматически открывается следующая доступная дата.
  // Проверка missing предотвращает цикл возвратов, если эта дата исчезла из таблицы.
  if (!st.date && body.date === now.date && days.length > 1 && numbers.length &&
      app.state.rooms[days[1]] !== 'missing' && openingDay(body.bells, now) !== now.date) {
    st.date = days[1];
    st.pair = null;
    return roomsView(app);
  }

  wrap.appendChild(dayChips(days, body.date));

  var pair = numbers.indexOf(st.pair) >= 0 ? st.pair : defaultPair(body, numbers, now);
  var time = lessonTime(body.bells, pair);
  var running = currentLessonNumber(body.bells, body.date, now);
  wrap.appendChild(h('div', null, h('span', { class: 'chips-label muted' }, 'Пара'), h('div', { class: 'chips pairs' }, numbers.map(function (n) {
    var c = chip(String(n), n === pair, function () {
      if (n === pair) return;
      pick(function () { st.pair = n; });
    }, 'room-pair:' + n);
    if (n === running) {
      c.classList.add('now');
      c.title = 'Идёт сейчас';
    }
    return n === pair && n === st.pair ? entering(c, st, 'chip-enter') : c;
  }))));
  wrap.appendChild(entering(h('p', { class: 'room-when' }, pair + ' пара' + (time ? ', ' + time : '')
    + (pair === running ? ' · идёт сейчас' : '')), st));

  var busy = (body.busy || {})[pair] || {};
  var clashes = (body.clashes || []).filter(function (c) { return c.n === pair; });
  var picked = h('div', { class: 'rooms-picked' });
  var places = Object.create(null);

  (body.buildings || []).forEach(function (b) {
    var free = 0;
    var floors = Object.create(null);
    b.rooms.forEach(function (r) {
      // В списке занятых нужен корпус. В карточке свободных он уже в заголовке.
      var number = r.room.indexOf(b.name + ' ') === 0 ? r.room.slice(b.name.length + 1) : r.room;
      if (b.name !== 'Главный корпус') places[r.room] = b.name + ', ' + number;
      if (busy[r.room]) return;
      free++;
      (floors[r.floor] = floors[r.floor] || []).push(number);
    });
    // Колонка этажей нужна, только если известен этаж хотя бы одного свободного кабинета.
    var labelled = Object.keys(floors).some(function (f) { return !!f; });
    picked.appendChild(h('div', { class: 'list-card room-card' },
      h('div', { class: 'room-building' }, b.name),
      // Общее число кабинетов включает только аудитории, встречающиеся в расписании.
      h('div', { class: 'room-count muted' }, 'свободно ' + free + ' из ' + plural(b.rooms.length, 'кабинета', 'кабинетов', 'кабинетов')),
      free ? Object.keys(floors).sort().map(function (f) {
        return h('div', { class: 'room-floor' },
          // Пустая подпись сохраняет выравнивание кабинетов без известного этажа.
          labelled ? h('span', { class: 'room-floor-label muted' }, f ? f + ' этаж' : '') : null,
          h('div', { class: 'room-free' }, floors[f].map(function (room) {
            return h('span', { class: 'room-chip' }, room);
          })));
      }) : h('p', { class: 'nothing' }, 'Свободных по расписанию нет.')));
  });

  if (clashes.length) {
    // Для одновременных занятий в одном кабинете расписание не позволяет определить фактическое место.
    picked.appendChild(h('h3', { class: 'section-title' }, 'Две пары в одном кабинете'));
    picked.appendChild(h('p', { class: 'room-note top' }, 'По таблице здесь в одно время разные пары — уточните, где ваша.'));
    picked.appendChild(h('div', { class: 'list-card' }, clashes.map(function (c) { return busyLine(places[c.room] || c.room, c.lessons); })));
  }

  var taken = Object.keys(busy);
  if (taken.length) {
    var details = h('details', { class: 'room-taken', open: !!st.takenOpen },
      h('summary', { class: 'section-title' }, 'Кто где занят — ' + plural(taken.length, 'кабинет', 'кабинета', 'кабинетов')));
    // Пока список свёрнут, смена пары не строит строки каждого занятого кабинета.
    function showTaken() {
      st.takenOpen = details.open;
      if (!details.open || details.childElementCount > 1) return;
      details.appendChild(h('div', { class: 'list-card' }, taken.sort().map(function (room) {
        return busyLine(places[room] || room, busy[room]);
      })));
    }
    details.addEventListener('toggle', showTaken);
    if (st.takenOpen) showTaken();
    picked.appendChild(details);
  }
  wrap.appendChild(entering(picked, st));

  wrap.appendChild(h('p', { class: 'room-note' },
    'Показано по расписанию колледжа. В списке — кабинеты, где по нему бывают пары; переносов и мероприятий в нём нет.' +
    (body.unread && body.unread.length ? ' Не учтены кабинеты ' + plural(body.unread.length, 'группы', 'групп', 'групп') +
      ', у которых день не прочитан: ' + body.unread.join(', ') + '.' : '') +
    (body.unpublished ? ' Не учтены кабинеты ' + plural(body.unpublished, 'группы', 'групп', 'групп') +
      ', которым колледж ещё не выложил этот день.' : '')));
  return wrap;
}

registerSectionView('rooms', roomsView);
