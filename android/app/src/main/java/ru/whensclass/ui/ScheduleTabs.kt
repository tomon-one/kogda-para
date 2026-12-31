package ru.whensclass.ui

import android.os.SystemClock
import androidx.compose.animation.core.Transition
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.updateTransition
import androidx.compose.foundation.background
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.interaction.collectIsHoveredAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.layoutId
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.hideFromAccessibility
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import java.time.LocalDate
import kotlin.math.roundToInt
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import ru.whensclass.data.ExamsDto
import ru.whensclass.data.RetakesDto

/** Разделы расписания. Пересдачи и экзамены колледж публикует отдельными листами. */
enum class Tab(val title: String) {
    STUDENTS("Студентам"),
    TEACHERS("Преподавателям"),
    RETAKES("Пересдачи"),
    ROOMS("Аудитории"),
    EXAMS("Экзамены"),
}

internal data class Assessment(val title: String, val first: Tab, val live: Boolean)

// В дни между экзаменами название остаётся прежним. Будущий график доступен со дня публикации.
internal fun assessment(exams: ExamsDto?, retakes: RetakesDto?, today: LocalDate): Assessment {
    val date = today.toString()
    val days = exams?.rows.orEmpty()
    val rows = retakes?.rows.orEmpty()
    val slots = rows.flatMap { it.slots }
    val firstExam = days.minOfOrNull { it.date }.orEmpty()
    val lastExam = days.maxOfOrNull { it.date }.orEmpty()
    val firstRetake = slots.minOfOrNull { it.from }.orEmpty()
    val lastRetake = slots.maxOfOrNull { it.to }.orEmpty()
    val exam = date in firstExam..lastExam
    val retake = date in firstRetake..lastRetake
    val title = when {
        exam == retake -> "Аттестация"
        exam -> Tab.EXAMS.title
        else -> Tab.RETAKES.title
    }
    val first = when {
        exam -> Tab.EXAMS
        retake -> Tab.RETAKES
        firstRetake > date && (lastExam < date || firstRetake < firstExam) -> Tab.RETAKES
        days.isEmpty() && (rows.isNotEmpty() || exams != null && retakes == null) -> Tab.RETAKES
        else -> Tab.EXAMS
    }
    return Assessment(title, first, lastExam >= date || lastRetake >= date || rows.any { it.slots.isEmpty() })
}

private val singleTime = Regex("""\d{1,2}[:.]\d{2}""")

internal fun assessmentTime(value: String): String {
    val time = value.trim()
    return if (singleTime.matches(time)) "Начало в ${time.replace('.', ':')}" else time
}

/** Ниже этой высоты (альбомная, половина экрана) шапка и вкладки уезжают при прокрутке. */
internal const val SHORT_SCREEN_DP = 480

/**
 * Низ рядов вкладок с отступом до списка. «Стекло»: список уходит под шапку и вкладки и по этой границе
 * размывает себя под ними (DayList.kt).
 */
internal val LocalTabsBottom = androidx.compose.runtime.compositionLocalOf<androidx.compose.runtime.State<Float>?> { null }

@Composable
internal fun shortScreen(): Boolean = with(androidx.compose.ui.platform.LocalDensity.current) {
    androidx.compose.ui.platform.LocalWindowInfo.current.containerSize.height.toDp().value < SHORT_SCREEN_DP
}

/** Порядок вкладок в верхнем ряду: преподавателю первым — раздел преподавателей. */
private fun topTabs(teacherMode: Boolean): List<Tab> =
    if (teacherMode) listOf(Tab.TEACHERS, Tab.STUDENTS) else listOf(Tab.STUDENTS, Tab.TEACHERS)

/**
 * Вкладки над разделом и сам раздел ([content]). Нижний ряд (аттестация, аудитории)
 * уезжает вместе со списком и возвращается, когда список докручен до верха, как на сайте. Раздел из
 * нижнего ряда, опубликованный график ([session]) или настройка ([rowStays]) — ряд стоит.
 *
 * В альбомной и компактной раскладке уезжают оба верхних ряда, а полоска дней недели остаётся: она
 * живёт в списке ([DayList]).
 */
