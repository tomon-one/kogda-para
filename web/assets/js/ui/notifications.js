// Раздел «Уведомления» в настройках и окно выбора минут напоминания
// (SettingsSections.kt, ReminderDialog.kt). Подписку ведёт push.js.

import { h, actionButton, isIos, isIpad, isAndroid, isChrome, dialog, disclosure, closeDialog, section } from './dom.js';
import { durationShort, tileLabel } from '../format.js';
import { DIGEST_MAX, DIGEST_MIN, REMIND_CHOICES, lastDigest, lastRemind, revoked, service } from '../push.js';
import { timeText } from '../time.js';
import { CHANNEL } from '../store.js';

export function switchRow(label, on, onChange, key, hint) {
  var input = h('input', { type: 'checkbox', role: 'switch', class: 'switch', 'aria-label': label, 'data-key': key });
  input.checked = on;
  input.addEventListener('change', function () { onChange(input.checked); });
  return h('label', { class: 'switch-row' },
    h('span', null, label, hint ? h('span', { class: 'switch-hint' }, hint) : null), input);
}

function timing(id, enabled, button) {
  button.disabled = !enabled;
  var previous = document.getElementById(id);
  var panel = h('div', { id: id, class: 'push-timing' + (enabled ? ' open' : ''), inert: !enabled },
    h('div', null, button));
  if (previous && previous.getClientRects().length && panel.animate &&
      !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    // При ответе сервера экран перестраивается посреди перехода.
    var fraction = Math.min(1, previous.getBoundingClientRect().height / (previous.firstChild.scrollHeight || 1));
    var target = enabled ? 1 : 0;
    var distance = Math.abs(target - fraction);
    if (distance > 0.01) panel.animate([
      { gridTemplateRows: fraction + 'fr' }, { gridTemplateRows: target + 'fr' },
    ], { duration: 200 * distance, easing: 'ease-out' });
  }
  return panel;
}

