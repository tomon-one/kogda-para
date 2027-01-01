package ru.whensclass.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.RoundRect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Outline
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import ru.whensclass.data.GroupDto

internal fun List<GroupDto>.search(query: String): List<GroupDto> {
    if (query.isBlank()) return this
    val matches = searchQuery(query)
    return filter { matches(it.name) }
}

/**
 * Поиск игнорирует регистр, пробелы, дефисы и косые черты, приравнивает «ё» к «е».
 * Так «исп924» находит «ИСП-924/1» без переключения клавиатуры.
 */
internal fun searchQuery(query: String): (String) -> Boolean {
    val wanted = searchKey(query)
    if (wanted.isEmpty()) return { true }
    // Набрано в английской раскладке: «bcg» — «исп». До searchKey: «;», «,» и «[» в раскладке — буквы.
    val swapped = searchKey(buildString {
        for (c in query.lowercase()) append(LAYOUT_TO.getOrElse(LAYOUT_FROM.indexOf(c)) { c })
    })
    // Латиницей: «alag» — «Алагян»; kh или h, ts или c — как кто привык.
    val latin = looseLatin(wanted).takeIf { text -> text.any { it in 'a'..'z' } }
    return { name ->
        val key = searchKey(name)
        wanted in key || swapped.isNotEmpty() && swapped in key ||
            latin != null && latin in looseLatin(buildString {
                for (c in key) append(TRANSLIT[c] ?: c.toString())
            })
    }
}

private const val LAYOUT_FROM = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
private const val LAYOUT_TO = "йцукенгшщзхъфывапролджэячсмитьбюё"

private val TRANSLIT = mapOf(
    'а' to "a", 'б' to "b", 'в' to "v", 'г' to "g", 'д' to "d", 'е' to "e", 'ж' to "zh", 'з' to "z",
    'и' to "i", 'й' to "y", 'к' to "k", 'л' to "l", 'м' to "m", 'н' to "n", 'о' to "o", 'п' to "p",
    'р' to "r", 'с' to "s", 'т' to "t", 'у' to "u", 'ф' to "f", 'х' to "h", 'ц' to "c", 'ч' to "ch",
    'ш' to "sh", 'щ' to "sch", 'ъ' to "", 'ы' to "y", 'ь' to "", 'э' to "e", 'ю' to "yu", 'я' to "ya",
)

/** Латиница без разночтений записи: обе стороны сравнения — через неё. */
private fun looseLatin(text: String): String = text
    .replace("shch", "sch").replace("kh", "h").replace("ts", "c").replace('j', 'y').replace('w', 'v')
    .replace("x", "ks").replace("ia", "ya").replace("iu", "yu")

private fun searchKey(text: String): String =
    text.lowercase().replace('ё', 'е').filter { it.isLetterOrDigit() }

/** Разделы по первой букве. Названия, начинающиеся с цифры, объединяем в «0–9». */
internal fun letterOf(name: String): String {
    val first = name.trimStart().firstOrNull() ?: return "#"
    return when {
        first.isDigit() -> "0–9"
        first.isLetter() -> first.uppercaseChar().toString().replace('Ё', 'Е')
        else -> "#"
    }
}

// Для прямого края выносим соответствующие углы за границу блока. Это дешевле обрезки по сложному контуру.
internal fun Modifier.clipSection(first: Boolean, last: Boolean, radius: Dp): Modifier =
    if (first || last) clip(SectionShape(first, last, radius)) else this

private data class SectionShape(val first: Boolean, val last: Boolean, val corner: Dp) : Shape {
    override fun createOutline(size: Size, layoutDirection: LayoutDirection, density: Density): Outline {
        val radius = minOf(with(density) { corner.toPx() }, size.minDimension / 2)
        val top = if (first) 0f else -radius
        val bottom = if (last) size.height else size.height + radius
        return Outline.Rounded(RoundRect(Rect(0f, top, size.width, bottom), CornerRadius(radius)))
    }
}

/** Разделы по первой букве сохраняют порядок записей с сервера. */
internal fun LazyListScope.lettered(list: List<GroupDto>, batch: Int = 4, row: @Composable (GroupDto, Modifier) -> Unit) {
    list.groupBy { letterOf(it.name) }.forEach { (letter, rows) ->
        item(key = "буква $letter", contentType = "letter") {
            Text(
                letter,
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.primary,
                modifier = Modifier.padding(start = 16.dp, top = 14.dp, bottom = 6.dp),
            )
        }
        // Несколько строк на один элемент LazyColumn, чтобы при открытии не создавать
        // отдельную композицию на каждое имя. Длинный раздел не строится целиком.
        items(
            count = (rows.size + batch - 1) / batch,
            key = { "строки $letter $it" },
            contentType = { "entries" },
        ) { block ->
            val start = block * batch
            val end = minOf(start + batch, rows.size)
            val divider = LocalDivider.current ?: MaterialTheme.colorScheme.divider
            val line = Modifier.fillMaxWidth().drawBehind {
                val y = size.height - 0.5.dp.toPx()
                drawLine(divider, Offset(16.dp.toPx(), y), Offset(size.width, y), 1.dp.toPx())
            }
            Column(
                Modifier.fillMaxWidth()
                    .clipSection(first = start == 0, last = end == rows.size, radius = 20.dp)
                    .background(MaterialTheme.colorScheme.surface),
            ) {
                for (index in start until end) {
                    val entry = rows[index]
                    key(entry.id) { row(entry, if (index == rows.lastIndex) Modifier.fillMaxWidth() else line) }
                }
            }
        }
    }
}

/** Переключатель роли ставим первой строкой списка, чтобы он оставался заметен. */
@Composable
internal fun RoleSwitchRow(text: String, onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 4.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(MaterialTheme.colorScheme.surface)
            .clickable(onClick = onClick)
            .heightIn(min = 48.dp)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text,
            style = MaterialTheme.typography.bodyLarge,
            fontWeight = FontWeight.Medium,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.weight(1f),
        )
        Text("›", style = MaterialTheme.typography.titleLarge, color = MaterialTheme.colorScheme.primary)
    }
}

/** При первой загрузке списка настройки ещё недоступны, поэтому показываем контакт и данные для отчёта здесь. */
@Composable
internal fun LoadFailed(what: String, loadDiagnostics: (suspend () -> String)?, onRetry: (() -> Unit)? = null) {
    val context = LocalContext.current
    Column(modifier = Modifier.padding(16.dp)) {
        Text(
            "$what не загрузился. Проверьте интернет или напишите автору в Telegram:",
            style = MaterialTheme.typography.bodyMedium,
        )
        Text(
            "@toomonn",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.primary,
            fontWeight = FontWeight.SemiBold,
            modifier = Modifier
                .clickable { openLink(context, "https://t.me/toomonn") }
                .padding(vertical = 4.dp),
        )
        // После восстановления связи список можно загрузить без перезапуска приложения.
        onRetry?.let { ActionButton(label = "Повторить", onClick = it, modifier = Modifier.fillMaxWidth()) }
        loadDiagnostics?.let { ReportLink(it) }
    }
}