@Composable
internal fun ScheduleTabs(
    current: Tab,
    teacherMode: Boolean,
    onPick: (Tab) -> Unit,
    modifier: Modifier = Modifier,
    session: Assessment,
    rowStays: Boolean = false,
    /** Компактный вид (настройка): ряды уезжают, как в альбомной. */
    compact: Boolean? = null,
    preload: List<Tab>,
    content: @Composable ColumnScope.(Tab) -> Unit,
) {
    val tabsBottom = remember { androidx.compose.runtime.mutableFloatStateOf(0f) }
    val top = topTabs(teacherMode)
    // В альбомной ряды уезжают всегда: шапка иначе отнимает больше половины высоты.
    val short = shortScreen()
    val tight = compactView(compact)
    // В компактном виде место нужно карточкам: оба ряда уезжают, как в альбомной.
    val rowsGo = short || tight
    val lowerIndex = when (current) {
        Tab.EXAMS, Tab.RETAKES -> 0
        Tab.ROOMS -> 1
        else -> -1
    }
    val pinned by rememberUpdatedState((lowerIndex >= 0 || session.live || rowStays) && !rowsGo)
    var rowHeight by remember { mutableIntStateOf(0) }
    // Насколько ряды уехали вверх: от минус их высоты до нуля.
    var shift by remember { mutableFloatStateOf(0f) }
    LaunchedEffect(current, session.live, rowStays, tight) { shift = 0f }
    val scope = rememberCoroutineScope()
    val collapse = remember {
        object : NestedScrollConnection {
            var resumeAt = 0L
            var scrolling by mutableStateOf(false)

            fun move(dy: Float): Float {
                if (pinned || rowHeight == 0) return 0f
                val next = (shift + dy).coerceIn(-rowHeight.toFloat(), 0f)
                val used = next - shift
                shift = next
                return used
            }

            // Вверх — сначала уезжает ряд, потом листается список.
            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                resumeAt = SystemClock.uptimeMillis() + 250
                if (!scrolling) {
                    scrolling = true
                    // Возобновить замер скрытых списков, даже если новых кадров уже нет.
                    scope.launch {
                        do {
                            delay(resumeAt - SystemClock.uptimeMillis())
                        } while (SystemClock.uptimeMillis() < resumeAt)
                        scrolling = false
                    }
                }
                return if (available.y < 0f) Offset(0f, move(available.y)) else Offset.Zero
            }

            // Вниз — ряд возвращается тем, что список не смог взять: он уже наверху.
            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource) =
                if (available.y > 0f) Offset(0f, move(available.y)) else Offset.Zero
        }
    }
    val transition = updateTransition(current, label = "вкладки")
    val column = transition.animateFloat({ tween(200) }, label = "колонка") {
        if (it == top[1] || it == Tab.ROOMS) 1f else 0f
    }
    val row = transition.animateFloat({ tween(200) }, label = "ряд") { if (it in top) 0f else 1f }
    val upper: @Composable () -> Unit = {
        TabRow(column, row, lower = false) {
            top.forEach { TabButton(it, it == current, onPick) }
        }
    }
    androidx.compose.runtime.CompositionLocalProvider(LocalTabsBottom provides tabsBottom) {
    Column(modifier.fillMaxSize()) {
        // В обычной раскладке верхний ряд стоит; в альбомной и компактной уезжает вместе с нижним.
        if (!rowsGo) upper()
        // Сдвиг читается только при раскладке: прокрутка не пересобирает экран.
        Box(
            Modifier
                .clipToBounds()
                .layout { measurable, constraints ->
                    val row = measurable.measure(
                        constraints.copy(minHeight = 0, maxHeight = Constraints.Infinity),
                    )
                    rowHeight = row.height
                    val shown = (row.height + shift.roundToInt()).coerceAtLeast(0)
                    layout(row.width, shown) { row.place(0, shown - row.height) }
                },
        ) {
            Column {
                if (rowsGo) upper()
                TabRow(column, row, lower = true) {
                    val target = if (lowerIndex == 0) current else session.first
                    TabButton(target, target == current, onPick, session.live, session.title)
                    TabButton(Tab.ROOMS, current == Tab.ROOMS, onPick)
                }
            }
        }
        Spacer(Modifier.height(8.dp).fillMaxWidth().holdTouches())
        // Под рядами для «Стекла».
        TabPages(
            transition, preload, { collapse.scrolling },
            // У свёрнутого ряда нулевая высота. Начало списка известно и в этом случае,
            // а сдвиг входящей вкладки внутри TabPages на него не влияет.
            Modifier.weight(1f).zIndex(-1f).nestedScroll(collapse)
                .onGloballyPositioned { tabsBottom.floatValue = it.positionInRoot().y },
            content,
        )
    }
    }
}

