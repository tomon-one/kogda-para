package ru.whensclass.ui

import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentHeight
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.text.BasicText
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.layout.layout
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import ru.whensclass.data.RoomUseDto
import ru.whensclass.data.RoomsAnswer
import ru.whensclass.data.RoomsDto
import ru.whensclass.widget.currentLessonNumber
import ru.whensclass.widget.formatDayRange
import ru.whensclass.widget.lessonTime
import ru.whensclass.widget.dayPrefix
import ru.whensclass.widget.parseTime
import ru.whensclass.widget.plural
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime

/**
 * Последний ответ вкладки «Аудитории». Живёт выше вкладки: иначе каждое переключение стирало бы его
 * и кабинеты грузились бы заново.
 */
@Stable
class RoomsMemory {
    var body by mutableStateOf<RoomsDto?>(null)
    internal var pending by mutableIntStateOf(0)
    internal val awaitingFirst get() = body == null && pending > 0
    // На какой запрос ответ в `body` и когда он пришёл: полежавший перечитывается.
    var loadedFor by mutableStateOf<String?>(null)
    var loadedAt by mutableLongStateOf(0L)
    var loadedRetry by mutableIntStateOf(-1)
    // ⟳ на экране: не загрузившееся — заново.
    var nudge by mutableIntStateOf(0)
    private var attempted: String? = null
    private var attemptedAt = 0L

    // Сбой не должен порождать фоновый запрос при каждом возврате из настроек.
    // Явное открытие и «Повторить» по-прежнему позволяют загрузить сразу.
    internal fun beginLoad(request: String, retry: Int, visible: Boolean, now: Long): Boolean {
        if (loadedFor == request && loadedRetry == retry && now - loadedAt in 0 until ROOMS_FRESH_MILLIS) return false
        if (!visible && attempted == request && now - attemptedAt in 0 until ROOMS_FRESH_MILLIS) return false
        attempted = request
        attemptedAt = now
        return true
    }
}

