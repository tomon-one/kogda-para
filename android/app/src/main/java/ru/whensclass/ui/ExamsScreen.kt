package ru.whensclass.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import ru.whensclass.data.ExamDayDto
import ru.whensclass.data.ExamsDto
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

private val examDate = DateTimeFormatter.ofPattern("d MMMM, EEEE", Locale.forLanguageTag("ru"))

internal fun filterExams(rows: List<ExamDayDto>, query: String, ownName: String, recipient: String): List<ExamDayDto> {
    val q = query.trim()
    if (q.isEmpty()) return rows
    val own = q.equals(ownName, ignoreCase = true)
    // У номера группы нет регистра. Отсеиваем строки без него до посимвольного сравнения.
    val number = q.dropWhile { !it.isDigit() }.takeWhile { it.isDigit() }
    fun matches(text: String) = (number.isEmpty() || number in text) && text.contains(q, ignoreCase = true)
    return rows.mapNotNull { day ->
        if (matches(day.group)) return@mapNotNull day
        val events = day.events.filter { e ->
            (own && recipient in e.audience) || matches(e.title) || e.details.any { matches(it) }
        }
        when {
            events.isEmpty() -> null
            events.size == day.events.size -> day
            else -> day.copy(events = events)
        }
    }
}

@Composable
internal fun ExamsScreen(ownName: String, recipient: String, published: ExamsDto?, load: suspend () -> ExamsDto?) {
    var attempt by remember { mutableIntStateOf(0) }
    var data by remember { mutableStateOf<ExamsDto?>(null) }
    var failed by remember { mutableStateOf(false) }
    if (LocalTabActive.current.value) LaunchedEffect(attempt) {
        failed = false
        data = load()
        failed = data == null
    }
    val rows = (published ?: data)?.rows
    if (rows == null) {
        if (failed) Explanation("Экзамены не загрузились", "Проверьте соединение и повторите попытку.", onRetry = { attempt++ })
        else Loading("Загрузка экзаменов…")
        return
    }
    if (rows.isEmpty()) {
        Explanation("Графика пока нет", "Действующего графика экзаменов в таблице колледжа нет.")
        return
    }
    // Пустой запрос открывает весь список. До первого ввода достаточно показать свой фильтр без редактора.
    var entered by rememberSaveable(ownName) { mutableStateOf<String?>(null) }
    val query = entered ?: ownName
    val list = rememberLazyListState()
    val filtered = if (!list.showRowsAfterHeader()) null else remember(query, rows, recipient, ownName) {
        filterExams(rows, query, ownName, recipient)
    }
    LazyColumn(
        state = list,
        modifier = preloadedList(list),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item {
            SearchField(query, { entered = it }, "Группа, преподаватель или предмет", prefilled = entered == null)
        }
        if (filtered == null) return@LazyColumn
        if (filtered.isEmpty()) item { Text("По этому запросу записей нет. Измените или очистите поиск.") }
        items(filtered, key = { it.date + ":" + it.group }) { day ->
            Surface(shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surfaceContainer) {
                Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp)) {
                    Text(LocalDate.parse(day.date).format(examDate), style = MaterialTheme.typography.titleMedium)
                    if (!day.group.equals(query.trim(), true)) {
                        Text(day.group, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                    }
                    day.events.forEach { event ->
                        HorizontalDivider(Modifier.padding(vertical = 8.dp), color = MaterialTheme.colorScheme.outlineVariant)
                        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Text(assessmentTime(event.time).ifBlank { "Время не указано" },
                                style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                            Text(event.caption(event.title).replaceFirstChar { it.titlecase() }, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
                            event.links.forEach { OnlineLink(it, compact = true) }
                            (event.details + event.place).map(event::caption).filter { it.isNotBlank() }.forEach {
                                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                }
            }
        }
    }
}