internal val LocalTabActive = staticCompositionLocalOf<State<Boolean>> { mutableStateOf(true) }
private val LocalListPreparation = staticCompositionLocalOf { Mutex() }
private val LocalTabTransition = staticCompositionLocalOf<Transition<Tab>?> { null }
internal val LocalRoomsLayout = staticCompositionLocalOf { mutableStateOf(false) }

private val LazyListState.scrolled: Boolean
    get() = firstVisibleItemIndex != 0 || firstVisibleItemScrollOffset != 0

/** При раннем входе сначала рисуем шапку. Для восстановления прокрутки сразу нужны все строки. */
@Composable
internal fun LazyListState.showRowsAfterHeader(): Boolean {
    val active = LocalTabActive.current
    var ready by remember(this) { mutableStateOf(!active.value || scrolled) }
    if (!ready) LaunchedEffect(this) { withFrameNanos { ready = true } }
    return ready
}

/** Скрытый список измеряем меньшими порциями, чтобы не задержать нажатие на соседнюю вкладку. */
@Composable
internal fun preloadedList(list: LazyListState): Modifier {
    val active = LocalTabActive.current.value
    val steps = 8
    val quarter = steps / 4
    var step by remember {
        // При возврате на сохранённую позицию список нужен во всю высоту с первого кадра.
        mutableIntStateOf(if (list.scrolled) steps else 0)
    }
    val measured = remember { MutableStateFlow(-1) }
    val preparation = LocalListPreparation.current
    val transition = LocalTabTransition.current
    val roomsLayout = LocalRoomsLayout.current
    LaunchedEffect(active) {
        if (step == steps) return@LaunchedEffect
        if (active) {
            while (step < steps) withFrameNanos { step = (step + quarter).coerceAtMost(steps) }
            return@LaunchedEffect
        }
        preparation.withLock {
            while (step < steps) {
                // При прокрутке TabPages пропускает скрытые списки. Не копим шаги за это время.
                measured.first { it >= step }
                delay(12)
                withFrameNanos { step++ }
            }
            measured.first { it == steps }
        }
    }
    return Modifier.layout { child, bounds ->
        // Пока открывается соседняя вкладка, сохраняем прежнюю высоту скрытого списка.
        val last = measured.value
        val part = when {
            // На первом кадре с поиском строки ещё не готовы. Пустой список измерять незачем.
            active || last !in 0 until step -> step
            roomsLayout.value || transition != null && transition.currentState != transition.targetState -> last
            else -> step
        }
        measured.value = part
        // Даже при нулевой высоте LazyColumn может собрать первую строку вместе с поиском.
        if (part == 0) return@layout layout(bounds.minWidth, bounds.minHeight) {}
        val list = if (part == steps) child.measure(bounds) else {
            val height = bounds.maxHeight / steps * part
            child.measure(bounds.copy(minHeight = minOf(bounds.minHeight, height), maxHeight = height))
        }
        layout(list.width, list.height) { list.place(0, 0) }
    }
}

