package ru.whensclass.ui

import android.view.ViewTreeObserver
import androidx.compose.runtime.rememberUpdatedState
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import ru.whensclass.AppContainer
import ru.whensclass.data.sheetLink
import ru.whensclass.data.addExtraGroups
import ru.whensclass.data.rooms
import ru.whensclass.data.exams
import ru.whensclass.data.retakes
import ru.whensclass.data.teacherSchedule
import ru.whensclass.data.groupSchedule
import ru.whensclass.data.select
import ru.whensclass.data.removeExtraGroup
import ru.whensclass.data.GroupDto
import ru.whensclass.data.subgroupsOf
import ru.whensclass.data.RefreshResult
import ru.whensclass.data.ScreenState
import ru.whensclass.data.setNotifyChanges
import ru.whensclass.data.setNotifyGroupsGone
import ru.whensclass.data.setNotifyServer
import ru.whensclass.data.setNotifyUpdates
import ru.whensclass.data.setNotifyNotices
import ru.whensclass.data.togglePinnedGroup
import ru.whensclass.data.togglePinnedTeacher
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.widget.ThemeChoice
import ru.whensclass.widget.collegeNow
import ru.whensclass.widget.refreshDue
import ru.whensclass.widget.refreshOffset

/** Порядок экранов задаёт направление сдвига при переходе. */
internal enum class Screen { WELCOME, GROUPS, TODAY, SETTINGS, SUBJECTS }

