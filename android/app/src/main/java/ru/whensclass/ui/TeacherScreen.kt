package ru.whensclass.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.selection.toggleable
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import ru.whensclass.data.GroupDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.widget.plural

/**
 * Расписание преподавателя. Сервер собирает его, переворачивая расписание групп, поэтому у каждой
 * пары написано, каким группам она читается.
 */
@Composable
fun TeacherScreen(
    teachers: List<GroupDto>?,
    loadSchedule: suspend (String) -> ru.whensclass.data.ScheduleAnswer,
    pinned: List<String> = emptyList(),
    onTogglePin: (String) -> Unit = {},
    reloadKey: Int = 0,
    ownSchedule: ScheduleDto? = null,
    /** Часы экрана по звонкам [ownSchedule]. */
    now: java.time.LocalDateTime = rememberNow(),
    searchLabel: String = "Поиск по фамилии",
    /** Что за список — для «не загрузился»: экран служит и списком групп. */
    listName: String = "Список преподавателей",
    selfId: String? = null,
    startDay: String? = null,
    startKey: Int = 0,
    ownScheduleTitle: String = "Посмотреть других преподавателей",
    /** Открыть этого преподавателя ([openKey] — новое нажатие, а не поворот). */
    openId: String? = null,
    openKey: Int = 0,
    /** Вкладку открыли нажатием на неё: открытый из «Пересдач» уступает тому, что было на ней. */
    enterKey: Int = 0,
    /** Открытого из «Пересдач» закрыли («К списку», «назад») — туда и вернуться, как на сайте. */
    onLeaveOpened: () -> Unit = {},
    /** Как показывать названия предметов: короткие от службы или свои. */
    subjects: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
    /** Компактный вид карточек дней (настройка). */
    compact: Boolean? = null,
    /** Сервер больше не обслуживает эту сборку — «проверьте интернет» было бы неправдой. */
    unsupported: Boolean = false,
    /**
     * Плашки сбоя, когда шапке тесно (альбомная): строкой списка дней над днём открытия, а без
     * списка — над экраном. Над вкладками они отняли бы у списка всё место.
     */
    plates: (@Composable () -> Unit)? = null,
    othersTitle: String = "Другие преподаватели",
    // Дно списка — без утверждений про колледж: листы преподавателей в книге есть, скрытые и с
    // именами длиннее 31 символа, и сервер их не читает.
    endNote: (Int) -> String = { n ->
        "Всё. " +
            plural(n, "преподаватель", "преподавателя", "преподавателей") + "."
    },
) {
    // В роли преподавателя своё расписание уже на телефоне — сразу, без сети; список остальных — по
    // кнопке. Выбор и поиск переживают поворот.
    var browsing by rememberSaveable { mutableStateOf(false) }
    // Нажали на свой день виджета или своё уведомление — к своему расписанию, а не к открытому
    // коллеге. Только на новое нажатие.
    var handledKey by rememberSaveable { androidx.compose.runtime.mutableIntStateOf(startKey) }
    LaunchedEffect(startKey) {
        if (startKey != handledKey) {
            handledKey = startKey
            if (ownSchedule != null) browsing = false
        }
    }
    var pickedId by rememberSaveable { mutableStateOf<String?>(null) }
    var pickedName by rememberSaveable { mutableStateOf("") }
    // С нуля, а не с нынешнего [openKey]: вкладку открывает само нажатие на имя, и ключ при первом
    // входе уже новый — его надо исполнить.
    var handledOpen by rememberSaveable { androidx.compose.runtime.mutableIntStateOf(0) }
    // Открытый из «Пересдач» — не память вкладки: нажатие на саму вкладку возвращает то, что было
    // на ней (как на сайте).
    var viaOpen by rememberSaveable { mutableStateOf(false) }
    var beforeId by rememberSaveable { mutableStateOf<String?>(null) }
    var beforeName by rememberSaveable { mutableStateOf("") }
    var beforeBrowsing by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(openKey) {
        if (openKey != handledOpen && openId != null) {
            handledOpen = openKey
            if (!viaOpen) {
                beforeId = pickedId
                beforeName = pickedName
                beforeBrowsing = browsing
            }
            viaOpen = true
            browsing = true
            pickedId = openId
            pickedName = teachers?.firstOrNull { it.id == openId }?.name.orEmpty()
        }
    }
    fun restorePrevious() {
        viaOpen = false
        pickedId = beforeId
        pickedName = beforeName
        browsing = beforeBrowsing
    }
    var handledEnter by rememberSaveable { androidx.compose.runtime.mutableIntStateOf(enterKey) }
    LaunchedEffect(enterKey) {
        if (enterKey != handledEnter) {
            handledEnter = enterKey
            if (viaOpen) restorePrevious()
        }
    }
    if (ownSchedule != null && !browsing) {
        Column(modifier = Modifier.fillMaxSize()) {
            ScheduleDays(
                schedule = ownSchedule,
                today = now.toLocalDate(),
                clock = now,
                modifier = Modifier.weight(1f),
                startDay = startDay,
                startKey = startKey,
                weekStrip = true,
                underHead = true,
                header = plates,
                subjects = subjects,
                compact = compact,
            )
            TextButton(
                onClick = { browsing = true },
                modifier = Modifier.fillMaxWidth().padding(bottom = 8.dp),
            ) {
                Text(ownScheduleTitle, maxLines = 1, autoSize = FIT)
            }
        }
        return
    }

    val picked = pickedId?.let { GroupDto(it, pickedName) }
    fun pick(teacher: GroupDto?) {
        viaOpen = false
        pickedId = teacher?.id
        pickedName = teacher?.name.orEmpty()
    }
    // Прочитанное переживает поворот и смену вкладки: без сети иначе вместо него «Расписание не загрузилось».
    var schedule by rememberSaveable(stateSaver = ScheduleSaver) { mutableStateOf<ScheduleDto?>(null) }
    // Чьё расписание в [schedule]: у другого открытого — не показывать.
    var loadedFor by rememberSaveable { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(false) }
    // Чем ответил сервер на последнюю неудачу; null — не ответил.
    var failedCode by remember { mutableStateOf<Int?>(null) }
    // ⟳ не дошёл до сервера — на экране прежнее, как на сайте.
    var reloadFailed by remember { mutableStateOf(false) }
    var query by rememberSaveable { mutableStateOf("") }
    // Список уходит из композиции на всё время просмотра расписания.
    val listState = rememberLazyListState()

    // Открытый из «Пересдач» закрывают — вкладка возвращает своё, а человек — в «Пересдачи».
    fun close() {
        schedule = null
        if (viaOpen) {
            restorePrevious()
            onLeaveOpened()
        } else {
            pick(null)
        }
    }

    // Системное «назад» — к списку и к своему расписанию, как кнопки на экране.
    val active by LocalTabActive.current
    BackHandler(enabled = picked != null && active) { close() }
    BackHandler(enabled = picked == null && ownSchedule != null && browsing && active) { browsing = false }

    // reloadKey меняется по обновлению: перечитываем расписание открытого сейчас преподавателя.
    if (picked != null && active) LaunchedEffect(pickedId, reloadKey) {
        val teacher = picked
        loading = true
        val answer = loadSchedule(teacher.id)
        val fresh = answer.body
        failedCode = answer.code
        // Не загрузилось у того же — прежнее остаётся: человек его читал.
        val same = loadedFor == teacher.id && schedule != null
        reloadFailed = fresh == null && same
        if (fresh != null || !same) {
            schedule = fresh
            loadedFor = teacher.id
        }
        loading = false
    }

    if (picked != null) {
        ChosenTeacher(
            teacher = picked,
            schedule = schedule.takeIf { loadedFor == picked.id },
            loading = active && loading,
            reloadFailed = reloadFailed && !loading,
            failedCode = failedCode,
            unsupported = unsupported,
            teacherList = listName == "Список преподавателей",
            plates = plates,
            now = now,
            subjects = subjects,
            compact = compact,
            onBack = { close() },
        )
        return
    }

    if (ownSchedule != null) {
        TextButton(onClick = { browsing = false }, modifier = Modifier.padding(start = 8.dp)) {
            Text("Вернуться к своему расписанию", maxLines = 1, autoSize = FIT)
        }
    }

    // Список отступает от клавиатуры.
    Column(modifier = Modifier.fillMaxSize().imePadding()) {
        plates?.invoke()
        SearchField(query, {
            query = it
            listState.requestScrollToItem(0)
        }, searchLabel, Modifier.padding(horizontal = 16.dp))

        val list = teachers
        when {
            list == null -> if (active) Centered { CircularProgressIndicator() }

            list.isEmpty() -> Centered {
                Text(
                    "$listName не загрузился. Проверьте интернет и нажмите ⟳ вверху.",
                    style = MaterialTheme.typography.bodyMedium,
                )
            }

            else -> {
                val found = remember(list, query) { list.search(query) }
                // Закреплённые — отдельной группой сверху: видно, что закреплены, и при снятии не
                // перелетают через весь список. Сам человек — отдельной строкой над всеми.
                val self = remember(found, selfId) { selfId?.let { id -> found.firstOrNull { it.id == id } } }
                val (favourites, others) = remember(found, pinned, selfId) {
                    val candidates = if (self == null) found else found.filterNot { it.id == selfId }
                    if (pinned.isEmpty()) emptyList<GroupDto>() to candidates
                    else candidates.partition { it.id in pinned }
                }

                val showRows = listState.showRowsAfterHeader()
                // Без общего зазора: строки одной буквы — одна карточка ([lettered]); отдельные сверху отступают сами.
                val separate = Modifier.fillMaxWidth().padding(bottom = 6.dp)
                    .clip(RoundedCornerShape(14.dp)).background(MaterialTheme.colorScheme.surface)
                LazyColumn(
                    modifier = preloadedList(listState),
                    state = listState,
                    contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp),
                ) {
                    if (!showRows) return@LazyColumn
                    self?.let { own ->
                        item(key = "self-title") { SectionTitle("Ваше расписание") }
                        item(key = "self") {
                            TeacherRow(
                                modifier = separate,
                                teacher = own,
                                pinned = own.id in pinned,
                                isSelf = true,
                                onOpen = { pick(own) },
                                onTogglePin = { onTogglePin(own.id) },
                            )
                        }
                    }
                    if (favourites.isNotEmpty()) {
                        item(key = "pinned") { SectionTitle("Закреплённые") }
                        items(
                            favourites,
                            key = { "p-${it.id}" },
                            contentType = { "teacher" },
                        ) { teacher ->
                            TeacherRow(
                                modifier = separate,
                                teacher = teacher,
                                pinned = true,
                                onOpen = { pick(teacher) },
                                onTogglePin = { onTogglePin(teacher.id) },
                            )
                        }
                    }
                    if (found.isEmpty()) {
                        // Пустой экран после поиска читается как поломка.
                        item(key = "пусто") {
                            Text(
                                "Ничего не нашлось",
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(16.dp),
                            )
                        }
                    }
                    if (others.isNotEmpty() && (self != null || favourites.isNotEmpty())) {
                        item(key = "others") { SectionTitle(othersTitle) }
                    }
                    // По буквам, как в «Найдите себя»: одна карточка на букву.
                    lettered(others, batch = 2) { teacher, modifier ->
                        TeacherRow(
                            teacher = teacher,
                            pinned = false,
                            onOpen = { pick(teacher) },
                            onTogglePin = { onTogglePin(teacher.id) },
                            modifier = modifier,
                        )
                    }
                    if (query.isBlank()) {
                        item(key = "конец") { ListEnd(endNote(list.size)) }
                    }
                }
            }
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = 8.dp, top = 10.dp, bottom = 2.dp),
    )
}

