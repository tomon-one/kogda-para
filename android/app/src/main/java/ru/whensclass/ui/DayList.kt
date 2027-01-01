package ru.whensclass.ui

import kotlinx.coroutines.flow.collectLatest
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.runtime.derivedStateOf
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.layout.layout
import kotlin.math.roundToInt
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import kotlinx.coroutines.launch
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import java.time.LocalDate
import java.time.LocalDateTime
import kotlinx.coroutines.delay
import ru.whensclass.data.DayDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.widget.collegeToday

/** Дни расписания списком. Общий для «Студентам» и «Преподавателям»: у преподавателя вместо его имени стоит группа. */
@Composable
internal fun ScheduleDays(
    schedule: ScheduleDto,
    today: LocalDate,
    modifier: Modifier = Modifier,
    startDay: String? = null,
    startKey: Int = 0,
    /** Строкой перед днём, на котором список открылся, — например, плашки, когда шапке тесно. */
    header: (@Composable () -> Unit)? = null,
    comparison: ScheduleComparison? = null,
    groupPicker: (@Composable () -> Unit)? = null,
    /** Как показывать названия предметов: короткие от службы или свои. */
    subjects: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
    /** Полоска дней недели над списком ([WeekStrip]) — у своего расписания. */
    weekStrip: Boolean = false,
    /** «Стекло»: список заходит под шапку и вкладки, они его размывают. Над списком ничего своего. */
    underHead: Boolean = false,
    /** Нижняя граница списка в окне, если он занимает всё место до края содержимого. */
    contentBottomPx: Int = 0,
    /** Для основного расписания используем часы экрана, чтобы не вызывать повторную рекомпозицию при каждом звонке. */
    clock: LocalDateTime? = null,
    /** Родитель прокручивает список жестом по строке с именем преподавателя. */
    dragSink: androidx.compose.runtime.MutableState<((Float) -> Unit)?>? = null,
    /** Картинка дня в чат: null — кнопки нет (расписание преподавателя, чужой день). */
    onImage: ((DayDto, Int) -> Unit)? = null,
    /** Компактный вид: карточки теснее ([compactView]). */
    compact: Boolean? = null,
) {
    val now = clock ?: rememberNow(schedule.bellsOn(collegeToday()))
    val days = remember(schedule, comparison) { comparison?.days?.takeIf { it.isNotEmpty() } ?: daysWithGaps(schedule) }
    val tight = compactView(compact)

    // Задаём позицию при создании списка, чтобы сначала не мелькнул понедельник.
    // Для прошедшей даты из виджета выбираем день по [openingDay]. Ближайшую доступную дату ищет [dayIndex].
    val target = startDay?.takeIf { it >= today.toString() } ?: openingDay(schedule.bellsOn(today), now).toString()
    val initialDay = remember(days, target) { dayIndex(days, target) }
    val rows = remember(initialDay, header != null, days.isEmpty()) {
        DayRows(if (header != null && days.isNotEmpty()) initialDay else -1)
    }
    val listState = rememberLazyListState(initialFirstVisibleItemIndex = rows.toward(initialDay))

    // Запоминаем дату, поскольку после поворота [header] может стать строкой списка и сдвинуть индексы.
    var topDay by rememberSaveable { mutableStateOf<String?>(null) }
    var topOffset by rememberSaveable { mutableIntStateOf(0) }
    val daysNow by rememberUpdatedState(days)
    val rowsNow by rememberUpdatedState(rows)
    LaunchedEffect(listState) {
        val day = topDay
        val offset = topOffset
        if (day != null && daysNow.isNotEmpty()) {
            val index = dayIndex(daysNow, day)
            // День стоял вровень с верхом — с плашками над ним, если они там.
            if (offset == 0) listState.scrollToItem(rowsNow.toward(index))
            else listState.scrollToItem(rowsNow.of(index), offset)
        }
        snapshotFlow { listState.firstVisibleItemIndex to listState.firstVisibleItemScrollOffset }
            .collect { (row, offset) ->
                // Наверху плашки — помним день под ними, вровень с верхом.
                val index = rowsNow.day(row)
                if (index == null) daysNow.getOrNull(row)?.let { topDay = it.date; topOffset = 0 }
                else daysNow.getOrNull(index)?.let { topDay = it.date; topOffset = offset }
            }
    }

    // Если нужного дня ещё нет в снимке, ждём обновления. Сохраняем дату при повороте экрана.
    var wanted by rememberSaveable {
        mutableStateOf(target.takeUnless { day -> days.any { it.date >= day } })
    }
    // После полуночи прокручиваем к новому дню только один раз, даже при повороте.
    var seenToday by rememberSaveable { mutableStateOf(today.toString()) }
    LaunchedEffect(today) {
        if (today.toString() != seenToday) {
            seenToday = today.toString()
            wanted = today.toString()
        }
    }
    // Повторное открытие из виджета может изменить дату без пересоздания экрана.
    var handledStart by rememberSaveable { mutableIntStateOf(startKey) }
    LaunchedEffect(startKey) {
        if (startKey != handledStart) {
            handledStart = startKey
            wanted = startDay ?: openingDay(schedule.bellsOn(today), now).toString()
        }
    }
    LaunchedEffect(wanted, days) {
        val want = wanted ?: return@LaunchedEffect
        if (days.isEmpty()) return@LaunchedEffect
        val index = rows.toward(dayIndex(days, want))
        if (listState.firstVisibleItemIndex != index || listState.firstVisibleItemScrollOffset != 0) {
            listState.scrollToItem(index)
        }
        if (days.any { it.date >= want }) wanted = null
    }

    // Таймер для [freeDay] работает только на видимом экране. Касание или прокрутка запускают его заново.
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    val tabActive = LocalTabActive.current
    val visible = lifecycle.currentStateFlow.collectAsState().value
        .isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)
    var pressed by remember { mutableStateOf(false) }
    var idle by remember { mutableStateOf(false) }
    LaunchedEffect(visible) {
        idle = false
        if (visible) snapshotFlow { pressed || !tabActive.value }.collectLatest { down ->
            idle = false
            if (!down) {
                kotlinx.coroutines.delay(IDLE_MILLIS)
                idle = true
            }
        }
    }

    val shownDay by remember(days, rows, initialDay) {
        derivedStateOf {
            val info = listState.layoutInfo
            if (info.visibleItemsInfo.isEmpty()) return@derivedStateOf days.getOrNull(initialDay)?.date
            val item = info.visibleItemsInfo.firstOrNull {
                rows.day(it.index) != null && it.offset + it.size - maxOf(it.offset, 0) >= it.size / 2
            } ?: info.visibleItemsInfo.lastOrNull { rows.day(it.index) != null }
            // Видны одни плашки (альбомная, окно низкое) — выделен день под ними, а не сегодня.
            val index = item?.let { rows.day(it.index) }
                ?: rows.headerAt.takeIf { at -> at >= 0 && info.visibleItemsInfo.any { it.index == at } }
            index?.let(days::getOrNull)?.date
        }
    }

    // Сохраняем выделение до ручной прокрутки. Последние дни невозможно выровнять по верху,
    // поэтому для них ждём прокрутки от нижнего края.
    var picked by remember { mutableStateOf<String?>(null) }
    var touched by remember { mutableStateOf(false) }
    // Ручная прокрутка отменяет отложенный переход к дате, чтобы обновление не сдвинуло список обратно.
    LaunchedEffect(listState) {
        listState.interactionSource.interactions.collect {
            if (it is androidx.compose.foundation.interaction.DragInteraction.Start) {
                wanted = null
                touched = true
                if (listState.canScrollForward) picked = null
            }
        }
    }
    // При переходе после полуночи или из виджета выделяем день по позиции списка.
    LaunchedEffect(wanted) {
        if (wanted != null) picked = null
    }
    LaunchedEffect(listState) {
        // Снимаем выделение при прокрутке от нижнего края.
        androidx.compose.runtime.snapshotFlow { listState.canScrollForward }.collect { away ->
            if (away && touched) picked = null
        }
    }
    val scope = rememberCoroutineScope()
    // «Стекло»: список уходит под полоску дней, и она размывает то, что под ней.
    val defaultAmount = rememberUpdatedState(if (MaterialTheme.colorScheme.background.alpha < 1f) 1f else 0f)
    val glassAmount = LocalGlassAmount.current ?: defaultAmount
    val source = if (weekStrip && !rememberPowerSave() && glassAmount.value > 0f) {
        val blurLayer = androidx.compose.ui.graphics.rememberGraphicsLayer()
        val darkGlass = MaterialTheme.colorScheme.isDark
        val screen = androidx.compose.ui.platform.LocalWindowInfo.current.containerSize
        val tabsBottom = if (underHead) LocalTabsBottom.current else null
        remember(blurLayer, listState, darkGlass, screen, tabsBottom, glassAmount) {
            GlassSource(blurLayer, darkGlass, androidx.compose.ui.geometry.Size(screen.width.toFloat(), screen.height.toFloat()), tabsBottom, glassAmount) {
                listState.layoutInfo
            }
        }
    } else null
    // Жест на полоске дней должен прокручивать и шапку с вкладками в альбомной ориентации.
    val stripScroll = remember { androidx.compose.ui.input.nestedscroll.NestedScrollDispatcher() }
    val stripConnection = remember { object : androidx.compose.ui.input.nestedscroll.NestedScrollConnection {} }
    val drag: (Float) -> Unit = { delta ->
        touched = true
        if (listState.canScrollForward) picked = null
        val source = androidx.compose.ui.input.nestedscroll.NestedScrollSource.UserInput
        val left = delta - stripScroll.dispatchPreScroll(Offset(0f, delta), source).y
        val used = -listState.dispatchRawDelta(-left)
        stripScroll.dispatchPostScroll(Offset(0f, used), Offset(0f, left - used), source)
    }
    if (dragSink != null) androidx.compose.runtime.SideEffect { dragSink.value = drag }
    val controls: @Composable () -> Unit = {
        if (weekStrip) WeekStrip(
            modifier = Modifier.nestedScroll(stripConnection, stripScroll),
            glass = source,
            // Читаем дату внутри полоски, чтобы при прокрутке обновлялась только она.
            shownDay = { (picked ?: shownDay)?.let { runCatching { LocalDate.parse(it) }.getOrNull() } ?: today },
            today = today,
            onPick = { date ->
                wanted = null
                val index = dayIndex(days, date.toString())
                picked = days.getOrNull(index)?.date
                touched = false
                scope.launch {
                    // Для видимых дней задаём плавное замедление, для остальных используем стандартную прокрутку списка.
                    val seen = listState.layoutInfo.visibleItemsInfo.firstOrNull { it.index == rows.toward(index) }
                    if (seen != null) {
                        listState.animateScrollBy(
                            seen.offset.toFloat(),
                            androidx.compose.animation.core.tween(450, easing = androidx.compose.animation.core.FastOutSlowInEasing),
                        )
                    } else {
                        listState.animateScrollToItem(rows.toward(index))
                    }
                }
            },
            onDrag = drag,
            hasPicker = groupPicker != null,
        )
        if (groupPicker != null) {
            Column(Modifier.background(MaterialTheme.colorScheme.background)) { groupPicker() }
        }
    }
    val daySpacing = if (tight) 8.dp else 12.dp
    val padding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp)
    val list: @Composable (Modifier, PaddingValues) -> Unit = { listModifier, insets ->
    LazyColumn(
        state = listState,
        modifier = listModifier.fillMaxWidth().pointerInput(Unit) {
            awaitPointerEventScope {
                while (true) {
                    val event = awaitPointerEvent(androidx.compose.ui.input.pointer.PointerEventPass.Initial)
                    pressed = event.changes.any { it.pressed }
                }
            }
        },
        contentPadding = insets,
        verticalArrangement = Arrangement.spacedBy(daySpacing),
    ) {
        days.forEachIndexed { index, day ->
            if (header != null && index == rows.headerAt) item(key = "header") { header() }
            item(key = day.date) {
                val weekBreak = startsNextWeek(days.getOrNull(index - 1)?.date, day.date)
                Column {
                    if (weekBreak) NextWeekMark(daySpacing)
                    if (comparison != null) {
                        ComparisonDay(day, comparison, now, subjects, onImage, compact = tight)
                    } else {
                        val shareSlot = if (onImage != null) dayShareSlot(schedule, day) else null
                        DayCard(
                            day, schedule.bellsOf(day), now, teacher = schedule.isTeacher,
                            groups = schedule.groupNames, subjects = subjects,
                            freePairStart = startsFreePair(day.date, days, schedule.groupNames),
                            idle = idle,
                            onImage = if (onImage != null && shareSlot != null) ({ onImage(day, shareSlot) }) else null,
                            imageGroup = shareSlot?.takeIf { it > 0 }?.let { schedule.groupNames.getOrNull(it) },
                            compact = tight,
                        )
                    }
                }
            }
        }
    }
    }
    if (source != null) {
        Box(modifier = modifier.fillMaxSize()) {
            var stripHeight by remember { mutableIntStateOf(0) }
            // Сохраняем максимальный отступ до верха экрана, чтобы при сдвиге вкладок список
            // под размытой шапкой не отставал от неё на один кадр.
            var reach by remember { mutableIntStateOf(0) }
            val density = androidx.compose.ui.platform.LocalDensity.current
            val under = if (source.head == null) Modifier else {
                // Компенсируем расширение списка вверх отступом перед первой строкой.
                Modifier.layout { measurable, constraints ->
                    // При известной нижней границе не ждём координат вкладок и повторного замера.
                    val top = if (contentBottomPx > 0) contentBottomPx - constraints.maxHeight
                        else source.head.value.roundToInt()
                    reach = maxOf(reach, top)
                    val height = constraints.maxHeight + reach
                    val placeable = measurable.measure(constraints.copy(minHeight = height, maxHeight = height))
                    layout(placeable.width, constraints.maxHeight) { placeable.place(0, -reach) }
                }
            }
            val cover = Modifier.glassSource(source) { (stripHeight + reach).toFloat() }
            // Измеряем полоску до списка, чтобы уже в первом кадре учесть её высоту.
            Column(Modifier.zIndex(1f).onSizeChanged { stripHeight = it.height }) { controls() }
            val insets = remember(density) {
                object : PaddingValues by padding {
                    override fun calculateTopPadding() = with(density) { (stripHeight + reach).toDp() }
                }
            }
            list(Modifier.fillMaxSize().then(under).then(cover), insets)
        }
    } else {
        // Без размытия список не нужно продлевать под шапку и строить невидимые дни.
        Column(modifier.fillMaxSize()) {
            controls()
            list(Modifier.weight(1f), padding)
        }
    }
}

/** Разделитель между воскресеньем и понедельником. */
@Composable
private fun NextWeekMark(daySpacing: Dp) {
    Column(Modifier.fillMaxWidth().padding(bottom = daySpacing)) {
        // Линии сверху и снизу: стык недель видно, не всматриваясь в подписи дней.
        HorizontalDivider(thickness = 1.dp, color = MaterialTheme.colorScheme.outlineVariant)
        Text(
            "Следующая неделя",
            // Оформление разделителя должно отличаться от заголовка дня.
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
        )
        HorizontalDivider(thickness = 1.dp, color = MaterialTheme.colorScheme.outlineVariant)
    }
}

/** Задержка до смены подписи свободного дня при отсутствии касаний. */
internal const val IDLE_MILLIS = (5 * 60 + 8) * 1000L