@Composable
internal fun App(
    snapshot: ScreenState?,
    startDay: String? = null,
    openUpdate: Boolean = false,
    openExams: Boolean = false,
    openSeq: Int = 0,
    exactAlarms: Boolean = false,
    notifications: Boolean = true,
) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val container = remember { AppContainer.get(context) }
    val scope = rememberCoroutineScope()

    val roomsMemory = androidx.compose.runtime.retain.retain { RoomsMemory() }
    AskNotificationPermission(notifications)

    // До чтения хранилища неизвестны и выбранная роль, и тема.
    if (snapshot == null) {
        // Если чтение ещё идёт, оставляем стартовое окно на один кадр вместо отрисовки пустого экрана.
        val view = LocalView.current
        DisposableEffect(view) {
            val observer = view.viewTreeObserver
            val skipEmpty = object : ViewTreeObserver.OnPreDrawListener {
                override fun onPreDraw(): Boolean {
                    observer.removeOnPreDrawListener(this)
                    return false
                }
            }
            observer.addOnPreDrawListener(skipEmpty)
            onDispose { if (observer.isAlive) observer.removeOnPreDrawListener(skipEmpty) }
        }
        return
    }
    val state = snapshot
    val main = state.main
    val teacherMode = state.teacherMode
    val groupId = state.groupId
    val teacherId = state.teacherId
    val extraGroups = state.extraGroups
    // При новой отметке времени хранилище заново создаёт словарь. Сохраняем прежний, пока сокращения те же.
    val subjects = remember(main.subjects) { main.subjects }
    val schedule = main.schedule
    val latestSchedule by rememberUpdatedState(schedule)
    val serverStatus = state.serverStatus
    val glass = state.glass

    // Тема применяется сразу, не ожидая круга через хранилище: его задерживает перерисовка виджетов.
    var chosenTheme by remember { mutableStateOf<ThemeChoice?>(null) }
    val theme = chosenTheme ?: ThemeChoice.from(main.theme)

    // Экран, выбор и загрузка — через rememberSaveable: поворот, разделение
    // экрана и смена темы пересоздают Activity.
    var screen by rememberSaveable { mutableStateOf(if (openUpdate) Screen.SETTINGS else Screen.TODAY) }
    // Откуда пришли к выбору группы: туда и «назад» — и стрелкой, и жестом.
    var groupsFrom by rememberSaveable { mutableStateOf(Screen.SETTINGS) }
    val upd = rememberUpdateUi(container, scope, context, lifecycle, openUpdate, openSeq)
    var refreshing by remember { mutableStateOf(false) }
    // Почему ручное обновление не вышло — текстом для плашки.
    var refreshError by remember { mutableStateOf<String?>(null) }
    // Последнее ручное обновление не удалось: кнопка покажет крестик, а не галочку.
    var refreshFailed by remember { mutableStateOf(false) }
    // Добавить другие группы — и сказать, если их пары не пришли: значок без пар читается как «пар нет».
    suspend fun addGroups(groups: List<GroupDto>) {
        val result = container.repository.addExtraGroups(groups)
        if (result is RefreshResult.Partial) refreshError = partialText(result.missed, result.fresh)
    }
    // Списки и пересдачи держим здесь, чтобы не перезагружать на каждое переключение вкладки.
    val lists = rememberListsUi(container, screen)
    val exams by container.repository.examSchedule.collectAsState()
    LaunchedEffect(screen, ScreenClock.resumes) {
        if (screen == Screen.TODAY) container.repository.exams()
    }
    val rt = rememberRetakesUi(container, screen)
    // Какой список показывать на экране выбора: null — по текущей роли.
    var pickTeacher by rememberSaveable { mutableStateOf<Boolean?>(null) }
    // Тот же экран, но выбирают не свою группу, а ещё одну к ней.
    var pickExtra by rememberSaveable { mutableStateOf(false) }

    // Новое нажатие по живому экрану: к дню из виджета или к обновлению; уведомление без дня — к расписанию.
    LaunchedEffect(openSeq) {
        if (openSeq == 0) return@LaunchedEffect
        if (openUpdate) {
            upd.focus = true
            screen = Screen.SETTINGS
        } else {
            pickExtra = false
            pickTeacher = null
            screen = Screen.TODAY
        }
    }

    // Кого показываем — зависит от роли: группу или самого преподавателя.
    val chosenName = main.groupName
    val current = when {
        !state.welcomeSeen -> Screen.WELCOME
        // К обновлению и без выбора: сборка, которую сервер не обслуживает, списка групп не получит.
        chosenName == null && screen != Screen.SETTINGS -> Screen.GROUPS
        else -> screen
    }

    // При первом выборе на экране уже список, хотя в screen ещё TODAY.
    val switchingRole = current == Screen.GROUPS && !pickExtra && pickTeacher != null && pickTeacher != teacherMode
    BackHandler(enabled = screen != Screen.TODAY || switchingRole) {
        // Сменили роль кнопкой на экране выбора — назад к прежнему выбору, как стрелка.
        if (switchingRole) {
            pickTeacher = null
            return@BackHandler
        }
        val back = when (screen) {
            Screen.GROUPS -> groupsFrom
            // Из таблицы сокращений — назад в настройки, откуда пришли.
            Screen.SUBJECTS -> Screen.SETTINGS
            else -> Screen.TODAY
        }
        pickExtra = false
        pickTeacher = null
        screen = back
    }

    // «Повторить» у списков — заново и сеть, даже если свежие уже приходили.
    val retryLists: () -> Unit = lists::retryNow

    // Сервер эту сборку не обслуживает (426): списки не придут — к обновлению, а не «проверьте интернет».
    val toUpdate: (() -> Unit)? = if (serverStatus == ru.whensclass.data.STATUS_UNSUPPORTED) {
        {
            upd.focus = true
            screen = Screen.SETTINGS
        }
    } else {
        null
    }

    // Выбрали группу или себя: сразу на экран расписания, ⟳ крутится, пока идёт сеть.
    val afterPick: (suspend () -> RefreshResult) -> Unit = { select ->
        scope.launch {
            refreshing = true
            screen = Screen.TODAY
            // Значок ⟳ — по этой загрузке: без сети не «обновлено», а после прежней неудачи удачный выбор — не крестик.
            val result = select()
            refreshFailed = result is RefreshResult.Failed || result is RefreshResult.Partial
            // После записи выбора: на первом запуске до неё сброс роли мелькнул бы списком групп.
            pickTeacher = null
            refreshing = false
        }
    }

    val refreshNow: () -> Unit = {
        scope.launch {
            refreshing = true
            // Списки на ⟳ не перезапрашиваются: они — раз в 12 часов.
            lists.reload()
            // Пересдачи и кабинеты, что не загрузились, — заново вместе с расписанием.
            if (rt.body == null) rt.retry()
            roomsMemory.nudge++
            // Напрямую, без WorkManager: он может отложить задачу на минуты, а человек ждёт ответа.
            val result = container.repository.refresh(force = true)
            refreshFailed = result is RefreshResult.Failed || result is RefreshResult.Partial
            when (result) {
                is RefreshResult.Failed -> refreshError = refreshFailure(result.error, teacherMode)
                // Своё обновилось, другие группы не все: без галочки, с именами тех, чьи прежние пары на экране.
                is RefreshResult.Partial -> refreshError = partialText(result.missed, result.fresh)
                // Сервер здоров, группы нет: сказать об этом, а не гасить ⟳ крестиком.
                RefreshResult.Gone -> refreshError =
                    if (teacherMode) "Вас больше нет в таблице — выберите себя заново"
                    else "Группы больше нет в таблице — выберите заново"
                else -> Unit
            }
            refreshing = false
        }
    }

    // И сразу забираем свежее расписание: после установки старые данные выглядят как поломка.
    var opening by remember { mutableStateOf(true) }
    LaunchedEffect(Unit) {
        try { container.repository.refresh() } finally { opening = false }
    }
    LaunchedEffect(lifecycle, current) {
        if (current != Screen.TODAY) return@LaunchedEffect
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                delay(10_000L)
                val now = collegeNow()
                val repo = container.repository
                repo.api.retryAttestationIfDue()
                val last = repo.lastRefresh
                val bells = latestSchedule?.bellsOn(now.toLocalDate()).orEmpty()
                if (!repo.refreshing && refreshDue(bells, now, last, refreshOffset)) {
                    repo.refresh(ifOlderThan = last + 1)
                }
            }
        }
    }

    AppTheme(theme, glass) {
        ScreenTransition(current) { target ->
            when (target) {
                Screen.WELCOME -> WelcomeScreen(
                    onContinue = {
                        scope.launch { container.store.markWelcomeSeen() }
                    },
                )

                Screen.GROUPS -> if (pickExtra) {
                    PickerScreen(
                        // Своя и уже выбранные — не в списке: дважды одну не показываем.
                        items = lists.groups?.filter { group ->
                            group.id != groupId && extraGroups.none { it.id == group.id }
                        },
                        onRetry = retryLists,
                        // «Вторая группа», «Третья группа» — какой по счёту встанет в значках у пар.
                        title = ordinalGroup(extraGroups.size + 2),
                        canGoBack = true,
                        onBack = {
                            pickExtra = false
                            screen = groupsFrom
                        },
                        onPick = { group: GroupDto ->
                            pickExtra = false
                            screen = Screen.SETTINGS
                            scope.launch { addGroups(listOf(group)) }
                        },
                    )
                } else {
                    val teacher = pickTeacher ?: teacherMode
                    val switched = teacher != teacherMode
                    PickerScreen(
                        items = if (teacher) lists.teachers else lists.groups,
                        teachers = teacher,
                        onRetry = retryLists,
                        loadDiagnostics = { container.repository.diagnostics() },
                        onUpdate = toUpdate,
                        canGoBack = chosenName != null || switched,
                        onBack = {
                            pickTeacher = null
                            if (!switched) screen = groupsFrom
                        },
                        onSwitchRole = { pickTeacher = !teacher },
                        onPick = { row -> afterPick { container.repository.select(row, teacher) } },
                    )
                }

                Screen.SETTINGS -> SettingsScreen(
                    groupName = chosenName,
                    teacherMode = teacherMode,
                    theme = theme,
                    glow = glass,
                    onGlow = { on -> scope.launch { container.store.setGlow(on) } },
                    rowStays = state.rowStays,
                    onRowStays = { on -> scope.launch { container.store.setRowStays(on) } },
                    compact = state.compact,
                    onCompact = { on -> scope.launch { container.store.setCompact(on) } },
                    showAnthem = state.showAnthem,
                    onShowAnthem = { on -> scope.launch { container.store.setShowAnthem(on) } },
                    update = upd.update,
                    installing = upd.installing,
                    notifyBefore = state.notifyBefore,
                    notifyEnabled = state.notifyEnabled,
                    notifyChanges = state.notifyChanges,
                    notifyUpdates = state.notifyUpdates,
                    notifyNotices = state.notifyNotices,
                    notifyServer = state.notifyServer,
                    notifyGroupsGone = state.notifyGroupsGone,
                    digestMinutes = state.digestMinutes,
                    onDigest = { on ->
                        scope.launch {
                            container.store.setDigestMinutes(
                                if (on) container.store.digestLast() else 0,
                            )
                            ru.whensclass.notify.Digest.reschedule(context)
                        }
                    },
                    onDigestTime = { minutes ->
                        scope.launch {
                            container.store.setDigestMinutes(minutes)
                            ru.whensclass.notify.Digest.reschedule(context)
                        }
                    },
                    exactAlarms = exactAlarms,
                    notifications = notifications,
                    phone = rememberPhoneState(),
                    onNotifyBefore = { minutes ->
                        scope.launch {
                            container.store.setNotifyBefore(minutes)
                            LessonAlarms.reschedule(context)
                        }
                    },
                    onNotifyEnabled = { on ->
                        scope.launch {
                            container.store.setNotifyEnabled(on)
                            LessonAlarms.reschedule(context)
                        }
                    },
                    onNotifyChanges = { on ->
                        scope.launch { container.store.setNotifyChanges(on) }
                    },
                    onNotifyUpdates = { on ->
                        scope.launch { container.store.setNotifyUpdates(on) }
                    },
                    onNotifyNotices = { on ->
                        scope.launch { container.store.setNotifyNotices(on) }
                    },
                    onNotifyServer = { on ->
                        scope.launch { container.store.setNotifyServer(on) }
                    },
                    onNotifyGroupsGone = { on ->
                        scope.launch { container.store.setNotifyGroupsGone(on) }
                    },
                    focusUpdate = upd.focus,
                    onUpdateFocused = { upd.focus = false },
                    checkingUpdate = upd.checking,
                    updateChecked = upd.checked,
                    updateFailed = upd.failed,
                    updateError = upd.error,
                    loadDiagnostics = { container.repository.diagnostics() },
                    sheetUrl = { sheetLink(schedule, ru.whensclass.widget.collegeToday(), main.sourceUrl) },
                    onCheckUpdate = upd::check,
                    onUpdate = upd::start,
                    onTheme = { choice ->
                        chosenTheme = choice
                        scope.launch {
                            container.store.setTheme(ThemeChoice.toStored(choice))
                            // Виджет перекрашивается сразу.
                            container.repository.redrawWidgets()
                        }
                    },
                    onChangeGroup = {
                        pickExtra = false
                        groupsFrom = Screen.SETTINGS
                        screen = Screen.GROUPS
                    },
                    extraGroups = extraGroups,
                    shortSubjects = subjects.short,
                    onShortSubjects = { on ->
                        scope.launch {
                            container.store.setShortSubjects(on)
                            // Виджеты и висящее напоминание берут имена из хранилища — сразу и перерисовываем.
                            container.repository.redrawWidgets()
                            LessonAlarms.reschedule(context)
                        }
                    },
                    onSubjects = { screen = Screen.SUBJECTS },
                    subgroups = remember(chosenName, lists.groups, teacherMode) {
                        if (teacherMode || chosenName == null) emptyList() else subgroupsOf(chosenName, lists.groups.orEmpty())
                    },
                    onAddGroup = {
                        pickExtra = true
                        groupsFrom = Screen.SETTINGS
                        screen = Screen.GROUPS
                    },
                    onAddSubgroup = { group ->
                        scope.launch { addGroups(listOf(group)) }
                    },
                    onRemoveGroup = { id ->
                        scope.launch { container.repository.removeExtraGroup(id) }
                    },
                    onBack = { screen = Screen.TODAY },
                )

                Screen.SUBJECTS -> {
                    val catalog by container.store.subjectCatalog.collectAsState(
                        initial = ru.whensclass.data.SubjectCatalog(),
                    )
                    SubjectsScreen(
                        catalog = catalog,
                        names = subjects,
                        onSave = { changes ->
                            withContext(NonCancellable) {
                                container.store.setSubjectShorts(changes)
                                container.repository.redrawWidgets()
                                LessonAlarms.reschedule(context)
                            }
                        },
                        onBack = { screen = Screen.SETTINGS },
                    )
                }

                Screen.TODAY -> TodayScreen(
                    showAnthem = state.showAnthem,
                    rowStays = state.rowStays,
                    compact = state.compact,
                    retakes = rt.body,
                    retakesFailed = rt.failed,
                    retakesAnswered = rt.answered,
                    onRetryRetakes = rt::retry,
                    exams = exams,
                    startExams = openExams,
                    examRecipient = if (teacherMode) "teacher:$teacherId" else "group:$groupId",
                    loadExams = { container.repository.exams() },
                    loadRooms = { container.repository.rooms(it) },
                    roomsMemory = roomsMemory,
                    startDay = startDay,
                    startKey = openSeq,
                    groupName = chosenName.orEmpty(),
                    teacherMode = teacherMode,
                    teachers = { lists.teachers },
                    loadTeacherSchedule = { container.repository.teacherSchedule(it) },
                    loadGroupSchedule = { container.repository.groupSchedule(it) },
                    groups = { lists.groups },
                    pinnedGroups = state.pinnedGroups,
                    onTogglePinnedGroup = { id ->
                        scope.launch { container.store.togglePinnedGroup(id) }
                    },
                    selfTeacherId = teacherId,
                    pinnedTeachers = state.pinnedTeachers,
                    onTogglePinnedTeacher = { id ->
                        scope.launch { container.store.togglePinnedTeacher(id) }
                    },
                    schedule = state.shownSchedule,
                    ownSchedule = schedule,
                    comparisonGroups = extraGroups,
                    comparisonGroup = state.comparisonGroup,
                    onComparisonGroup = { id -> scope.launch { container.store.setComparisonGroup(id) } },
                    extraSchedules = state.extraSchedules,
                    subjects = subjects,
                    channelNotice = !state.channelSeen,
                    onChannelSeen = { scope.launch { container.store.setChannelSeen() } },
                    fetchedAt = main.fetchedAt,
                    hasUpdate = upd.update != null,
                    refreshing = refreshing,
                    loading = state.shownSchedule == null && opening,
                    refreshFailed = refreshFailed,
                    refreshError = refreshError,
                    onErrorShown = { refreshError = null },
                    loadTally = { container.store.tally() },
                    saveDayImage = { groupId, date -> container.repository.dayImage(groupId, date) },
                    serverBroken = serverStatus != "ok",
                    unreachable = serverStatus == ru.whensclass.data.STATUS_UNREACHABLE,
                    editing = serverStatus == ru.whensclass.data.STATUS_EDITING,
                    unsupported = serverStatus == ru.whensclass.data.STATUS_UNSUPPORTED,
                    sourceUrl = main.sourceUrl,
                    serverSince = state.serverSince,
                    serverChecked = state.serverChecked,
                    serverNotice = state.serverNotice,
                    // Показать нечего, сервер говорит «нет такой группы» — сразу «выбрать заново», как на сайте.
                    gone = main.gone || (state.notFoundPending && schedule == null),
                    onRepick = {
                        pickTeacher = teacherMode
                        pickExtra = false
                        groupsFrom = Screen.TODAY
                        screen = Screen.GROUPS
                    },
                    reloadKey = lists.reloadKey,
                    onSettings = {
                        upd.focus = false
                        screen = Screen.SETTINGS
                    },
                    onUpdateBadge = {
                        upd.focus = true
                        screen = Screen.SETTINGS
                        upd.refreshIfMissing()
                    },
                    onRefresh = refreshNow,
                )
            }
        }
    }
}
