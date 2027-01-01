package ru.whensclass.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.ui.Alignment
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.ScheduleStore
import ru.whensclass.data.sheetLink
import ru.whensclass.widget.formatDurationLong
import ru.whensclass.widget.formatSince
import ru.whensclass.widget.plural

/**
 * При сбое обновления объясняем, почему данные устарели, и даём ссылку на таблицу колледжа.
 * Задаём цвета явно, поскольку errorContainer по умолчанию не соответствует теме.
 */
@Composable
internal fun ServerBroken(
    sourceUrl: String?,
    since: String?,
    unreachable: Boolean = false,
    /** Во время правки таблицы показываем статус ожидания. */
    editing: Boolean = false,
) {
    val context = LocalContext.current
    // Длительность сбоя обновляется независимо от расписания звонков.
    var now by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(java.time.Instant.now()) }
    androidx.compose.runtime.LaunchedEffect(Unit) {
        while (true) {
            kotlinx.coroutines.delay(60_000)
            now = java.time.Instant.now()
        }
    }
    CardFrame(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
            // Если сервер недоступен, состояние самой таблицы неизвестно.
            Text(
                when {
                    unreachable -> "Сервер расписания не отвечает"
                    editing -> "Колледж правит таблицу"
                    else -> "Сбой на сервере"
                },
                style = MaterialTheme.typography.bodyLarge,
                fontWeight = FontWeight.SemiBold,
                color = if (editing) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.error,
            )
            Text(
                // Что на экране прежнее, говорит строка со временем сбоя ниже.
                when {
                    unreachable -> "Телефон не достучался до сервера. "
                    editing -> "Расписание обновится само, когда правка закончится. "
                    else -> "Не удалось прочитать таблицу. "
                } + "Пары могли поменяться.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            // Длительность сбоя и время последней проверки могут сильно отличаться.
            since?.let {
                Text(
                    // Отображаем начало сбоя. Последняя успешная проверка не обязательно совпадает с правкой таблицы.
                    if (editing) {
                        "С ${formatSince(it, now)}. " +
                            "На экране — таблица, какой она была до правки."
                    } else {
                        "Сбой с ${formatSince(it, now)}. " +
                            "На экране — таблица, какой она была до сбоя."
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = if (editing) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }
            sourceUrl?.let { url ->
                ActionButton(
                    label = "Открыть таблицу колледжа",
                    onClick = { openLink(context, url) },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }
}

/** При HTTP 426 или слишком низком номере сборки по `min` из /v2/meta ведём к обновлению в настройках. */
@Composable
internal fun Unsupported(
    onUpdate: () -> Unit,
    text: String = "Сервер больше не поддерживает эту версию, расписание не обновляется. " +
        "На экране — то, что пришло раньше.",
) {
    CardFrame(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
            Text(
                "Нужно обновить приложение",
                style = MaterialTheme.typography.bodyLarge,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.error,
            )
            Text(
                text,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            ActionButton(label = "Обновить", onClick = onUpdate, modifier = Modifier.fillMaxWidth())
        }
    }
}

/** После выбора расписания один раз предлагаем канал новостей. Оба действия скрывают предложение навсегда. */
@Composable
internal fun ChannelNotice(onDone: () -> Unit) {
    val context = LocalContext.current
    CardFrame(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
        Column(modifier = Modifier.padding(start = 14.dp, end = 4.dp, top = 4.dp, bottom = 10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Канал новостей",
                    style = MaterialTheme.typography.bodyLarge,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.weight(1f),
                )
                IconButton(onClick = onDone) {
                    Icon(Icons.Default.Close, contentDescription = "Закрыть")
                }
            }
            Text(
                "У «Когда пара?» есть канал в Telegram: обновления, сбои и их починка.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(end = 10.dp),
            )
            ActionButton(
                label = "Открыть канал",
                onClick = {
                    openLink(context, CHANNEL_URL)
                    onDone()
                },
                modifier = Modifier.fillMaxWidth().padding(end = 10.dp),
            )
        }
    }
}

internal const val CHANNEL_URL = "https://t.me/kogda_para_news"
internal const val VK_URL = "https://vk.com/kogda_para_nsk"

/** Если исправный сервер подтвердил отсутствие группы, предлагаем выбрать её заново. */
@Composable
internal fun Gone(groupName: String, teacherMode: Boolean, onRepick: () -> Unit, shown: Boolean = true) {
    CardFrame(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
            Text(
                if (teacherMode) "Вас больше нет в таблице" else "Группы больше нет в таблице",
                style = MaterialTheme.typography.bodyLarge,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.error,
            )
            Text(
                // У преподавателя расписание может исчезнуть из-за смены написания имени или длительного отсутствия в таблице.
                (if (teacherMode) "Имя «$groupName» в таблице записали иначе или убрали. "
                 else "Группу «$groupName» переименовали, разделили или убрали. ") +
                    // При отсутствии снимка не упоминаем прежнее расписание.
                    if (shown) "На экране — последнее, что было." else "Выберите заново.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            ActionButton(label = "Выбрать заново", onClick = onRepick, modifier = Modifier.fillMaxWidth())
        }
    }
}

/** Оценка времени открытия таблицы колледжа в секундах. */
private const val SHEET_SECONDS = 8

/** Счётчик открытий доступен по долгому нажатию на название группы. */
@Composable
internal fun TallyDialog(loadTally: suspend () -> ScheduleStore.Tally, onDismiss: () -> Unit) {
    var tally by remember { mutableStateOf<ScheduleStore.Tally?>(null) }
    LaunchedEffect(Unit) { tally = loadTally() }
    // Открываем диалог после чтения счётчика, чтобы не показывать нули во время загрузки.
    val counted = tally ?: return

    val total = counted.opens
    val seconds = total * SHEET_SECONDS
    val spent = if (seconds < 60) {
        plural(seconds.toInt(), "секунду", "секунды", "секунд")
    } else {
        formatDurationLong((seconds / 60).toInt())
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Таблицу вы не открывали") },
        text = {
            Column {
                Text(
                    plural(total.toInt(), "раз", "раза", "раз"),
                    style = MaterialTheme.typography.headlineMedium,
                    fontWeight = FontWeight.Bold,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "Столько раз вместо неё ответило приложение.",
                    style = MaterialTheme.typography.bodyMedium,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "Она грузится $SHEET_SECONDS секунд. Считайте, что $spent " +
                        "вы потратили на что-то другое.",
                    style = MaterialTheme.typography.bodyMedium,
                )
                if (counted.since > 0L) {
                    Spacer(Modifier.height(8.dp))
                    val day = Instant.ofEpochMilli(counted.since)
                        .atZone(ZoneId.systemDefault())
                        .toLocalDate()
                    Text(
                        "Счёт идёт ${tallySince(day, ru.whensclass.widget.collegeToday())}.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Ладно") } },
    )
}

/** «с 23 сентября», «с сегодняшнего дня»: после «с» — родительный падеж. */
internal fun tallySince(day: LocalDate, today: LocalDate): String = when (day) {
    today -> "с сегодняшнего дня"
    today.minusDays(1) -> "со вчерашнего дня"
    else -> "с " + day.format(java.time.format.DateTimeFormatter.ofPattern("d MMMM", java.util.Locale.forLanguageTag("ru")))
}


/**
 * Возвращает true, если вместо расписания показано пояснение. Пока идёт [loading],
 * отсутствие данных ещё не говорит об ошибке сети.
 */
@Composable
internal fun explainMissing(
    schedule: ScheduleDto?,
    today: java.time.LocalDate,
    sourceUrl: String?,
    loading: Boolean = false,
    /** Плашки над объяснением (низкий экран, см. [Explanation]). */
    header: (@Composable () -> Unit)? = null,
): Boolean {
    if (schedule == null && loading) {
        Explanation(
            title = "Расписание загружается",
            text = "Обычно это несколько секунд.",
            busy = true,
            header = header,
        )
        return true
    }
    if (schedule == null) {
        Explanation(
            title = "Расписание ещё не загружено",
            text = "Проверьте интернет и нажмите ⟳ вверху. Не помогает — напишите автору в Telegram: @toomonn.",
            header = header,
        )
        return true
    }
    if (schedule.days.isEmpty()) {
        // Сервер ответил, но дней нет: так бывает в воскресенье, когда следующий лист не выложен.
        Explanation(
            title = "На эти дни расписания нет",
            text = "Колледж их ещё не выложил — или расписание застряло на сервере. " +
                "Проверить можно в таблице колледжа.",
            sourceUrl = sheetLink(schedule, today, sourceUrl),
            header = header,
        )
        return true
    }
    return false
}

/** Рамка карточек и плашек — одна на все экраны, чтобы они не расходились ни на пиксель. */
@Composable
internal fun CardFrame(modifier: Modifier = Modifier, content: @Composable () -> Unit) = Surface(
    shape = RoundedCornerShape(20.dp),
    color = MaterialTheme.colorScheme.surface,
    border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f)),
    modifier = modifier,
    content = content,
)

/** Черта между строками внутри [CardFrame]. */
@Composable
internal fun CardDivider() =
    androidx.compose.material3.HorizontalDivider(color = LocalDivider.current ?: MaterialTheme.colorScheme.divider)