/** Готовые списки измеряем заранее. Во время перехода рисуем только выбранный. */
@Composable
private fun TabPages(
    transition: Transition<Tab>,
    preload: List<Tab>,
    scrolling: () -> Boolean,
    modifier: Modifier,
    content: @Composable ColumnScope.(Tab) -> Unit,
) {
    val current = transition.targetState
    var prepared by remember { mutableStateOf(setOf(current)) }
    val preparation = remember { Mutex() }
    val roomsLayout = remember { mutableStateOf(false) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val focus = LocalFocusManager.current
    LaunchedEffect(current) {
        focus.clearFocus()
        if (current !in prepared) prepared += current
    }
    LaunchedEffect(lifecycle, preload, current) {
        if (preload.all { it in prepared }) return@LaunchedEffect
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            // Дать расписанию или переходу отрисоваться до подготовки соседей.
            withFrameNanos { }
            delay(250)
            for (page in preload) {
                if (page in prepared) continue
                // Последние строки списка и новая вкладка не должны попасть в один кадр.
                // Открытие по нажатию идёт через current и не ждёт подготовки.
                preparation.withLock {
                    withFrameNanos { }
                    snapshotFlow(scrolling).first { !it }
                    prepared += page
                }
                // Пока идёт запрос кабинетов, можно подготовить аттестацию до раскладки этажей.
                if (page == Tab.ROOMS) withFrameNanos { } else delay(160)
            }
        }
    }
    Layout(
        modifier = modifier.fillMaxSize(),
        content = {
            for (page in prepared + current) key(page) {
                val active = page == current
                val progress = transition.animateFloat({ tween(200) }, label = page.title) {
                    if (it == page) 1f else 0f
                }
                CompositionLocalProvider(
                    LocalTabActive provides rememberUpdatedState(active),
                    LocalListPreparation provides preparation,
                    LocalTabTransition provides transition,
                    LocalRoomsLayout provides roomsLayout,
                ) {
                    // Списки за экраном не должны участвовать в навигации.
                    val hidden = if (!active) Modifier
                        .clearAndSetSemantics { hideFromAccessibility() }
                        .focusProperties { onEnter = { cancelFocusChange() } }.focusGroup()
                    else Modifier
                    Column(
                        Modifier.layoutId(page).fillMaxSize().then(hidden)
                            .graphicsLayer {
                                // Без отдельного буфера. Новые строки видны уже в первом кадре.
                                compositingStrategy = CompositingStrategy.ModulateAlpha
                                // Сдвигаем готовый слой, чтобы при возврате не строить заново стекло и карточки.
                                translationX = if (active) 0f else size.width * 2
                                alpha = if (active) 0.3f + 0.7f * progress.value else 0f
                                // Дробный сдвиг меняет способ отрисовки размытого слоя расписания.
                                translationY = if (active) ((1f - progress.value) * 12.dp.toPx()).roundToInt().toFloat() else 0f
                            },
                    ) { content(page) }
                }
            }
        },
    ) { children, constraints ->
        val visible = children.first { it.layoutId == current }.measure(constraints)
        // Пока прячется ряд вкладок, доступная высота меняется на каждом пикселе.
        val hidden = if (scrolling()) emptyList() else children.mapNotNull {
            if (it.layoutId == current) return@mapNotNull null
            val page = it.measure(constraints)
            // Графикам достаточно предварительного замера.
            when (it.layoutId) {
                Tab.STUDENTS, Tab.TEACHERS, Tab.ROOMS -> page
                else -> null
            }
        }
        layout(visible.width, visible.height) {
            hidden.forEach { it.place(0, 0) }
            visible.place(0, 0)
        }
    }
}