/** Служба определяет время и содержание уведомлений. Ограничения браузера указаны рядом с настройками. */
export function notifications(app, teacherMode) {
  var ios = isIos();
  // Падежные формы названия устройства для подсказок на iPhone и iPad.
  var device = isIpad() ? ['айпаде', 'айпада'] : ['айфоне', 'айфона'];
  var title = 'Уведомления';
  var why = app.pushBlocker();
  if (why === 'home') {
    // На домашнем экране iOS используется отдельное хранилище, поэтому выбор из Safari нужно повторить (WebKit 181849).
    return section(title, h('p', null, 'На ' + device[0] + ' уведомления приходят только сайту со значком на экране ' +
      '«Домой», на iOS 16.4 и новее. Добавьте значок по подсказке во вкладке «Сайт» и откройте его: там ' +
      (teacherMode ? 'выберите себя' : 'выберите группу') + ' ещё раз (у значка свои настройки) и включите уведомления.'));
  }
  if (why === 'webview') {
    return section(title, h('p', null, 'Во встроенном браузере приложения уведомлений нет — откройте ' +
      'сайт в Chrome, Яндекс Браузере или любом другом. ' +
      (teacherMode ? 'Себя там придётся выбрать ещё раз.' : 'Выбор группы там придётся сделать ещё раз.')));
  }
  if (why === 'unsupported') {
    // В приватном окне Firefox отключены сервис-воркеры. В обычном режиме уведомления могут работать.
    return section(title, h('p', null, ios
      ? 'Этот браузер не умеет уведомления сайтов: нужна iOS 16.4 или новее.'
      : 'Этот браузер не умеет уведомления сайтов или не даёт их в этом окне — например, в приватном.'));
  }
  if (why === 'denied') {
    // Подсказка зависит от платформы. В режиме инкогнито Chrome выдача разрешения недоступна.
    return section(title, h('p', null, ios
      ? 'Уведомления запрещены: разрешите их в настройках ' + device[1] + ' — «Уведомления» → «Когда пара?' +
        (CHANNEL === 'tested' ? ' tested' : '') + '».'
      : 'Уведомления для этого сайта запрещены в настройках браузера или это окно инкогнито — ' +
        'разрешите их в настройках браузера, в обычном окне.'));
  }

  // После отзыва разрешения переключатели должны отражать фактическое состояние уведомлений.
  var lost = revoked();
  var now = lost ? { changes: false, remind: 0, digest: 0 } : app.pushIntended();
  function change(value) {
    var next = Object.assign({}, lost ? now : app.pushIntended(), value);
    var hasConsent = now.changes || now.remind || now.digest || (!lost && app.pushEnabled());
    if (hasConsent || (!next.changes && !next.remind && !next.digest)) {
      app.setPush(next);
      return;
    }
    // Перед первой отправкой данных на сервер требуется согласие.
    // До подтверждения переключатель остаётся выключенным, поскольку диалог можно закрыть без ответа.
    app.render();
    // В подсказке перечислены сохраняемые данные подписки и служба доставки.
    dialog('Включить уведомления?', [
      h('p', null, 'Сервер сохранит подписку этого браузера, ' +
        (teacherMode ? 'выбранного преподавателя' : 'выбранные группы') +
        ' и настройки уведомлений. При отключении уведомлений запись удалится.'),
      disclosure('Какие данные хранятся', 'push-data', h('div', null,
        h('p', null, 'В подписке есть адрес и ключи доставки, версия сайта и даты последнего обращения ' +
          'и первой успешной доставки. Сервер также отмечает, что уже сообщил о пропаже ' +
          (teacherMode ? 'преподавателя' : 'группы') + ' из таблицы.'),
        h('p', null, 'Служба доставки браузера видит время получения. Текст сообщения зашифрован.'))),
      h('div', { class: 'push-consent-actions' },
        actionButton('Отмена', closeDialog, 'natural-action'),
        actionButton('Включить', function () { closeDialog(); app.setPush(next); }, 'natural-action')),
    ], [], { cls: 'push-consent' });
  }

  var remind = now.remind || lastRemind();
  var digest = now.digest || lastDigest();
  var body = [
    lost ? h('p', { class: 'warning small' }, 'Браузер отключил уведомления этого сайта — включите их снова.') : null,
    // До подтверждения смены группы сервер может отправлять уведомления о прежней.
    !lost && app.pushBehind() ? h('p', { class: 'warning small' },
      'Выбор групп или преподавателя ещё не обновился на сервере.') : null,
    h('div', { class: 'push-option' },
      switchRow('Напоминать о паре', now.remind > 0, function (on) {
        change({ remind: on ? remind : 0 });
      }, 'push-remind'),
      h('p', { class: 'muted small' }, 'Напоминание о первой паре дня или между парами.'),
      timing('push-remind-timing', now.remind > 0,
        actionButton('За ' + durationShort(remind), function () {
          timeDialog('remind', remind, function (minute) { change({ remind: minute }); });
        }, 'natural-action', 'remind-minutes', 'Изменить напоминание за ' + durationShort(remind)))),
    h('div', { class: 'push-option' },
      switchRow('Сообщать об изменениях', now.changes, function (on) {
        change({ changes: on });
      }, 'push-changes'),
      h('p', { class: 'muted small' }, 'Отмены и замены на сегодня и завтра, новые ссылки на экзамены.')),
    h('div', { class: 'push-option' },
      switchRow('Вечерняя сводка', now.digest > 0, function (on) {
        change({ digest: on ? digest : 0 });
      }, 'push-digest'),
      h('p', { class: 'muted small' }, 'Первая пара завтрашнего дня.'),
      timing('push-digest-timing', now.digest > 0,
        actionButton('В ' + timeText(digest), function () {
          timeDialog('digest', digest, function (minute) { change({ digest: minute }); });
        }, 'natural-action', 'digest-time', 'Изменить время вечерней сводки в ' + timeText(digest)))),
  ];
  if (!teacherMode && app.extras().length) {
    body.push(h('p', { class: 'muted small push-note' }, 'Уведомления о занятиях приходят для ' + app.chosen().name + '.'));
  }
  body.push(h('p', { class: 'muted small push-note' }, 'Доставка через ' + service() +
    '. Уведомление может опоздать или не прийти.' +
    (isAndroid() && isChrome() ? ' Проверьте также «Возможный спам» в Chrome.' : '')));
  return section(title, body);
}