@Composable
private fun TeacherRow(
    teacher: GroupDto,
    pinned: Boolean,
    onOpen: () -> Unit,
    onTogglePin: () -> Unit,
    modifier: Modifier,
    isSelf: Boolean = false,
) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        val name = Modifier.weight(1f).heightIn(min = 48.dp)
            .clickable(onClick = onOpen).padding(horizontal = 16.dp, vertical = 12.dp)
        if (isSelf) {
            Column(name) {
                Text(teacher.name, style = MaterialTheme.typography.bodyLarge)
                Text("это вы", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
            }
        } else {
            Text(teacher.name, modifier = name, style = MaterialTheme.typography.bodyLarge)
        }
        // Экранный чтец: что делает звёздочка и в каком она положении — символ «★» не объясняет.
        Text(
            if (pinned) "★" else "☆",
            style = MaterialTheme.typography.titleMedium,
            color = if (pinned) MaterialTheme.colorScheme.primary
            else MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier
                .heightIn(min = 48.dp)
                .toggleable(value = pinned, role = Role.Checkbox, onValueChange = { onTogglePin() })
                .semantics {
                    contentDescription = "Закрепить наверху списка"
                    stateDescription = if (pinned) "закреплён" else "не закреплён"
                }
                .padding(horizontal = 16.dp, vertical = 12.dp),
        )
    }
}

@Composable
internal fun Centered(content: @Composable () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(32.dp),
        horizontalArrangement = Arrangement.Center,
    ) {
        content()
    }
}

private val savedJson = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }

/** Открытое расписание — в сохраняемом состоянии экрана строкой JSON. */
private val ScheduleSaver = androidx.compose.runtime.saveable.Saver<ScheduleDto?, String>(
    save = { it?.let { schedule -> savedJson.encodeToString(ScheduleDto.serializer(), schedule) } },
    restore = { runCatching { savedJson.decodeFromString(ScheduleDto.serializer(), it) }.getOrNull() },
)
