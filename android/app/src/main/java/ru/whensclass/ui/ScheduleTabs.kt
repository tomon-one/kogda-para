package ru.whensclass.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.interaction.collectIsHoveredAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LocalRippleConfiguration
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SecondaryTabRow
import androidx.compose.material3.TabRowDefaults
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.zIndex
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import java.time.LocalDate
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
 * Низ рядов вкладок на экране. «Стекло»: список уходит под шапку и вкладки и по этой границе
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
    content: @Composable ColumnScope.() -> Unit,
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
    val collapse = remember {
        object : NestedScrollConnection {
            fun move(dy: Float): Float {
                if (pinned || rowHeight == 0) return 0f
                val next = (shift + dy).coerceIn(-rowHeight.toFloat(), 0f)
                val used = next - shift
                shift = next
                return used
            }

            // Вверх — сначала уезжает ряд, потом листается список.
            override fun onPreScroll(available: Offset, source: NestedScrollSource) =
                if (available.y < 0f) Offset(0f, move(available.y)) else Offset.Zero

            // Вниз — ряд возвращается тем, что список не смог взять: он уже наверху.
            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource) =
                if (available.y > 0f) Offset(0f, move(available.y)) else Offset.Zero
        }
    }
    val upper: @Composable () -> Unit = {
        // Полоска рисуется только в том ряду, где выбранная вкладка: иначе подчёркнутыми оказались бы две.
        SecondaryTabRow(
            selectedTabIndex = top.indexOf(current).coerceAtLeast(0),
            containerColor = MaterialTheme.colorScheme.background,
            divider = {},
            indicator = {
                val index = top.indexOf(current)
                if (index >= 0) {
                    TabRowDefaults.SecondaryIndicator(
                        Modifier.tabIndicatorOffset(index, matchContentSize = false),
                    )
                }
            },
        ) {
            top.forEach { TabButton(it, current, onPick) }
        }
    }
    androidx.compose.runtime.CompositionLocalProvider(LocalTabsBottom provides tabsBottom) {
    Column(modifier.fillMaxSize()) {
        // В обычной раскладке верхний ряд стоит; в альбомной и компактной уезжает вместе с нижним.
        if (!rowsGo) upper()
        // Сдвиг читается только при раскладке: прокрутка не пересобирает экран.
        Box(
            Modifier
                // Свёрнутый ряд — нулевой высоты, у такого boundsInRoot пустой: считаем сами.
                .onGloballyPositioned { tabsBottom.floatValue = it.positionInRoot().y + it.size.height }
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
                SecondaryTabRow(
                    selectedTabIndex = lowerIndex.coerceAtLeast(0),
                    containerColor = MaterialTheme.colorScheme.background,
                    divider = {},
                    indicator = {
                        // Полоску под нижним рядом — только когда там и правда выбран раздел: иначе
                        // она подчёркивает пустое место.
                        if (lowerIndex >= 0) {
                            TabRowDefaults.SecondaryIndicator(
                                Modifier.tabIndicatorOffset(lowerIndex, matchContentSize = false),
                            )
                        }
                    },
                ) {
                    val target = if (lowerIndex == 0) current else session.first
                    TabButton(target, current, onPick, session.live, session.title)
                    TabButton(Tab.ROOMS, current, onPick)
                }
            }
        }
        Spacer(Modifier.height(8.dp).fillMaxWidth().holdTouches())
        // Под рядами для «Стекла». Содержимое видно уже в первом кадре перехода.
        Column(
            Modifier.weight(1f).zIndex(-1f).nestedScroll(collapse),
            content = content,
        )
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
        if (busy) {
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
internal fun Modifier.tabHighlight(source: MutableInteractionSource): Modifier {
    val pressed by source.collectIsPressedAsState()
    val focused by source.collectIsFocusedAsState()
    val hovered by source.collectIsHoveredAsState()
    val tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.12f)
    return drawBehind { if (pressed || focused || hovered) drawRect(tint) }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TabButton(tab: Tab, current: Tab, onPick: (Tab) -> Unit, live: Boolean = false, title: String = tab.title) {
    val source = remember { MutableInteractionSource() }
    CompositionLocalProvider(LocalRippleConfiguration provides null) {
        Tab(
            selected = tab == current,
            interactionSource = source,
            modifier = Modifier.tabHighlight(source),
            onClick = { onPick(tab) },
            text = {
                if (live) {
                    Text(
                        title,
                        style = MaterialTheme.typography.labelLarge,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        // Тесно (крупный шрифт) — сначала мельчает, как остальные вкладки.
                        autoSize = FIT,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier
                            .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.14f), RoundedCornerShape(50))
                            .padding(horizontal = 8.dp, vertical = 3.dp),
                    )
                    return@Tab
                }
                Text(
                    title,
                    style = MaterialTheme.typography.labelLarge,
                    maxLines = 1,
                    // Тесно (крупный шрифт, разделённый экран) — «Преподавателям» мельчает, многоточие
                    // — только если и так не влезло.
                    overflow = TextOverflow.Ellipsis,
                    autoSize = FIT,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            },
        )
    }
}
