// Сайт «Когда пара?»: запуск, действия экранов, уведомления и часы.
//
// Состояние — state.js, отрисовка — render.js, переходы — route.js, списки и
// обновление — data.js, тема и сервис-воркер — site.js.

import * as repo from './repo.js';
import * as store from './store.js';
import * as push from './push.js';
import { fitLabels, snackbar, loadSectionView } from './ui/dom.js';
import { collegeNow, parseIso } from './time.js';
import { bellsOn, currentLessonNumber, parseTime, refreshDue } from './schedule.js';
import { state, app, OPENING } from './state.js';
import { render, renderSoon, focusKey, measureHead } from './render.js';
import { parseRoute, go, openTab, back, home, onRoute, stepsNow } from './route.js';
import { loadExams, loadLists, loadRetakes, loadRooms, refresh, refreshOpenSection } from './data.js';
import { mixedBuild } from './version.js';
import { applyCompact, applyTheme, changeTheme, closeReminders, closeStaleChanges, checkWorkerUpdate, compactView, countOpen, countReturn, registerWorker, testNotice, workerUpdated } from './site.js';

var installEvent = null;
var reportPending = false;

// Объект app — из state.js: его берут и модули, которые main.js импортирует,
// поэтому здесь он только получает методы.
Object.assign(app, {
  state: state,
  route: parseRoute(),
  go: go,
  openTab: openTab,
  back: back,
  canGoBack: function () { return !!repo.chosen(); },
  isTeacher: repo.isTeacher,
  chosen: repo.chosen,
  extras: repo.extras,
  saved: repo.saved,
  /** Своё расписание вместе с парами остальных выбранных групп — для экрана. */
  shown: repo.shown,
  fetchedAt: repo.fetchedAt,
  server: repo.serverState,
  serverBroken: repo.serverBroken,
  gone: repo.gone,
  goneSuspected: repo.goneSuspected,
  pinned: repo.pinned,
  now: collegeNow,
  scrollTarget: repo.openingDate,
  togglePin: repo.togglePin,
  theme: function () { return store.get('theme') || 'system'; },
  /** Короткие названия предметов; по умолчанию полные. */
  shortSubjects: function () { return store.get('shortSubjects') === true; },
  setShortSubjects: function (on) {
    store.set('shortSubjects', on);
    render();
  },
  /** Свои короткие названия: полное → как человек хочет видеть. */
  subjectShorts: function () { return store.get('subjectShorts') || {}; },
  subjectCatalog: repo.subjectCatalog,
  setSubjectShorts: function (changes) {
    var map = Object.assign(Object.create(null), store.get('subjectShorts') || {});
    Object.keys(changes).forEach(function (full) {
      var short = changes[full].trim();
      if (short) map[full] = short; else delete map[full];
    });
    store.set('subjectShorts', map);
  },
  setTheme: function (theme) {
    if (app.theme() === theme) return;
    store.set('theme', theme);
    changeTheme();
  },
  /** Тесные карточки: время одной строкой. Сам — на узком экране. */
  compact: compactView,
  setCompact: function (on) {
    store.set('compact', on);
    wasCompact = on;
    applyCompact();
  },
  /** «Стекло»: свет за страницей и матовые полосы (glass.css). */
  glass: function () { return store.get('glass') === true; },
  setGlass: function (on) {
    store.set('glass', on);
    if (on) store.set('vice', false);
    changeTheme();
  },
  /** «Vice»: закат вместо обычных цветов (vice.css), до 1 января 2027. */
  vice: function () { return store.get('vice') === true; },
  setVice: function (on) {
    store.set('vice', on);
    if (on) store.set('glass', false);
    changeTheme();
  },
  installPrompt: function () { return installEvent; },
  install: function () {
    if (!installEvent) return;
    installEvent.prompt();
    installEvent = null;
    render();
  },
  showReport: function () {
    if (reportPending) return;
    var route = app.route;
    reportPending = true;
    var pending = snackbar('Открываем сведения…');
    loadSectionView('report').then(function (show) {
      reportPending = false;
      pending.remove();
      if (app.route === route) show(app);
    }, function () {
      reportPending = false;
      pending.remove();
      if (app.route === route) snackbar('Сведения не загрузились. Повторите попытку');
    });
  },
  finishWelcome: function () {
    store.set('welcome', true);
    go('pick', true);
  },
  /** «Вернуться к своему расписанию» — шагом назад, как и «К списку». */
  toOwn: back,
  /** «К списку» — шагом назад, если пришли из списка, иначе заменой адреса. */
  toList: function (kind) {
    if (stepsNow() > 0) back();
    else go(kind, true);
  },
  loadLists: loadLists,
  loadExams: loadExams,
  loadRetakes: loadRetakes,
  loadRooms: loadRooms,
  refresh: refresh,
  pick: pick,
  /** Подгруппа своей группы из строки «Добавить» — остаёмся в настройках. */
  addExtras: function (groups) {
    repo.addExtras(groups);
    syncPush(true);
    render();
    // Фокус — на «Убрать» той же группы: кнопка «Добавить» исчезла, и фокус
    // упал бы на body.
    if (groups.length) focusKey('remove:' + groups[0].id);
    refresh(true, false);
  },
  removeExtra: function (id) {
    var list = repo.extras();
    var at = list.map(function (g) { return g.id; }).indexOf(id);
    var next = list[at + 1] || list[at - 1];
    repo.removeExtra(id);
    syncPush(true);
    render();
    // На соседнюю «Убрать» или на «Добавить другую группу».
    focusKey(next ? 'remove:' + next.id : 'add-group');
  },
  tally: function () { return store.get('tally') || { opens: 0, since: 0 }; },
  channelSeen: function () { return !!store.get('channelSeen'); },
  setChannelSeen: function () { store.set('channelSeen', 1); render(); },
  render: render,
  pushBlocker: push.blocker,
  pushBehind: function () { return push.behind(pushSubject()); },
  syncPush: syncPush,
  pushChoice: push.choice,
  pushIntended: push.intended,
  pushEnabled: push.enabled,
  /** Включить, поменять или выключить уведомления; ответ — снаружи, строкой внизу. */
  setPush: function (next) {
    var who = pushSubject();
    if (!who) return;
    var saving = push.update(next, who);
    render();
    saving.then(function () {
      if (app.pushBehind()) syncPush(true);
      render();
    }, function (error) {
      snackbar(PUSH_FAILS[error && error.reason] || 'Браузер не дал подписаться на уведомления');
      render();
    });
  },
});

