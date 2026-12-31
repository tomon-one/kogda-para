package ru.whensclass.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import ru.whensclass.data.GroupDto
import ru.whensclass.data.RetakeDto
import ru.whensclass.data.RetakesDto
import ru.whensclass.widget.formatDayRange
import ru.whensclass.widget.plural
import java.time.LocalDate

private const val RETAKES_HELP =
    "С вопросами обратитесь к куратору, декану, руководителю направления или в учебный офис (каб. 320)."

/**
 * Лист пересдач колледжа: по преподавателям, без групп и предметов. Даты служба разбирает по дням,
 * а что преподаватель ведёт сейчас — берёт из расписания (docs/api.md, /v2/retakes). Как вкладка на
 * сайте. [retakes] null — грузится; [failed] — не загрузился.
 */
@Composable
internal fun RetakesScreen(
    retakes: RetakesDto?,
    failed: Boolean,
    today: LocalDate,
    onRetry: () -> Unit,
    /** Не загрузились, хотя сервер ответил, — иначе нет связи. */
    answered: Boolean = false,
    /** Преподаватель найден в расписании — нажатие на имя открывает его расписание. */
    onOpenTeacher: (String) -> Unit = {},
    /**
     * Список преподавателей: имя полностью — оттуда по id (в листе «Фамилия И.О.», инициалы
     * читаются хуже); нет в списке — как в листе.
     */
    teachers: List<GroupDto>? = null,
    unsupported: Boolean = false,
) {
    val fullNames = remember(teachers) { teachers.orEmpty().associate { it.id to it.name } }
    fun named(id: String?, written: String) = id?.let { fullNames[it] } ?: written
    fun nameOf(row: RetakeDto) = named(row.teacherId, row.teacher)
    if (retakes == null) {
        if (failed) {
            Explanation("Пересдачи не загрузились", failureText(answered, unsupported), onRetry = onRetry)
        } else {
            Loading("Загрузка пересдач…")
        }
        return
    }
    if (retakes.rows.isEmpty()) {
        Explanation("Пересдач нет", "Действующего графика пересдач в таблице колледжа нет.")
        return
    }

    var query by rememberSaveable { mutableStateOf("") }
    // Ищут того, у кого долг: если его долги принимает другой, найдётся и строка «долги принимает», и сам принимающий.
    val redirects = remember(retakes) {
        retakes.redirects.flatMap { r ->
            r.teachers.mapIndexed { i, name -> Moved(name, r.teacherIds.getOrNull(i), r.to, r.toId) }
        }
    }
    val q = query.trim()
    val (moved, rows) = remember(retakes, fullNames, q) {
        if (q.isEmpty()) return@remember emptyList<Moved>() to retakes.rows
        val matches = searchQuery(q)
        val transfers = redirects.filter { matches(it.name) || matches(named(it.id, it.name)) }
        val targets = transfers.map { it.to }.distinct().map(::searchQuery)
        transfers to retakes.rows.filter { row ->
            matches(row.teacher) || matches(nameOf(row)) || row.subjects.any(matches) || targets.any { it(row.teacher) }
        }
    }

    val list = rememberLazyListState()
    val showRows = list.showRowsAfterHeader()
    LazyColumn(
        state = list,
        modifier = preloadedList(list),
        contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp),
    ) {
        item(key = "заголовок") {
            Text(
                retakes.title ?: "Пересдачи",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(start = 4.dp, bottom = 8.dp),
            )
        }
        if (!showRows) return@LazyColumn
        item(key = "памятка") { Memo() }
        item(key = "поиск") {
            SearchField(query, { query = it }, "Фамилия или предмет")
        }
        if (rows.isEmpty() && moved.isEmpty()) {
            item(key = "пусто") {
                Text(
                    "Ничего не нашлось. $RETAKES_HELP",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(16.dp),
                )
            }
        } else {
            // Строка — свой элемент списка: одной карточкой семьдесят строк строились бы разом, и
            // вкладка открывалась бы с заминкой.
            val count = moved.size + rows.size
            moved.forEachIndexed { i, m ->
                item(key = "перенос:$i") { Piece(i, count) { RedirectRow(named(m.id, m.name), named(m.toId, m.to)) } }
            }
            rows.forEachIndexed { i, row ->
                item(key = "строка:$i") { Piece(moved.size + i, count) { RetakeRow(row, nameOf(row), today, onOpenTeacher) } }
            }
        }
        if (q.isEmpty()) {
            item(key = "конец") {
                ListEnd("Всё. " + plural(retakes.rows.size, "преподаватель", "преподавателя", "преподавателей") + ".")
            }
            if (redirects.isNotEmpty()) {
                item(key = "другие") {
                    Text(
                        "Долги принимает другой преподаватель",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(start = 8.dp, top = 10.dp, bottom = 4.dp),
                    )
                    Card {
                        redirects.forEachIndexed { i, m ->
                            if (i > 0) CardDivider()
                            RedirectRow(named(m.id, m.name), named(m.toId, m.to))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Memo() {
    Column(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.12f), RoundedCornerShape(14.dp))
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        listOf(
            "График составлен по преподавателям: найдите того, у кого долг, и приходите строго в указанное время.",
            "По прошедшим датам колледж договаривался с каждым отдельно.",
            RETAKES_HELP,
        ).forEach { Text(it, style = MaterialTheme.typography.bodyMedium) }
    }
}

@Composable
private fun Card(content: @Composable () -> Unit) =
    CardFrame(Modifier.fillMaxWidth()) { Column { content() } }

/** Кусок общей карточки: скруглён сверху у первой строки и снизу у последней. */
@Composable
private fun Piece(index: Int, count: Int, content: @Composable () -> Unit) {
    Column(
        Modifier.fillMaxWidth()
            .clipSection(first = index == 0, last = index == count - 1, radius = 12.dp)
            .background(MaterialTheme.colorScheme.surface),
    ) {
        if (index > 0) CardDivider()
        content()
    }
}

@Composable
private fun Line(label: String, text: String, muted: Boolean = false) {
    if (text.isBlank()) return
    val labelColor = MaterialTheme.colorScheme.onSurfaceVariant
    Text(
        buildAnnotatedString {
            if (label.isNotEmpty()) withStyle(SpanStyle(color = labelColor)) { append("$label ") }
            append(text)
        },
        style = MaterialTheme.typography.bodyMedium,
        color = if (muted) labelColor else MaterialTheme.colorScheme.onSurface,
        modifier = Modifier.padding(top = 2.dp),
    )
}

@Composable
private fun RetakeRow(row: RetakeDto, name: String, today: LocalDate, onOpenTeacher: (String) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
        // Нашёлся в расписании — имя цветом и ведёт к его парам, как на сайте.
        val id = row.teacherId
        Text(
            name,
            style = MaterialTheme.typography.bodyLarge,
            fontWeight = FontWeight.Medium,
            color = if (id != null) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
            modifier = if (id != null) {
                Modifier.clickable(onClickLabel = "Расписание преподавателя") { onOpenTeacher(id) }
            } else {
                Modifier
            },
        )
        if (row.slots.isEmpty()) {
            // Даты не разобрались — как в таблице.
            Line("Дата:", row.dates)
            Line("", assessmentTime(row.time))
        } else {
            row.slots.forEach { slot ->
                val from = runCatching { LocalDate.parse(slot.from) }.getOrNull()
                val to = runCatching { LocalDate.parse(slot.to) }.getOrNull()
                val past = to != null && to < today
                val day = if (from != null && to != null) formatDayRange(from, to) else slot.from
                val muted = MaterialTheme.colorScheme.onSurfaceVariant
                Text(
                    buildAnnotatedString {
                        withStyle(
                            SpanStyle(
                                fontWeight = FontWeight.Medium,
                                textDecoration = if (past) TextDecoration.LineThrough else null,
                            ),
                        ) { append(day) }
                        if (slot.time.isNotBlank()) {
                            withStyle(SpanStyle(textDecoration = if (past) TextDecoration.LineThrough else null)) {
                                append("  " + assessmentTime(slot.time))
                            }
                        }
                        if (past) withStyle(SpanStyle(color = muted)) { append("  прошло") }
                    },
                    style = MaterialTheme.typography.bodyMedium,
                    color = if (past) muted else MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.padding(top = 2.dp),
                )
            }
        }
        Line("Кабинет:", row.room)
        if (row.subjects.isNotEmpty()) Line("Ведёт сейчас:", row.subjects.take(3).joinToString("; "), muted = true)
    }
}

/** Строка второй таблицы: как написано в листе и id людей, если нашлись. */
private data class Moved(val name: String, val id: String?, val to: String, val toId: String?)

@Composable
private fun RedirectRow(name: String, to: String) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
        Text(name, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium)
        Line("Долги принимает", to)
    }
}

/**
 * Почему раздел не загрузился: сервер ответил ошибкой — дело не в интернете; сборку он не
 * обслуживает — повтор не поможет, нужна новая.
 */
internal fun failureText(answered: Boolean, unsupported: Boolean = false, what: String = "их") = when {
    unsupported -> "Нужно обновить приложение: сервер больше не отдаёт данные этой версии."
    answered -> "Сервер не смог $what отдать. Повторите позже."
    else -> "Нет связи с сервером. Проверьте интернет."
}