/** Допустимый интервал напоминания должен совпадать с проверкой в server/rust-parser/src/push_store.rs. */
var REMIND_MIN = 10;
var REMIND_MAX = 240;

/** Для сводки выбирают время по часам колледжа, для напоминания — минуты до занятия. */
function timeDialog(kind, current, onPick) {
  var digest = kind === 'digest';
  var quick = digest ? [17 * 60, 18 * 60, 19 * 60, 20 * 60, 21 * 60, 22 * 60] : REMIND_CHOICES;
  var custom = quick.indexOf(current) < 0;
  var fields = [];

  function field(label, unit, value) {
    var input = h('input', {
      type: 'text', inputmode: 'numeric', pattern: '[0-9]*', maxlength: digest ? '2' : '3', autocomplete: 'off',
      class: 'own-input', placeholder: digest ? null : 'Например, 47', 'aria-label': label,
      value: custom ? value : '',
    });
    fields.push(input);
    input.addEventListener('input', function () {
      var digits = input.value.replace(/[^0-9]/g, '').slice(0, input.maxLength);
      if (digits !== input.value) input.value = digits;
      update();
    });
    input.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      submit();
    });
    return h('label', { class: 'own-field' }, input, h('span', { class: 'own-unit', 'aria-hidden': 'true' }, unit));
  }

  var hours = digest ? field('Часы', 'ч', Math.floor(current / 60)) : null;
  var minutes = digest ? field('Минуты', 'мин', ('0' + (current % 60)).slice(-2))
    : field('Своё время, минут', 'мин', current);
  var done = actionButton('Готово', submit);
  var hint = h('p', { class: 'muted small own-hint' }, digest
    ? 'С ' + timeText(DIGEST_MIN) + ' до ' + timeText(DIGEST_MAX)
    : 'От ' + REMIND_MIN + ' до ' + REMIND_MAX + ' минут (' + (REMIND_MAX / 60) + ' часа)');

  function value() {
    if (fields.some(function (input) { return !input.value; })) return 0;
    var n = Number(fields[0].value);
    if (!digest) return n >= REMIND_MIN && n <= REMIND_MAX ? n : 0;
    var m = Number(fields[1].value);
    var all = n * 60 + m;
    return m < 60 && all >= DIGEST_MIN && all <= DIGEST_MAX ? all : 0;
  }

  function update() {
    var minute = value();
    done.disabled = !minute;
    hint.classList.toggle('error', !minute && fields.some(function (input) { return !!input.value; }));
    if (!digest) minutes.classList.toggle('chosen', custom && minute === current);
  }
  function choose(minute) {
    if (!minute) return;
    closeDialog();
    onPick(minute);
  }
  function submit() { choose(value()); }
  update();

  dialog(digest ? 'Вечерняя сводка' : 'За сколько предупредить', [
    h('div', { class: 'dialog-caption' }, 'Быстрый выбор'),
    h('div', { class: 'tiles', role: 'radiogroup', 'aria-label': 'Быстрый выбор' }, quick.map(function (minute) {
      var label = digest ? [timeText(minute)] : tileLabel(minute);
      var on = minute === current;
      return h('button', {
        type: 'button', role: 'radio', 'aria-checked': String(on), 'aria-label': digest ? label[0] : durationShort(minute),
        class: 'tile' + (on ? ' on' : ''), onclick: function () { choose(minute); },
      }, h('span', { class: 'tile-number' }, label[0]), label[1] ? h('span', { class: 'tile-unit' }, label[1]) : null);
    })),
    h('div', { class: 'dialog-caption' }, 'Своё время'),
    h('div', { class: 'own-row' }, hours, minutes, done),
    hint,
  ], [], { close: true, cls: digest ? 'remind-dialog digest-dialog' : 'remind-dialog' });
}