/**
 * Кабинеты: какие свободны по расписанию на паре дня, какие заняты и где накладки (docs/api.md,
 * /v2/rooms), как вкладка на сайте. «По расписанию» всерьёз: ключей, переносов и мероприятий
 * таблица не знает.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RoomsScreen(
    load: suspend (String?) -> RoomsAnswer,
    today: LocalDate,
    now: LocalTime,
    memory: RoomsMemory = remember { RoomsMemory() },
    unsupported: Boolean = false,
) {
    // Выбранные день и пара — на тот день, когда их выбрали: назавтра вкладка открывается на сегодняшнем.
    var date by rememberSaveable { mutableStateOf<String?>(null) }
    var pair by rememberSaveable { mutableIntStateOf(0) }
    var chosenOn by rememberSaveable { mutableStateOf<String?>(null) }
    val fresh = chosenOn == today.toString()
    val active = date.takeIf { fresh }
    val activePair = pair.takeIf { fresh } ?: 0
    fun choose(day: String?, number: Int) {
        date = day; pair = number; chosenOn = today.toString()
    }

    var retry by rememberSaveable { mutableIntStateOf(0) }
    var body by memory::body
    var loadedFor by memory::loadedFor
    var loadedAt by memory::loadedAt
    var loadedRetry by memory::loadedRetry
    var failed by remember { mutableStateOf(false) }
    var missing by remember { mutableStateOf(false) }
    var answered by remember { mutableStateOf(false) }
    val request = active ?: "сегодня $today"
    suspend fun refresh(opened: Boolean) {
        if (!memory.beginLoad(request, retry, opened, System.currentTimeMillis())) return
        failed = false
        missing = false
        // При смене запроса отмена предыдущего может завершиться уже после начала следующего.
        memory.pending++
        val answer = try {
            load(active)
        } finally {
            memory.pending--
        }
        val got = answer.body
        answered = answer.answered
        when {
            got != null -> {
                body = got; loadedFor = request; loadedAt = System.currentTimeMillis(); loadedRetry = retry
            }
            answer.missing -> {
                if (loadedFor == request) loadedFor = null
                missing = true
            }
            else -> failed = true
        }
    }

    // Вход во время предзагрузки не отменяет запрос. Когда он завершится, проверим кэш.
    val visible by LocalTabActive.current
    LaunchedEffect(request, retry, ScreenClock.resumes, memory.nudge, unsupported) {
        var first = true
        snapshotFlow { visible }.collect { opened ->
            if (opened || first && active == null && !unsupported) refresh(opened)
            first = false
        }
    }

    val shown = body
    val ready = shown != null && loadedFor == request
    if (shown == null) {
        if (!visible) return
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
            Status(failed, missing, active == null, answered, unsupported) { retry++ }
        }
        return
    }

    val numbers = shown.bells.keys.mapNotNull { it.toIntOrNull() }.sorted()
    val days = shown.days.ifEmpty { listOf(shown.date) }.take(DAYS_SHOWN)
    // Время пар — теми же функциями, что у расписания и виджетов: пара идёт до последней минуты
    // включительно, иначе вкладки расходились бы на звонке.
    val moment = LocalDateTime.of(today, now)
    // Поздно вечером сегодняшние пары кончились — сразу к следующему дню, с первой пары.
    if (ready && active == null && shown.date == today.toString() && days.size > 1 && openingDay(shown.bells, moment) != today && visible) {
        LaunchedEffect(Unit) { choose(days[1], 0) }
    }
    // Сегодня — идущая или следующая пара, иначе первая.
    val chosen = activePair.takeIf { it in numbers } ?: run {
        if (shown.date != today.toString()) numbers.firstOrNull() ?: 1
        else numbers.firstOrNull { n -> parseTime(shown.bells[n.toString()]?.getOrNull(1))?.let { now <= it } == true }
            ?: numbers.lastOrNull() ?: 1
    }
    // Идущая сейчас пара — своей рамкой, чтобы её было видно и при другой выбранной.
    val running = runCatching { LocalDate.parse(shown.date) }.getOrNull()?.let { currentLessonNumber(shown.bells, it, moment) }
    val busy = shown.busy[chosen.toString()].orEmpty()
    // Кабинет в списках — с корпусом, если он не главный: «Вход 2, 55», «Восход, 221»,
    // как он стоит в карточках свободных.
    val buildingOf = remember(shown) {
        shown.buildings.filter { it.name != "Главный корпус" }.flatMap { b -> b.rooms.map { it.room to b.name } }.toMap()
    }
    fun place(room: String): String {
        val building = buildingOf[room] ?: return room
        return "$building, " + room.removePrefix("$building ")
    }
    val clashes = shown.clashes.filter { it.number == chosen }
    // Кнопка горит у дня на экране, а пока выбранный грузится или не пришёл — у него.
    val selected = if (ready) shown.date else active ?: shown.date

    val list = rememberLazyListState()
    // Не собираем обе строки кнопок и первый корпус в кадре перехода на вкладку.
    // При восстановлении прокрутки все ключи нужны списку сразу.
    val lastSection = 1 + ROOM_PARTS.size
    var section by remember {
        val atStart = list.firstVisibleItemIndex == 0 && list.firstVisibleItemScrollOffset == 0
        mutableIntStateOf(if (atStart) 0 else lastSection)
    }
    val measured = remember { MutableStateFlow(-1) }
    // Размещаем кнопки за экраном в отдельном кадре. Иначе при раннем входе
    // приходится впервые размещать и кнопки, и уже добавленные этажи.
    var placeList by remember { mutableStateOf(false) }
    LaunchedEffect(measured) {
        measured.first { it >= 1 }
        withFrameNanos { }
        placeList = true
    }
    LaunchedEffect(ready) {
        if (!ready) return@LaunchedEffect
        while (section < lastSection) {
            // Во время прокрутки TabPages пропускает скрытые вкладки. Не копим шаги к её концу.
            measured.first { it >= section }
            if (!visible) delay(32)
            // Если вкладку успели открыть, оставляем кадр анимации до добавления кабинетов.
            if (visible) withFrameNanos { }
            // Между кадрами касание может вызвать замер списка прямо в обработчике ввода.
            withFrameNanos { section++ }
        }
    }
    // Корпус занимает одну строку LazyColumn. Замер даже части её высоты собирал сразу все кабинеты.
    val staged = Modifier.layout { child, bounds ->
        val part = section
        val content = child.measure(bounds)
        measured.value = part
        layout(content.width, content.height) {
            if (placeList || visible) content.place(0, 0)
        }
    }
    LazyColumn(state = list, modifier = staged, contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp)) {
        item(key = "дни") {
            ChipsLabel("День")
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth().selectableGroup()) {
                days.forEach { d ->
                    val day = runCatching { LocalDate.parse(d) }.getOrNull()
                    val label = day?.let { dayPrefix(it, today)?.replaceFirstChar(Char::uppercase) }
                        ?: if (day == null) d else formatDayRange(day, day).substringBefore(',')
                    // Тот же день ещё раз — повтор, если он не загрузился.
                    RoomChoice(label, selected = d == selected) {
                        if (d == active) retry++ else choose(d, 0)
                    }
                }
            }
        }
        if (!ready) {
            item(key = "статус") { Status(failed, missing, active == null, answered, unsupported) { retry++ } }
        } else {
        if (section == 0) return@LazyColumn
        item(key = "пары") {
            ChipsLabel("Пара")
            // Номера пар делят строку поровну: семь кнопок не переносятся и на узком экране.
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth().selectableGroup()) {
                numbers.forEach { n ->
                    RoomChoice("$n", selected = n == chosen, running = n == running) { choose(active, n) }
                }
            }
            Text(
                "$chosen пара" + (lessonTime(shown.bells, chosen)?.let { ", $it" } ?: "") +
                    (if (chosen == running) " · идёт сейчас" else ""),
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(start = 4.dp, top = 2.dp),
            )
        }
        if (section < 2) return@LazyColumn
        shown.buildings.forEach { building ->
            item(key = "корпус:${shown.date}:$chosen:${building.name}") {
                val free = remember(building, busy) {
                    building.rooms.filter { it.room !in busy }.sortedBy { it.floor }
                }
                // При смене дня или пары старые кабинеты гаснут быстрее, чем появляются новые.
                CardFrame(
                    Modifier.fillMaxWidth().padding(top = 8.dp)
                        .animateItem(fadeInSpec = tween(220), fadeOutSpec = tween(90)),
                ) {
                    Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                        Text(building.name, fontWeight = FontWeight.SemiBold)
                        // Из тех, где по таблице бывают пары: других кабинетов колледжа в ней нет (пояснение внизу).
                        Text(
                            "свободно ${free.size} из " + plural(building.rooms.size, "кабинета", "кабинетов", "кабинетов"),
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        // Ровно под строкой выше, без своего отступа (Note — для текста вне карточки).
                        if (free.isEmpty()) {
                            Text(
                                "Свободных по расписанию нет.",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(top = 6.dp),
                            )
                        }
                        // На одном этаже может быть больше половины кабинетов. Добавляем их
                        // по порядку, а счётчик и ширина подписей сразу за весь корпус.
                        val byFloor = remember(free, section) {
                            val total = ROOM_PARTS.last()
                            val count = (free.size * ROOM_PARTS[section - 2] + total - 1) / total
                            free.subList(0, count).groupBy { it.floor }
                        }
                        // Десятки свободных кабинетов используют один стиль и фон на весь корпус.
                        val green = MaterialTheme.colorScheme.online
                        val style = MaterialTheme.typography.bodyMedium.copy(color = green, fontWeight = FontWeight.SemiBold)
                        val chip = Modifier.drawBehind {
                            drawRoundRect(green.copy(alpha = 0.14f), cornerRadius = CornerRadius(10.dp.toPx()))
                        }.padding(horizontal = 8.dp, vertical = 3.dp)
                        // Этажа не знает ни один кабинет корпуса (Вход 2) — без пустой колонки подписей.
                        val floors = free.any { it.floor.isNotEmpty() }
                        byFloor.forEach { (floor, rooms) ->
                            Row(Modifier.padding(top = 6.dp)) {
                                // В одну строку и шире при крупном шрифте: «эта / ж» не читается.
                                if (floors) Text(
                                    if (floor.isNotEmpty()) "$floor этаж" else "",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 1,
                                    softWrap = false,
                                    modifier = Modifier.widthIn(min = 48.dp).padding(top = 4.dp, end = 4.dp),
                                )
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                    rooms.forEach { BasicText(it.room.removePrefix("Восход "), modifier = chip, style = style) }
                                }
                            }
                        }
                    }
                }
            }
            if (section < lastSection) return@LazyColumn
        }
        if (clashes.isNotEmpty()) {
            item(key = "накладки") {
                // В таблице на одно время в кабинет поставлены разные пары — ошибка колледжа или
                // перенос: кто-то будет в другом месте.
                Section("Две пары в одном кабинете")
                Note("По таблице здесь в одно время разные пары — уточните, где ваша.")
                Card { clashes.forEachIndexed { i, c -> if (i > 0) CardDivider(); Uses(place(c.room), c.lessons) } }
            }
        }
        if (section < lastSection) return@LazyColumn
        if (busy.isNotEmpty()) {
            item(key = "заняты") {
                var open by rememberSaveable { mutableStateOf(false) }
                Text(
                    (if (open) "▾ " else "▸ ") + "Кто где занят — " + plural(busy.size, "кабинет", "кабинета", "кабинетов"),
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.fillMaxWidth().clickable { open = !open }.padding(start = 4.dp, top = 16.dp, bottom = 4.dp),
                )
                if (open) Card { busy.toSortedMap().entries.forEachIndexed { i, (room, uses) -> if (i > 0) CardDivider(); Uses(place(room), uses) } }
            }
        }
        item(key = "пояснение") {
            Note(
                "Показано по расписанию колледжа. В списке — кабинеты, где по нему бывают пары; переносов и мероприятий в нём нет." +
                    (if (shown.unread.isEmpty()) "" else " Не учтены кабинеты " +
                        plural(shown.unread.size, "группы", "групп", "групп") +
                        ", у которых день не прочитан: " + shown.unread.joinToString(", ") + ".") +
                    (if (shown.unpublished == 0) "" else " Не учтены кабинеты " +
                        plural(shown.unpublished, "группы", "групп", "групп") +
                        ", которым колледж ещё не выложил этот день."),
            )
        }
        }
    }
}

/** Загрузка, сбой или «дня в таблице нет» — с повтором, где он поможет. */
@Composable
private fun Status(failed: Boolean, missing: Boolean, today: Boolean, answered: Boolean, unsupported: Boolean, retry: () -> Unit) {
    when {
        missing -> ExplanationContent(
            if (today) "Ближайших дней в таблице нет" else "Этого дня в таблице нет",
            "Колледж ещё не выложил расписание.",
        )
        failed -> ExplanationContent("Аудитории не загрузились", failureText(answered, unsupported), onRetry = retry)
        // При быстром ответе создание и первая отрисовка крутилки задерживают сами кабинеты.
        else -> Text(
            "Загрузка аудиторий…",
            modifier = Modifier.fillMaxWidth().padding(32.dp)
                .semantics { progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate },
            textAlign = TextAlign.Center,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** Ответ полежал — при возврате на экран перечитать: колледж правит лист и днём. */
private const val ROOMS_FRESH_MILLIS = 5 * 60 * 1000L

/** Сколько дней показывать: сегодня, завтра и следующий учебный — дальше колледж всё равно переставит. */
private const val DAYS_SHOWN = 3
// В первом кадре строится ещё и карточка корпуса, в последнем — занятые кабинеты
// и пояснение. Оставляем на эти кадры вдвое меньше номеров, чем на промежуточные.
private val ROOM_PARTS = intArrayOf(1, 3, 5, 6)

@Composable
private fun Note(text: String) = Text(
    text,
    style = MaterialTheme.typography.bodySmall,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
    modifier = Modifier.padding(start = 4.dp, top = 4.dp, bottom = 8.dp),
)

@Composable
private fun Section(text: String) = Text(
    text,
    style = MaterialTheme.typography.titleSmall,
    fontWeight = FontWeight.SemiBold,
    modifier = Modifier.padding(start = 4.dp, top = 16.dp),
)

@Composable
private fun Card(content: @Composable () -> Unit) =
    CardFrame(Modifier.fillMaxWidth().padding(top = 8.dp)) { Column { content() } }

/** Кабинет и кто в нём: каждая пара — своей строкой (группа, предмет, преподаватель). */
@Composable
private fun Uses(room: String, uses: List<RoomUseDto>) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
        Text(room, fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.primary)
        uses.forEach { u ->
            Text(
                androidx.compose.ui.text.buildAnnotatedString {
                    withStyle(androidx.compose.ui.text.SpanStyle(fontWeight = FontWeight.Medium)) { append(u.group) }
                    // Точка держится за предметом: строка не начинается с «· Фамилия».
                    append(" " + u.subject + (u.teachers.firstOrNull()?.let { "\u00A0· $it" } ?: ""))
                },
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(top = 2.dp),
            )
        }
    }
}

@Composable
private fun RowScope.RoomChoice(label: String, selected: Boolean, running: Boolean = false, onClick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val shape = FilterChipDefaults.shape
    val border = when {
        running -> Modifier.border(2.dp, colors.primary, shape)
        selected -> Modifier
        else -> Modifier.border(1.dp, colors.outlineVariant, shape)
    }
    val base = MaterialTheme.typography.labelLarge
    BasicText(
        label, maxLines = 1,
        style = base.copy(
            textAlign = TextAlign.Center,
            color = if (selected) colors.onSecondaryContainer else colors.onSurfaceVariant,
            fontWeight = if (running) FontWeight.Bold else base.fontWeight,
        ),
        // Крупный шрифт — надпись мельчает, а не обрезается до «Сегод» (FIT, как у кнопок).
        autoSize = if (label.length > 1) FIT else null,
        modifier = Modifier.weight(1f)
            .selectable(selected, role = Role.RadioButton, onClick = onClick)
            .padding(vertical = 8.dp)
            .then(if (selected) Modifier.background(colors.secondaryContainer, shape) else Modifier)
            .then(border)
            .heightIn(min = 32.dp).wrapContentHeight().padding(horizontal = 8.dp),
    )
}

@Composable
private fun ChipsLabel(text: String) = Text(
    text,
    style = MaterialTheme.typography.bodySmall,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
    modifier = Modifier.padding(start = 4.dp, top = 8.dp),
)