var PUSH_FAILS = {
  denied: 'Браузер не разрешил уведомления',
  network: 'Нет связи с сервером — уведомления не включились',
  timeout: 'Сервер не ответил — уведомления не включились',
  server: 'Сервер не принял подписку',
  busy: 'Сервер занят, попробуйте через минуту',
  off: 'На сервере уведомления ещё не настроены',
};

var pushRetry = null;
var pushTries = 0;
var pushSyncRun = 0;

/**
 * Служба должна знать нынешнюю подписку и группу. Не вышло — повторить через
 * минуту, до пяти раз, а не ждать перезагрузки: всё это время приходило бы о
 * прежней группе.
 */
function syncPush(again) {
  clearTimeout(pushRetry);
  if (again) pushTries = 0;
  var run = ++pushSyncRun;
  push.sync(pushSubject()).then(function (result) {
    if (run !== pushSyncRun) return;
    if (result !== 'failed') {
      pushTries = 0;
      // Строка «сервер ещё не знает» в настройках — убрать.
      if (result === true && app.route.screen === 'settings') render();
      return;
    }
    if (++pushTries > 5) return;
    pushRetry = setTimeout(syncPush, 60 * 1000);
  });
}

/** Своя группа или преподаватель и группы, для которых отслеживается пропажа. */
function pushSubject() {
  var own = repo.chosen();
  if (!own) return null;
  var extras = Object.create(null);
  repo.extras().forEach(function (group) {
    extras[group.id] = (group.name || group.id).replace(/\s+/g, ' ').trim() || group.id;
  });
  return { kind: repo.isTeacher() ? 'teacher' : 'group', id: own.id, extras: extras };
}

