// Отрисовка, навигация и обновление используют общие объекты состояния. Их ссылки должны оставаться неизменными.

export var root = document.getElementById('app');

export var OPENING = 'opening';

// У двух графиков одна вкладка, но свои адреса для ссылок и уведомлений.
var SECTIONS = ['retakes', 'rooms', 'exams'];

export function isSection(kind) { return SECTIONS.indexOf(kind) >= 0; }

/** Порядок верхних вкладок: у преподавателя его раздел первым. */
export function tabOrder(teacherMode) { return teacherMode ? ['teachers', 'students'] : ['students', 'teachers']; }

export function routeNeedsLists(route) {
  return route.screen === 'pick' || route.screen === 'settings' ||
    route.kind === 'groups' || route.kind === 'teachers' || route.kind === 'retakes';
}

export var state = {
  refreshing: false,
  flash: false,
  refreshFailed: false,
  groups: null,
  teachers: null,
  /** У графиков пересдач и экзаменов null означает ожидание данных, 'failed' — ошибку запроса. */
  retakes: null,
  exams: null,
  /** Состояние /v2/rooms по датам. 'failed' означает ошибку, 'missing' — отсутствие дня в таблице. */
  rooms: {},
  roomsUi: null,
  other: null,
  queries: {},
  /** Последний путь каждой вкладки хранится отдельно, чтобы вернуться к открытому расписанию без повторного поиска. */
  opened: {},
  // Первый видимый день сохраняется для каждого пути, например teachers/<id>.
  openedTop: {},
  // День для восстановления при переключении вкладки.
  restoreTop: null,
  // Переход из «Пересдач» к преподавателю не должен менять выбор на вкладке преподавателей.
  viaRetakes: null,
  /**
   * Дата отложенной прокрутки. OPENING определяется по звонкам после загрузки расписания.
   * Значение null оставляет прокрутку пользователю.
   */
  wanted: null,
  lastRefresh: 0,
  /** Время начала вращения сохраняет фазу индикатора при перерисовке. */
  spinStart: 0,
  /** Индикатор вращается до ответа сервера (spinning), затем завершает оборот (spinningDown). */
  spinning: false,
  spinningDown: false,
  flashAt: 0,
  comparisonAt: 0,
  /** Для каждого графика и дня в «Аудиториях» хранится причина ошибки — 'server' или 'net'. */
  failedBy: {},
};

/** Класс и время начала перехода позволяют продолжить анимацию после перерисовки. */
export var nav = { cls: null, at: 0, depth: null, appear: false };

/** Общий объект экранов ui/. main.js добавляет методы до первой отрисовки. */
export var app = {};
