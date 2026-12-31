package ru.whensclass.ui

import ru.whensclass.data.ALL_GROUPS
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.padding
import androidx.compose.ui.zIndex
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import ru.whensclass.data.GroupDto
import ru.whensclass.data.RetakesDto
import ru.whensclass.data.RoomsAnswer
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.ScheduleStore
import ru.whensclass.data.sheetLink
import ru.whensclass.widget.collegeToday
import ru.whensclass.widget.formatFetchedAt
import ru.whensclass.widget.serviceLine
import ru.whensclass.widget.plural

/** Главный экран: расписание на неделю, вкладки студентов и преподавателей, плашки сбоя и пропажи группы. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodayScreen(
    /** Нижний ряд вкладок стоит при листании (настройка «Второй ряд вкладок остаётся на месте»). */
    rowStays: Boolean = false,
    /** Компактный вид карточек (настройка «Компактный вид»). */
    compact: Boolean? = null,
    showAnthem: Boolean = false,
    startDay: String? = null,
    /** Растёт на каждое открытие с днём по живому экрану (onNewIntent). */
    startKey: Int = 0,
    groupName: String,
    teachers: () -> List<GroupDto>?,
    loadTeacherSchedule: suspend (String) -> ru.whensclass.data.ScheduleAnswer,
    pinnedTeachers: List<String> = emptyList(),
    onTogglePinnedTeacher: (String) -> Unit = {},
    schedule: ScheduleDto?,
    ownSchedule: ScheduleDto? = null,
    comparisonGroups: List<ru.whensclass.data.ExtraGroup> = emptyList(),
    comparisonGroup: String? = null,
    onComparisonGroup: (String) -> Unit = {},
    extraSchedules: Map<String, ScheduleDto> = emptyMap(),
    fetchedAt: Long,
    hasUpdate: Boolean,
    refreshing: Boolean,
    /** Идёт загрузка, которую ⟳ не показывает (при открытии): без снимка — «загружается», а не «проверьте интернет». */
    loading: Boolean = false,
    teacherMode: Boolean = false,
    reloadKey: Int = 0,
    /** Картинка дня: служба рисует PNG, приложение отдаёт её в «Поделиться». */
    saveDayImage: suspend (groupId: String, date: String) -> java.io.File = { _, _ ->
        throw IllegalStateException("картинка дня не подключена")
    },
    groups: () -> List<GroupDto>? = { null },
    loadGroupSchedule: suspend (String) -> ru.whensclass.data.ScheduleAnswer = { ru.whensclass.data.ScheduleAnswer(null) },
    pinnedGroups: List<String> = emptyList(),
    onTogglePinnedGroup: (String) -> Unit = {},
    selfTeacherId: String? = null,
    onSettings: () -> Unit,
    onUpdateBadge: () -> Unit,
    onRefresh: () -> Unit,
    /** Последнее ручное обновление не удалось — крестик вместо галочки. */
    refreshFailed: Boolean = false,
    refreshError: String? = null,
    onErrorShown: () -> Unit = {},
    loadTally: suspend () -> ScheduleStore.Tally = { ScheduleStore.Tally(0, 0) },
    serverBroken: Boolean = false,
    /** Сервер не отвечает телефону — не то же, что «не прочитал таблицу». */
    unreachable: Boolean = false,
    /** Колледж правит таблицу (сказал автор) — не сбой сервера. */
    editing: Boolean = false,
    /** Сервер больше не обслуживает эту сборку — нужно обновить приложение. */
    unsupported: Boolean = false,
    sourceUrl: String? = null,
    /** С какого момента сервер лежит (ISO, UTC) — для давности на плашке. */
    serverSince: String? = null,
    /** Когда служба читала таблицу (ISO, UTC) — строка под названием группы. */
    serverChecked: String? = null,
    serverNotice: ru.whensclass.data.NoticeDto? = null,
    /** Группы (преподавателя) в таблице больше нет — сервер отвечает 404. */
    gone: Boolean = false,
    onRepick: () -> Unit = {},
    /** Как показывать названия предметов: короткие от службы или свои (настройки). */
    subjects: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
    /** Показать один раз плашку о канале новостей. */
    channelNotice: Boolean = false,
    onChannelSeen: () -> Unit = {},
    /** Лист пересдач; null — грузится или не загрузился ([retakesFailed]). */
    retakes: RetakesDto? = null,
    retakesFailed: Boolean = false,
    retakesAnswered: Boolean = false,
    onRetryRetakes: () -> Unit = {},
    /** Кабинеты дня; null — сервер не ответил или дня в таблице нет. */
    exams: ru.whensclass.data.ExamsDto? = null,
    startExams: Boolean = false,
    examRecipient: String = "",
    loadExams: suspend () -> ru.whensclass.data.ExamsDto? = { null },
    loadRooms: suspend (String?) -> RoomsAnswer = { RoomsAnswer(null) },
    roomsMemory: RoomsMemory = remember { RoomsMemory() },
) {
    // Часы со звонками: «сегодня» и давность сбоя на плашке пересчитываются сами.
    val now = rememberNow(schedule?.bellsOn(collegeToday()).orEmpty())
    // Учитываем высоту сохранённой плашки уже при первом замере расписания.
    val until = remember(serverNotice) { serverNotice?.expiresAt ?: 0L }
    var announcement by remember(serverNotice) {
        mutableStateOf(serverNotice?.takeIf { until > System.currentTimeMillis() })
    }
    LaunchedEffect(serverNotice) {
        if (announcement == null) return@LaunchedEffect
        kotlinx.coroutines.delay(until - System.currentTimeMillis())
        announcement = null
    }
    val today = now.toLocalDate()
    val session = remember(exams, retakes, today) { assessment(exams, retakes, today) }

    // Преподаватель открывает приложение на своём разделе; вкладка переживает поворот. Имя в
    // «Пересдачах» нажали — открыть его во вкладке преподавателей (только на новое нажатие), с
    // ролью: вкладка у каждой роли своя ("teachers:$teacherMode").
    var openTeacher by rememberSaveable(teacherMode) { mutableStateOf<String?>(null) }
    var openTeacherKey by rememberSaveable(teacherMode) { mutableIntStateOf(0) }
    // Нажали на саму вкладку преподавателей — к тому, что было открыто на ней.
    var teachersEnterKey by rememberSaveable { mutableIntStateOf(0) }
    val home = if (teacherMode) Tab.TEACHERS else Tab.STUDENTS
    val initialTab = if (startExams) Tab.EXAMS else home
    var tab by rememberSaveable(teacherMode) { mutableStateOf(initialTab) }
    // Вкладка помнит своё (открытого преподавателя или группу, поиск, прокрутку): иначе при
    // переключении её экран уходит из композиции, и вернувшийся снова ищет в списке (как на сайте:
    // state.opened в today.js).
    val tabStates = rememberSaveableStateHolder()
    // Нажали на день в виджете по живому экрану — к своему расписанию. Только на новое нажатие:
    // экран переживает поворот и поход в настройки.
    var handledStart by rememberSaveable { mutableIntStateOf(startKey) }
    LaunchedEffect(startKey) {
        if (startKey != handledStart) {
            handledStart = startKey
            tab = initialTab
        }
    }
    val snackbar = remember { SnackbarHostState() }
    // Неудачу показываем плашкой, чтобы человек не ушёл уверенным в свежих данных.
    LaunchedEffect(refreshError) {
        refreshError?.let {
            snackbar.showSnackbar(it)
            onErrorShown()
        }
    }

    var showTally by remember { mutableStateOf(false) }
    if (showTally) {
        TallyDialog(loadTally = loadTally, onDismiss = { showTally = false })
    }

    // В альбомной шапка уезжает при прокрутке вместе с вкладками (ScheduleTabs): неподвижная
    // отнимает больше половины высоты.
    val bar = if (shortScreen()) TopAppBarDefaults.exitUntilCollapsedScrollBehavior() else null

    Scaffold(
        modifier = if (bar != null) Modifier.nestedScroll(bar.nestedScrollConnection) else Modifier,
        snackbarHost = {
            SnackbarHost(snackbar) { data ->
                // Своя плашка: у Material она светлая в любой теме, а цвета карточки сливаются с
                // карточкой под ней (Theme.kt, inverseSurface).
                Snackbar(
                    snackbarData = data,
                    containerColor = MaterialTheme.colorScheme.inverseSurface,
                    contentColor = MaterialTheme.colorScheme.inverseOnSurface,
                )
            }
        },
        topBar = {
            TodayTopBar(
                groupName = groupName,
                // О службе, а не о телефоне; телефона время — только когда служба молчит.
                status = serviceLine(
                    status = when {
                        unreachable -> ru.whensclass.data.STATUS_UNREACHABLE
                        editing -> ru.whensclass.data.STATUS_EDITING
                        unsupported -> ru.whensclass.data.STATUS_UNSUPPORTED
                        serverBroken -> "stale"
                        else -> "ok"
                    },
                    checkedIso = serverChecked,
                    sinceIso = serverSince,
                ) ?: formatFetchedAt(fetchedAt),
                refreshing = refreshing,
                // Почему крестик — у каждой причины своё.
                brokenWhy = when {
                    refreshFailed -> "Не удалось обновить расписание"
                    gone -> if (teacherMode) "Вас нет в таблице" else "Группы нет в таблице"
                    unsupported -> "Нужно обновить приложение"
                    unreachable -> "Сервер расписания не отвечает"
                    editing -> "Колледж правит таблицу"
                    serverBroken -> "Сервер не смог обновить расписание"
                    else -> null
                },
                onRefresh = onRefresh,
                hasUpdate = hasUpdate,
                onSettings = if (hasUpdate) onUpdateBadge else onSettings,
                onTally = { showTally = true },
                scrollBehavior = bar,
            )
        },
    ) { padding ->
        BoxWithConstraints(modifier = Modifier.fillMaxSize().padding(padding)) {
        val contentBottomPx = constraints.maxHeight + with(androidx.compose.ui.platform.LocalDensity.current) {
            padding.calculateTopPadding().roundToPx()
        }
        // «Назад» с любой вкладки, кроме своей, — к своему расписанию; открытого преподавателя или
        // группу закрывает раньше их экран (его обработчик зарегистрирован позже).
        BackHandler(enabled = tab != home) { tab = home }
        // В таблицу — к своей колонке и сегодняшнему дню, если сервер сказал, где они; иначе в книгу.
        val plates: @Composable () -> Unit = {
            if (gone) Gone(groupName, teacherMode, onRepick, shown = schedule != null)
            val notice = announcement
            if (notice != null) Announcement(notice)
            else if (channelNotice) ChannelNotice(onChannelSeen)
            if (unsupported) {
                if (schedule == null) Unsupported(onUpdateBadge, "Сервер больше не поддерживает эту версию. Обновите приложение, чтобы загрузить расписание.")
                else Unsupported(onUpdateBadge)
            } else if (serverBroken) {
                ServerBroken(
                    sheetLink(schedule, today, sourceUrl), serverSince, unreachable, editing,
                )
            }
        }
        // Мало высоты (альбомная, половина экрана): плашки едут со списком, иначе неподвижная шапка
        // отнимает всё место. Дней нет — плашки над объяснением, которое тоже листается.
        val listPlates = if (maxHeight < 480.dp && (tab == Tab.STUDENTS || tab == Tab.TEACHERS)) plates else null
        CompositionLocalProvider(LocalShowAnthem provides showAnthem) {
        Column(modifier = Modifier.fillMaxSize()) {
            if (listPlates == null) Column(Modifier.fillMaxWidth().holdTouches()) { plates() }
            ScheduleTabs(
                current = tab,
                // Дадим аудиториям показать первый ответ до подготовки скрытых списков.
                preload = if (schedule == null || unsupported || tab == Tab.ROOMS && roomsMemory.awaitingFirst) emptyList() else buildList {
                    add(Tab.TEACHERS)
                    add(Tab.STUDENTS)
                    add(Tab.ROOMS)
                    add(session.first)
                    if (!exams?.rows.isNullOrEmpty() && !retakes?.rows.isNullOrEmpty()) {
                        add(if (session.first == Tab.EXAMS) Tab.RETAKES else Tab.EXAMS)
                    }
                },
                teacherMode = teacherMode,
                session = session,
                rowStays = rowStays,
                // «Компактный вид»: ряды вкладок уезжают при прокрутке, полоска дней остаётся.
                compact = compact,
                // Под плашками: у «Стекла» список заходит под них и под шапку.
                modifier = Modifier.zIndex(-1f),
                onPick = { picked ->
                    if (picked == Tab.TEACHERS && tab != Tab.TEACHERS && openTeacher != null) teachersEnterKey++
                    tab = picked
                },
            ) { page ->
                if (page == home && schedule == null && (gone || unsupported)) {
                    listPlates?.let { Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) { it() } }
                    return@ScheduleTabs
                }
                if (page == Tab.EXAMS || page == Tab.RETAKES) {
                    if (retakes?.rows?.isEmpty() == true && exams?.rows?.isEmpty() == true) {
                        if (LocalTabActive.current.value) LaunchedEffect(Unit) {
                            if (loadExams()?.rows?.isNotEmpty() == true) tab = Tab.EXAMS
                        }
                        Explanation("Графиков пока нет", "В таблице колледжа пока нет экзаменов и пересдач.")
                        return@ScheduleTabs
                    }
                    val otherEmpty = if (page == Tab.EXAMS) retakes?.rows?.isEmpty() else exams?.rows?.isEmpty()
                    // До первого ответа ещё неизвестно, нужны ли две кнопки. При ошибке оставляем выбор.
                    if (otherEmpty != true && (exams != null || retakes != null || retakesFailed)) {
                        Segmented(
                            listOf(Tab.EXAMS.title to Tab.EXAMS, Tab.RETAKES.title to Tab.RETAKES),
                            selected = page,
                            onPick = { tab = it },
                            modifier = Modifier.padding(horizontal = 12.dp).padding(bottom = 8.dp),
                        )
                    }
                }
                when (page) {
                    Tab.STUDENTS -> if (teacherMode) {
                        // У преподавателя своей группы нет: раздел студентов — список групп, чьё
                        // расписание можно посмотреть.
                        tabStates.SaveableStateProvider("groups") {
                            TeacherScreen(
                                now = now,
                                teachers = groups(),
                                loadSchedule = loadGroupSchedule,
                                pinned = pinnedGroups,
                                onTogglePin = onTogglePinnedGroup,
                                reloadKey = reloadKey,
                                unsupported = unsupported,
                                plates = listPlates,
                                searchLabel = "Поиск по названию группы",
                                listName = "Список групп",
                                othersTitle = "Другие группы",
                                subjects = subjects,
                                endNote = { n ->
                                    "Всё. " +
                                        plural(n, "группа", "группы", "групп") +
                                        "."
                                },
                                compact = compact,
                            )
                        }
                        return@ScheduleTabs
                    }

                    Tab.TEACHERS -> {
                        // Отсутствие своего расписания преподавателя объясняется так же, как у
                        // студента, — до списка чужих фамилий. Пропажа без снимка — объяснение на
                        // плашке: «проверьте интернет» под ней было бы неправдой. Своих дней нет, а
                        // ответ есть — объяснение над списком: без него имя из «Пересдач» вело бы в
                        // тупик.
                        val noOwnDays = teacherMode && schedule != null && schedule.days.isEmpty()
                        if (teacherMode && !noOwnDays &&
                            explainMissing(schedule, today, sourceUrl, loading = refreshing || loading, header = listPlates)
                        ) {
                            return@ScheduleTabs
                        }
                        // С ролью — своя память: у преподавателя это его вкладка.
                        tabStates.SaveableStateProvider("teachers:$teacherMode") {
                          Column {
                            if (noOwnDays) {
                                Text(
                                    "На эти дни ваших пар в таблице нет: колледж их ещё не выложил.",
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                                )
                            }
                            TeacherScreen(
                                now = now,
                                teachers = teachers(),
                                loadSchedule = loadTeacherSchedule,
                                pinned = pinnedTeachers,
                                onTogglePin = onTogglePinnedTeacher,
                                reloadKey = reloadKey,
                                unsupported = unsupported,
                                plates = listPlates,
                                // В роли преподавателя своё расписание уже загружено.
                                ownSchedule = if (teacherMode && !noOwnDays) schedule else null,
                                // День, на который нажали в виджете.
                                startDay = if (teacherMode) startDay else null,
                                startKey = startKey,
                                // Себя отмечаем, только когда человек и правда преподаватель.
                                selfId = if (teacherMode) selfTeacherId else null,
                                openId = openTeacher,
                                openKey = openTeacherKey,
                                enterKey = teachersEnterKey,
                                onLeaveOpened = { tab = Tab.RETAKES },
                                subjects = subjects,
                                compact = compact,
                            )
                          }
                        }
                        return@ScheduleTabs
                    }

                    Tab.ROOMS -> {
                        tabStates.SaveableStateProvider("rooms") {
                            RoomsScreen(loadRooms, today, now.toLocalTime(), roomsMemory, unsupported)
                        }
                        return@ScheduleTabs
                    }

                    Tab.RETAKES -> {
                        tabStates.SaveableStateProvider("retakes") {
                            // Не загрузились — при входе на вкладку пробовать снова, а не ждать возврата в приложение.
                            if (LocalTabActive.current.value) LaunchedEffect(Unit) { if (retakesFailed) onRetryRetakes() }
                            RetakesScreen(retakes, retakesFailed, today, onRetryRetakes, answered = retakesAnswered, unsupported = unsupported, teachers = teachers(), onOpenTeacher = { id ->
                                openTeacher = id
                                openTeacherKey++
                                tab = Tab.TEACHERS
                            })
                        }
                        return@ScheduleTabs
                    }

                    Tab.EXAMS -> {
                        tabStates.SaveableStateProvider("exams") {
                            ExamsScreen(groupName, examRecipient, exams, loadExams)
                        }
                        return@ScheduleTabs
                    }
                }

                val available = remember(comparisonGroups, ownSchedule?.groupId) {
                    comparisonGroups.filter { it.id != ownSchedule?.groupId }
                }
                val selected = comparisonGroup?.takeIf { id -> id == ALL_GROUPS || available.any { it.id == id } }
                    ?: (available.firstOrNull { !it.gone } ?: available.firstOrNull())?.id ?: ALL_GROUPS
                val otherGroup = available.firstOrNull { it.id == selected }
                val other = otherGroup?.takeUnless { it.gone }?.let { extraSchedules[it.id] }
                val comparison = remember(ownSchedule, otherGroup, other, today) {
                    if (ownSchedule != null && otherGroup != null) ScheduleComparison(ownSchedule, otherGroup, other, today)
                    else null
                }
                if (comparison?.days.isNullOrEmpty() &&
                    explainMissing(schedule, today, sourceUrl, loading = refreshing || loading, header = listPlates)
                ) return@ScheduleTabs
                schedule ?: return@ScheduleTabs

                // Сравнение рисуется из текущего снимка, обычный кадр приходит со службы.
                val imageScope = rememberCoroutineScope()
                val imageContext = androidx.compose.ui.platform.LocalContext.current
                val imageColors = MaterialTheme.colorScheme
                val onImage = if (schedule.isTeacher) null else { day: ru.whensclass.data.DayDto, slot: Int ->
                    val id = schedule.groupIds.getOrNull(slot) ?: schedule.groupId
                    imageScope.launch {
                        try {
                            val (file, caption) = if (comparison == null) {
                                saveDayImage(id, day.date) to dayShareText(day, schedule.bellsOf(day), slot)
                            } else {
                                val text = listOf(0 to comparison.own.groupName, 1 to comparison.group.name)
                                    .map { (side, name) ->
                                        val details = comparison.day(day.date, side)?.let {
                                            dayShareText(it.copy(lessons = comparison.lessons(day.date, side)), comparison.bells(day.date, side))
                                        } ?: comparison.status(day.date, side, now)
                                        listOfNotNull(name, details).joinToString("\n")
                                    }.joinToString("\n\n")
                                saveComparisonImage(imageContext, comparison, day, now, subjects, imageColors) to text
                            }
                            shareDayImage(imageContext, file, caption)
                        } catch (cancelled: kotlinx.coroutines.CancellationException) {
                            throw cancelled
                        } catch (error: Exception) {
                            snackbar.showSnackbar(dayImageError(error))
                        }
                    }
                    Unit
                }
                tabStates.SaveableStateProvider("own-schedule") {
                    ScheduleDays(
                        schedule = schedule,
                        today = today,
                        startDay = startDay,
                        startKey = startKey,
                        header = listPlates,
                        comparison = comparison,
                        groupPicker = if (available.isEmpty()) null else {
                            { ComparisonPicker(ownSchedule?.groupName ?: groupName, available, selected, onComparisonGroup) }
                        },
                        subjects = subjects,
                        weekStrip = true,
                        underHead = true,
                        contentBottomPx = contentBottomPx,
                        clock = now,
                        onImage = onImage,
                        compact = compact,
                    )
                }
            }
        }
        }
        }
    }
}
