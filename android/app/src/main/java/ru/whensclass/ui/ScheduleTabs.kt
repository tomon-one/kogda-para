package ru.whensclass.ui

import androidx.compose.foundation.background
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
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SecondaryTabRow
import androidx.compose.material3.TabRowDefaults
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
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

/** Разделы расписания. Пересдачи и экзамены колледж публикует отдельными листами. */
enum class Tab(val title: String) {
    STUDENTS("Студентам"),
    TEACHERS("Преподавателям"),
    RETAKES("Пересдачи"),
    ROOMS("Аудитории"),
    EXAMS("Экзамены"),
}

/** Ниже этой высоты (альбомная, половина экрана) шапка и вкладки уезжают при прокрутке. */
internal const val SHORT_SCREEN_DP = 480

/**
 * Низ рядов вкладок на экране. «Стекло»: список уходит под шапку и вкладки и по этой границе
 * размывает себя под ними (DayList.kt).
 */
internal val LocalTabsBottom = androidx.compose.runtime.compositionLocalOf<androidx.compose.runtime.State<Float>?> { null }

/** Порядок вкладок в верхнем ряду: преподавателю первым — раздел преподавателей. */
private fun topTabs(teacherMode: Boolean): List<Tab> =
    if (teacherMode) listOf(Tab.TEACHERS, Tab.STUDENTS) else listOf(Tab.STUDENTS, Tab.TEACHERS)

/**
 * Вкладки над разделом и сам раздел ([content]). Нижний ряд (пересдачи, аудитории, экзамены)
 * уезжает вместе со списком и возвращается, когда список докручен до верха, как на сайте. Раздел из
 * нижнего ряда, идущие пересдачи ([live]) или настройка ([rowStays]) — ряд стоит.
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
    live: Boolean = false,
    examsLive: Boolean = false,
    rowStays: Boolean = false,
    /** Компактный вид (настройка): ряды уезжают, как в альбомной. */
    compact: Boolean? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val tabsBottom = remember { androidx.compose.runtime.mutableFloatStateOf(0f) }
    val top = topTabs(teacherMode)
    // В альбомной ряды уезжают всегда: шапка иначе отнимает больше половины высоты.
    val config = androidx.compose.ui.platform.LocalConfiguration.current
    val short = config.screenHeightDp < SHORT_SCREEN_DP
    val tight = compactView(
        choice = compact,
        widthDp = config.screenWidthDp /
            androidx.compose.ui.platform.LocalDensity.current.fontScale.coerceAtLeast(1f),
    )
    // В компактном виде место нужно карточкам: оба ряда уезжают, как в альбомной.
    val rowsGo = short || tight
    val pinned by rememberUpdatedState((current.ordinal >= 2 || live || examsLive || rowStays) && !rowsGo)
    var rowHeight by remember { mutableIntStateOf(0) }
    // Насколько ряды уехали вверх: от минус их высоты до нуля.
    var shift by remember { mutableFloatStateOf(0f) }
    LaunchedEffect(current, live, examsLive, rowStays, tight) { shift = 0f }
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
                    selectedTabIndex = (current.ordinal - 2).coerceIn(0, 2),
                    containerColor = MaterialTheme.colorScheme.background,
                    divider = {},
                    indicator = {
                        // Полоску под нижним рядом — только когда там и правда выбран раздел: иначе
                        // она подчёркивает пустое место.
                        if (current.ordinal >= 2) {
                            TabRowDefaults.SecondaryIndicator(
                                Modifier.tabIndicatorOffset(current.ordinal - 2, matchContentSize = false),
                            )
                        }
                    },
                ) {
                    TabButton(Tab.RETAKES, current, onPick, live)
                    TabButton(Tab.ROOMS, current, onPick)
                    TabButton(Tab.EXAMS, current, onPick, examsLive)
                }
            }
        }
        Spacer(Modifier.height(8.dp).fillMaxWidth().holdTouches())
        // Сменилась вкладка — раздел проявляется (как на сайте), а не подменяется рывком.
        val shown = remember(current) { androidx.compose.animation.core.Animatable(0f) }
        LaunchedEffect(current) {
            shown.animateTo(1f, androidx.compose.animation.core.tween(260, easing = androidx.compose.animation.core.LinearOutSlowInEasing))
        }
        Column(
            // Слой прозрачности — только пока идёт проявление: на списке он утяжелял листание и
            // сворачивание рядов. Под рядами (у «Стекла» список заходит под них); без отдельного
            // слоя, иначе слой обрезал бы заходящее.
            Modifier.weight(1f).zIndex(-1f).nestedScroll(collapse)
                .then(
                    if (shown.value < 1f) {
                        Modifier.graphicsLayer {
                            alpha = shown.value
                            compositingStrategy = androidx.compose.ui.graphics.CompositingStrategy.ModulateAlpha
                        }
                    } else {
                        Modifier
                    },
                ),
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
    val context = LocalContext.current
    // Листается: в альбомной и при крупном шрифте объяснению может не хватить высоты.
    Column(Modifier.fillMaxSize().verticalScroll(androidx.compose.foundation.rememberScrollState())) {
    header?.invoke()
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
}

@Composable
private fun TabButton(tab: Tab, current: Tab, onPick: (Tab) -> Unit, live: Boolean = false) {
    Tab(
        selected = tab == current,
        onClick = { onPick(tab) },
        text = {
            // Пересдачи идут — вкладка подсвечена, как сегодняшний день: о них должны узнать и те,
            // кто её не открывал (как на сайте).
            if (live) {
                Text(
                    tab.title,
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
                tab.title,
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
