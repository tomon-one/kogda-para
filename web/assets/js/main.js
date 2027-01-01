// Запуск сайта, обработчики действий, синхронизация уведомлений и обновление по времени.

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

// Модули уже ссылаются на app из state.js, поэтому методы добавляются в существующий объект.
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
  /** Объединённое расписание нужно только для отображения. */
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
  /** По умолчанию используются полные названия предметов. */
  shortSubjects: function () { return store.get('shortSubjects') === true; },
  setShortSubjects: function (on) {
    store.set('shortSubjects', on);
    render();
  },
  /** Ключом пользовательского сокращения служит полное название предмета. */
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
  /** На узких экранах компактный вид включён по умолчанию. */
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
  /** Возврат к своему расписанию использует историю переходов. */
  toOwn: back,
  /** Если список уже есть в истории, кнопка «К списку» возвращает к нему без новой записи. */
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
  /** Добавление своей подгруппы не закрывает настройки. */
  addExtras: function (groups) {
    repo.addExtras(groups);
    syncPush(true);
    render();
    // После добавления группы кнопка исчезает. Фокус переходит на «Убрать» той же группы.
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
    // После удаления фокус остаётся на соседней кнопке «Убрать» или переходит на «Добавить другую группу».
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
  /** Результат изменения подписки показывается внизу экрана. */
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
 * До синхронизации могут приходить уведомления о прежней группе.
 * При сбое возможны пять повторов с интервалом в минуту.
 */
function syncPush(again) {
  clearTimeout(pushRetry);
  if (again) pushTries = 0;
  var run = ++pushSyncRun;
  push.sync(pushSubject()).then(function (result) {
    if (run !== pushSyncRun) return;
    if (result !== 'failed') {
      pushTries = 0;
      // После подтверждения подписки предупреждение в настройках больше не нужно.
      if (result === true && app.route.screen === 'settings') render();
      return;
    }
    if (++pushTries > 5) return;
    pushRetry = setTimeout(syncPush, 60 * 1000);
  });
}

/** Подписка относится к своей группе или преподавателю. У других групп отслеживается исчезновение из таблицы. */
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
    // Повторная запись настроек в истории заставила бы дважды нажать «Назад».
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
    // Уведомления должны учитывать смену группы или преподавателя.
    syncPush(true);
    home();
  }
  // При первом выборе без снимка запрашиваем расписание одновременно с meta.
  refresh(!!before || repo.isRefreshing(), false, mode !== 'extra');
}

// ——— часы ———

/**
 * Дата, звонки и длительность сбоя меняют содержимое экрана.
 * Проверка раз в 10 секунд учитывает задержки таймеров в фоновой вкладке.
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
    // Со сменой даты обновляются диапазон расписания и выбранный день.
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
  // При возврате на вкладку можно применить обновление сайта, если нет открытого диалога.
  if (workerUpdated && !document.querySelector('.overlay')) {
    location.reload();
    return;
  }
  // Возврат к открытой странице не всегда запускает проверку обновлений воркера.
  checkWorkerUpdate();
  tick();
  if (navigator.onLine) refreshOpenSection(false);
  // После минуты без обновлений при возврате на вкладку нужна новая проверка.
  if (Date.now() - state.lastRefresh > 60000) refresh(false, false);
  if (push.behind(pushSubject())) syncPush(true);
});

// При прежнем gen обычная проверка обновляет только время.
// Изменения выбора или расписания в другой вкладке требуют перерисовки.
window.addEventListener('storage', function (event) {
  if (store.scheduleChanged(event)) renderSoon();
});

// Смена состояния сети сразу обновляет предупреждение. При восстановлении связи обновляются и данные.
window.addEventListener('offline', tick);
window.addEventListener('online', tick);

// После поворота экрана или изменения масштаба подписи кнопок нужно измерить заново.
var fitPending = false;
// Ширина окна влияет на компактный режим. При его смене меняется и расположение разделов.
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
  // Событие установки может прийти уже после первой отрисовки кнопок.
  render();
});

// ——— запуск ———

window.__whensclassStarted = true;
// При несовпадении версий страницы и скриптов перезагрузка запрашивает файлы одной сборки.
// Ограничение до одной попытки на сборку предотвращает цикл.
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
// До первого показа нужно отделить соседнюю подгруппу в снимках до веб-0.2.0.
repo.migrateGroups();
applyTheme();
applyCompact();
countOpen();
// При открытии из сводки параметр day задаёт дату. В остальных случаях её определяет расписание.
var askedDay = noticeQuery.get('day');
state.wanted = /^\d{4}-\d{2}-\d{2}$/.test(askedDay || '') ? askedDay : repo.openingDate();
if (repo.chosen()) refresh(false, false);
onRoute();
testNotice();
registerWorker();
closeStaleChanges(collegeNow().date);
// Браузер мог сменить подписку между открытиями сайта.
syncPush();
// Уведомление из sw.js открывает личное расписание, даже если на экране была другая группа.
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', function (event) {
    if (event.data && event.data.t === 'exams') {
      go('exams');
      loadExams(true);
      return;
    }
    if (event.data && event.data.t === 'own' && repo.chosen()) {
      // Только сводка задаёт свою дату. Для других уведомлений действует обычное правило открытия.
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
