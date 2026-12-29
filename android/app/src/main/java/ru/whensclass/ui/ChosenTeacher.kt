package ru.whensclass.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.foundation.gestures.draggable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import ru.whensclass.data.GroupDto
import ru.whensclass.data.ScheduleDto

@Composable
internal fun ChosenTeacher(
    teacher: GroupDto,
    schedule: ScheduleDto?,
    loading: Boolean,
    reloadFailed: Boolean,
    failedCode: Int?,
    unsupported: Boolean,
    teacherList: Boolean,
    plates: (@Composable () -> Unit)?,
    now: java.time.LocalDateTime,
    subjects: ru.whensclass.data.SubjectNames,
    compact: Boolean? = null,
    onBack: () -> Unit,
) {
    val today = now.toLocalDate()
    // Палец на строке с именем листает список, как с полоски: в альбомной строка и полоска — почти
    // весь экран над парами.
    val dragSink = remember { mutableStateOf<((Float) -> Unit)?>(null) }
    Column(modifier = Modifier.fillMaxSize()) {
        if (schedule == null || schedule.days.isEmpty()) plates?.invoke()
        Row(
            modifier = Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp)
                .draggable(
                    androidx.compose.foundation.gestures.rememberDraggableState { dragSink.value?.invoke(it) },
                    androidx.compose.foundation.gestures.Orientation.Vertical,
                ),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                // Открыт из «Пересдач», а списка преподавателей ещё нет — имя из ответа, как на сайте.
                teacher.name.ifEmpty { schedule?.groupName.orEmpty() },
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = onBack) { Text("К списку", maxLines = 1, softWrap = false) }
        }

        if (reloadFailed && schedule != null) {
            Text(
                "Не обновилось — на экране прежнее.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 4.dp),
            )
        }
        when {
            // Обновление открытого — без крутилки на месте пар: прокрутка и прочитанное остаются, пока не пришло новое.
            loading && schedule == null -> Centered { CircularProgressIndicator() }
            schedule == null -> Centered {
                Text(
                    when {
                        // Сервер ответил: такого нет — ссылка или имя устарели.
                        failedCode == 404 && teacherList ->
                            "Такого преподавателя нет в таблице. Найдите его в списке."
                        failedCode == 404 -> "Такой группы нет в таблице. Найдите её в списке."
                        unsupported || failedCode != null ->
                            "Расписание не загрузилось. " + failureText(true, unsupported, "его")
                        else -> "Расписание не загрузилось. Проверьте интернет и нажмите ⟳ вверху."
                    },
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
            // Дней нет — не пустой экран, а объяснение с выходом к таблице, как у своего расписания.
            else -> if (!explainMissing(schedule, today, null)) {
                Column(modifier = Modifier.fillMaxSize()) {
                    // «Сейчас» — над днями: искать сегодняшний день не надо. Только у преподавателя
                    // из списка: открытый из «Пересдач» — не тот, о ком спрашивают.
                    if (teacherList) teacherNow(schedule, now)?.let { TeacherNowCard(it) }
                    ScheduleDays(
                        modifier = Modifier.weight(1f),
                        schedule = schedule,
                        today = today,
                        weekStrip = true,
                        header = plates,
                        dragSink = dragSink,
                        subjects = subjects,
                        compact = compact,
                    )
                }
            }
        }
    }
}

/** Что у преподавателя сейчас — строкой по расписанию и честной подписью под ней. */
@Composable
private fun TeacherNowCard(line: String) {
    CardFrame(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 12.dp, end = 12.dp, top = 4.dp, bottom = 8.dp),
    ) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
            Text(line, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
            Text(
                "Расписание не показывает, на месте ли преподаватель.",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
