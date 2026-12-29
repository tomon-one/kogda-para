// Состояние страницы — одно на отрисовку, переходы и обновление: поля
// объектов меняет любой из них, сами объекты не подменяются.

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
  /** Лист пересдач (ответ /v2/retakes); null — грузится, 'failed' — не загрузился. */
  retakes: null,
  exams: null,
  /** Аудитории по дню: ответ /v2/rooms, 'failed' — не загрузились, 'missing' — дня в листе нет. */
  rooms: {},
  roomsUi: null,
  other: null,
  queries: {},
  /**
   * Что было открыто на вкладке — адрес после «#» («teachers/<id>», «groups»,
   * «» — своё): вернулся на неё — туда же, а не к списку и поиску заново.
   */
  opened: {},
  // День наверху открытого расписания, когда с него ушли, — по пути «teachers/id»:
  // вкладка возвращает к пролистанному.
  openedTop: {},
  // Вкладку нажали — к какому дню вернуть открытое на ней.
  restoreTop: null,
  // Преподаватель открыт из «Пересдач» (id) — не память вкладки «Преподавателям».
  viaRetakes: null,
  /**
   * День, к которому надо прокрутить, когда он появится; null — человек листает сам.
   * OPENING — день открытия по звонкам того расписания, что ещё не пришло.
   */
  wanted: null,
  lastRefresh: 0,
  /** Когда начал крутиться ⟳: новый значок после перестройки продолжает с той же фазы. */
  spinStart: 0,
  /** Запрос кончился, значок доводит оборот. */
  spinning: false,
  spinningDown: false,
  flashAt: 0,
  comparisonAt: 0,
  /** Почему не загрузились пересдачи ('retakes') и аудитории дня ('rooms:<день>'): 'server' или 'net'. */
  failedBy: {},
};

/** Въезд экрана: каким классом и когда начался — перестройка его продолжает. */
export var nav = { cls: null, at: 0, depth: null, appear: false };

/**
 * Сайт для экранов (ui/): что показать и что делать по нажатию. Методы ему
 * даёт main.js при запуске, до первой отрисовки.
 */
export var app = {};