function pick(mode, row) {
  var before = repo.chosen();
  if (mode === 'extra') {
    repo.addExtras([row]);
    syncPush(true);
    // В настройки — шагом назад, а не новой записью: иначе «назад» оттуда
    // снова открыл бы настройки.
    if (app.route.screen === 'pick' && stepsNow() > 0) back();
    else if (app.route.screen !== 'settings') go('settings', true);
    else render();
  } else {
    var wasTeacher = repo.isTeacher();
    if (mode === 'self') repo.selectSelf(row);
    else repo.selectGroup(row);
    if (before && (before.id !== row.id || wasTeacher !== repo.isTeacher())) {
      closeReminders((wasTeacher ? 'teacher:' : 'group:') + before.id);
    }
    state.wanted = OPENING;
    // Уведомления — о новой своей группе, а не о прежней.
    syncPush(true);
    home();
  }
  // При первом выборе без снимка запрашиваем расписание одновременно с meta.
  refresh(!!before || repo.isRefreshing(), false, mode !== 'extra');
}

// ——— часы ———

/**
 * Что на экране меняется со временем: дата колледжа, звонок, а при сбое —
 * минуты «уже N минут». Сверяемся каждые 10 секунд: таймер к звонку браузер
 * в фоне всё равно придержит.
 */
function clockKey() {
  try {
    return clockKeyOf();
  } catch (e) {
    return String(Date.now());
  }
}

function clockKeyOf() {
  var now = collegeNow();
  var schedule = repo.saved();
  var bells = bellsOn((app.route.id && state.other && state.other.schedule) || schedule, now.date);
  var passed = 0;
  Object.keys(bells).forEach(function (n) {
    (bells[n] || []).forEach(function (t) {
      var sec = parseTime(t);
      if (sec != null && sec < now.sec) passed++;
    });
  });
  var key = now.date + '|' + passed + '|' + currentLessonNumber(bells, now.date, now) +
    '|' + new Date().toDateString();
  var server = repo.serverState();
  if (repo.serverBroken() && server.since) {
    key += '|' + Math.floor((Date.now() - parseIso(server.since)) / 60000);
  }
  return key;
}

var lastKey = clockKey();
var lastDate = collegeNow().date;
var wasOffline = navigator.onLine === false;

function tick() {
  var key = clockKey();
  // При возврате сети браузер может сменить onLine без события online.
  var offline = navigator.onLine === false;
  if (key === lastKey && offline === wasOffline) return;
  var reconnected = wasOffline && !offline;
  wasOffline = offline;
  lastKey = key;
  var date = collegeNow().date;
  var newDay = date !== lastDate;
  if (newDay) {
    // Новые сутки — снова к сегодняшнему дню и за свежим окном.
    lastDate = date;
    state.wanted = date;
    // «Vice» истекает по часам колледжа.
    applyTheme();
    closeStaleChanges(date);
  }
  if (reconnected) {
    refreshOpenSection(false);
    if (app.pushBehind()) syncPush(true);
  }
  if (newDay || reconnected) refresh(false, false);
  renderSoon();
}

var refreshOffset = 15 + Math.floor(Math.random() * 30);
setInterval(function () {
  tick();
  if (document.visibilityState === 'visible' && app.route.screen === 'main' && navigator.onLine &&
      !state.refreshing && repo.chosen() &&
      refreshDue(repo.saved(), Date.now(), state.lastRefresh, refreshOffset)) {
    refresh(false, false);
  }
}, 10000);

setInterval(function () {
  // Сверить выбор, ключ и возможности службы, пока страница открыта.
  if (push.enabled()) syncPush(true);
}, 60 * 60 * 1000);

