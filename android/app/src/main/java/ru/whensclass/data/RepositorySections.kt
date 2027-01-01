package ru.whensclass.data

import androidx.datastore.preferences.core.edit
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext

// Дополнительные разделы расписания и обработка неподдерживаемой версии приложения (HTTP 426).

internal suspend fun ScheduleRepository.markUnsupported(sourceUrl: String? = null) {
    val first = store.serverStatus.first() != STATUS_UNSUPPORTED
    store.clearUnreachable()
    store.putServerState(STATUS_UNSUPPORTED, sourceUrl, null)
    updateWidgets()
    if (first) {
        ru.whensclass.notify.Notifications.newVersion(
            context,
            "Нужно обновить приложение",
            "Сервер больше не поддерживает эту версию, расписание не обновляется. " +
                "Нажмите, чтобы установить новую.",
        )
    }
}

internal suspend fun <T> ScheduleRepository.loadList(load: () -> T): T? {
    val answer = runCatching(load)
    if ((answer.exceptionOrNull() as? HttpFailure)?.code == 426) markUnsupported()
    return answer.getOrNull()
}

/** Для дня без расписания (HTTP 404) в пустом ответе установлен флаг missing. */
internal suspend fun ScheduleRepository.rooms(date: String?): RoomsAnswer = withContext(Dispatchers.IO) {
    val answer = runCatching { api.rooms(date) }
    val code = (answer.exceptionOrNull() as? HttpFailure)?.code
    if (code == 426) markUnsupported()
    RoomsAnswer(answer.getOrNull(), missing = code == 404, answered = code != null)
}

internal suspend fun ScheduleRepository.exams(): ExamsDto? = withContext(Dispatchers.IO) {
    examLock.withLock {
        val now = android.os.SystemClock.elapsedRealtime()
        val cached = examSchedule.value
        val data = if (cached != null && now - examsFetchedAt < 30 * 60_000L) cached else {
            loadList { api.exams() }?.also { examSchedule.value = it; examsFetchedAt = now }
                ?: return@withLock cached
        }
        val clock = ru.whensclass.widget.collegeNow()
        val today = clock.toLocalDate().toString()
        choiceLock.withLock {
            var notices = emptyList<String>()
            store.context.dataStore.edit { prefs ->
                if (prefs[KEY_NOTIFY_CHANGES] == "0") return@edit
                val teacher = prefs[KEY_ROLE] == "teacher"
                val id = prefs[if (teacher) KEY_TEACHER_ID else KEY_GROUP_ID] ?: return@edit
                val recipient = (if (teacher) "teacher:" else "group:") + id
                val previous = prefs[KEY_EXAM_LINKS]
                if (previous != null && quietHours(clock)) return@edit
                val links = mutableMapOf<String, String>()
                for (row in data.rows.filter { it.date >= today }) {
                    for (event in row.events.filter { recipient in it.audience }) {
                        for (url in event.links) {
                            val key = json.encodeToString(listOf(row.date, row.group, event.caption(event.title), url))
                            val date = ru.whensclass.widget.formatDayDate(java.time.LocalDate.parse(row.date))
                            links[key] = "$date ${event.time} · ${event.caption(event.title)}"
                        }
                    }
                }
                if (previous != null) notices = links.filterKeys { it !in previous }.values.distinct()
                prefs[KEY_EXAM_LINKS] = links.keys.toSet()
            }
            if (notices.isNotEmpty()) ru.whensclass.notify.Notifications.examLinks(context, notices.joinToString("\n"))
        }
        data
    }
}

/** При пустом ответе `answered` отличает ошибку HTTP от отсутствия ответа. */
internal suspend fun ScheduleRepository.retakes(): RetakesAnswer = withContext(Dispatchers.IO) {
    val answer = runCatching { api.retakes() }
    val code = (answer.exceptionOrNull() as? HttpFailure)?.code
    if (code == 426) markUnsupported()
    RetakesAnswer(answer.getOrNull(), answered = code != null)
}

/** Расписание преподавателя — берём по запросу, на телефоне не храним. */
internal suspend fun ScheduleRepository.teacherSchedule(teacherId: String): ScheduleAnswer = withContext(Dispatchers.IO) {
    loadOpened { api.teacher(teacherId, from = weekStart(), days = DAYS) }
}

/** Код HTTP нужен, чтобы не предлагать проверку сети при ошибке сервера. */
internal suspend fun ScheduleRepository.loadOpened(load: () -> ScheduleDto): ScheduleAnswer {
    val answer = runCatching(load)
    val code = (answer.exceptionOrNull() as? HttpFailure)?.code
    if (code == 426) markUnsupported()
    return ScheduleAnswer(answer.getOrNull(), code)
}

/** Расписание группы — для просмотра чужого, без смены роли. */
internal suspend fun ScheduleRepository.groupSchedule(groupId: String): ScheduleAnswer = withContext(Dispatchers.IO) {
    loadOpened { api.schedule(groupId, from = weekStart(), days = DAYS) }
}