/** Объяснение вместо пустого экрана: пустой раздел без слов читается как поломка. */
@Composable
internal fun Explanation(
    title: String,
    text: String,
    sourceUrl: String? = null,
    busy: Boolean = false,
    /** «Повторить» под текстом: отдельной строкой после [Explanation] ей не осталось бы места. */
    onRetry: (() -> Unit)? = null,
    /** Плашки над объяснением — когда экран низкий и над вкладками им не место. */
    header: (@Composable () -> Unit)? = null,
) {
    Column(Modifier.fillMaxSize().verticalScroll(androidx.compose.foundation.rememberScrollState())) {
        header?.invoke()
        ExplanationContent(title, text, sourceUrl, busy, onRetry)
    }
}

@Composable
internal fun ExplanationContent(
    title: String,
    text: String,
    sourceUrl: String? = null,
    busy: Boolean = false,
    onRetry: (() -> Unit)? = null,
) {
    val context = LocalContext.current
    Column(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (busy && LocalTabActive.current.value) {
            CircularProgressIndicator(modifier = Modifier.size(28.dp).padding(bottom = 4.dp))
            Spacer(Modifier.height(12.dp))
        }
        Text(
            title,
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center,
        )
        Text(
            text,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = 8.dp),
        )
        // Колледж не выложил или сервер не нашёл лист — отсюда не видно; зато видно, где лежит ответ.
        sourceUrl?.let { url ->
            ActionButton(
                label = "Открыть таблицу колледжа",
                onClick = { openLink(context, url) },
                modifier = Modifier.fillMaxWidth(),
            )
        }
        onRetry?.let { ActionButton(label = "Повторить", onClick = it, modifier = Modifier.fillMaxWidth()) }
    }
}

// На первом нажатии компиляция шейдера волны задерживает показ вкладки.
@Composable
internal fun Modifier.tabHighlight(source: MutableInteractionSource, radius: Dp = 0.dp): Modifier {
    val pressed = source.collectIsPressedAsState()
    val focused = source.collectIsFocusedAsState()
    val hovered = source.collectIsHoveredAsState()
    val tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.12f)
    return drawBehind {
        if (pressed.value || focused.value || hovered.value) drawRoundRect(tint, cornerRadius = CornerRadius(radius.toPx()))
    }
}

@Composable
private fun TabRow(column: State<Float>, row: State<Float>, lower: Boolean, content: @Composable RowScope.() -> Unit) {
    val tint = MaterialTheme.colorScheme.primary
    Row(
        Modifier.fillMaxWidth().height(48.dp).graphicsLayer()
            .background(MaterialTheme.colorScheme.background).selectableGroup()
            .drawBehind {
                // Одна полоска на два ряда. Во время перехода между рядами они делят её яркость.
                val alpha = if (lower) row.value else 1f - row.value
                if (alpha > 0f) {
                    val width = size.width / 2
                    val x = width * if (layoutDirection == LayoutDirection.Ltr) column.value else 1f - column.value
                    val y = size.height - 1.dp.toPx()
                    drawLine(tint, Offset(x, y), Offset(x + width, y), 2.dp.toPx(), alpha = alpha)
                }
            },
        content = content,
    )
}

@Composable
private fun RowScope.TabButton(tab: Tab, selected: Boolean, onPick: (Tab) -> Unit, live: Boolean = false, title: String = tab.title) {
    val source = remember { MutableInteractionSource() }
    val colors = MaterialTheme.colorScheme
    Box(
        Modifier.weight(1f).fillMaxSize().tabHighlight(source)
            .selectable(
                selected, interactionSource = source, indication = null,
                role = Role.Tab, onClick = { onPick(tab) },
            )
            .padding(horizontal = 16.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            title,
            style = MaterialTheme.typography.labelLarge,
            fontWeight = if (live) FontWeight.SemiBold else null,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            // Тесно (крупный шрифт, разделённый экран) — «Преподавателям» мельчает, многоточие в последнюю очередь.
            autoSize = FIT,
            color = if (live) colors.primary else colors.onSurface,
            modifier = if (live) Modifier
                .background(colors.primary.copy(alpha = 0.14f), RoundedCornerShape(50))
                .padding(horizontal = 8.dp, vertical = 3.dp)
            else Modifier,
        )
    }
}