document.addEventListener('visibilitychange', function () {
  if (document.visibilityState === 'hidden') return;
  countReturn();
  // Сайт обновился, пока вкладка была открыта, — показать новый, пока человек
  // ничего не делает на странице.
  if (workerUpdated && !document.querySelector('.overlay')) {
    location.reload();
    return;
  }
  // Значок и вкладка из памяти сами за новой сборкой не ходят — спросить.
  checkWorkerUpdate();
  tick();
  if (navigator.onLine) refreshOpenSection(false);
  // Вернулись на страницу — сверить, не прошло ли и минуты.
  if (Date.now() - state.lastRefresh > 60000) refresh(false, false);
  if (push.behind(pushSubject())) syncPush(true);
});

// Другая вкладка сменила выбор или обновила пары. Обычная проверка при
// том же gen меняет только строку времени и оставила бы прежние занятия.
window.addEventListener('storage', function (event) {
  if (store.scheduleChanged(event)) renderSoon();
});

// Сеть пропала или вернулась — плашка сразу, а с сетью и свежее расписание.
window.addEventListener('offline', tick);
window.addEventListener('online', tick);

// Поворот, увеличение текста в браузере — надписи кнопок подгоняются заново.
var fitPending = false;
// Компактность решает и ширину окна: в компактном виде уезжают ряды разделов,
// поэтому смена вида — это перестройка экрана, а не только класс на html.
var wasCompact = compactView();
window.addEventListener('resize', function () {
  if (fitPending) return;
  fitPending = true;
  window.requestAnimationFrame(function () {
    fitPending = false;
    var compact = compactView();
    if (compact !== wasCompact) {
      wasCompact = compact;
      applyCompact();
      render();
    } else {
      fitLabels(document.body);
      measureHead();
    }
  });
});

window.addEventListener('beforeinstallprompt', function (e) {
  e.preventDefault();
  installEvent = e;
  // Кнопка внизу своего расписания — сразу: событие приходит уже после первой отрисовки.
  render();
});

// ——— запуск ———

window.__whensclassStarted = true;
// Страница и скрипты разных сборок — один раз перезагрузить: новый воркер
// отдаст целую новую. Один раз на сборку, чтобы не крутиться при поломке.
var mixed = mixedBuild();
if (mixed) {
  try {
    if (sessionStorage.getItem('mixed-reload') !== mixed) {
      sessionStorage.setItem('mixed-reload', mixed);
      location.reload();
    }
  } catch (e) { /* без хранилища — не рисковать петлёй */ }
}
// Открыли по уведомлению «выберите заново» (sw.js).
var noticeQuery = new URLSearchParams(location.search);
if (noticeQuery.get('gone') === '1') {
  repo.expectGone(noticeQuery.get('who'));
  history.replaceState(history.state, '', location.pathname + location.hash);
}
// Снимок до веб-0.2.0 склеен с парами соседней подгруппы — до первого показа.
repo.migrateGroups();
applyTheme();
applyCompact();
countOpen();
// К сегодняшнему дню и на первом заходе, а не только при смене экрана, иначе
// наверху стоял бы понедельник.
// «?day=2026-11-19» — адрес из нажатой сводки: открываем тот день, о котором она.
var askedDay = noticeQuery.get('day');
state.wanted = /^\d{4}-\d{2}-\d{2}$/.test(askedDay || '') ? askedDay : repo.openingDate();
if (repo.chosen()) refresh(false, false);
onRoute();
testNotice();
registerWorker();
closeStaleChanges(collegeNow().date);
// Служба должна знать нынешнюю подписку: браузер мог сменить её сам.
syncPush();
// Нажатие на уведомление по открытой странице — к своему расписанию, а не к
// открытому чужому (sw.js).
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', function (event) {
    if (event.data && event.data.t === 'exams') {
      go('exams');
      loadExams(true);
      return;
    }
    if (event.data && event.data.t === 'own' && repo.chosen()) {
      // Из сводки приходит день, о котором она; из остальных уведомлений — день открытия.
      var asked = /^\d{4}-\d{2}-\d{2}$/.test((event.data && event.data.day) || '') ? event.data.day : null;
      state.wanted = asked || repo.openingDate();
      home();
      if (event.data.gone) {
        repo.expectGone(event.data.who);
        refresh(true, false);
      }
    }
  });
}
