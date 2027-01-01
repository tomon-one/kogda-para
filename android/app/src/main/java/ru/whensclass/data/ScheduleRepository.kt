package ru.whensclass.data

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.NonCancellable
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import ru.whensclass.BuildConfig
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.notify.Notifications
import ru.whensclass.work.MidnightUpdater

class ScheduleRepository(
    internal val context: Context,
    internal val api: ScheduleApi,
    internal val store: ScheduleStore,
) {
    internal val examLock = Mutex()
    internal val examSchedule = kotlinx.coroutines.flow.MutableStateFlow<ExamsDto?>(null)
    internal var examsFetchedAt = 0L
    internal val json = Json { ignoreUnknownKeys = true }

    /**
     * FileProvider передаёт изображение из кэша приложения (res/xml/file_paths.xml).
     * У каждой группы и даты своё имя файла.
     */
    suspend fun dayImage(groupId: String, date: String): java.io.File = withContext(Dispatchers.IO) {
        val bytes = api.dayImage(groupId, date)
        val dir = java.io.File(context.cacheDir, "day-image").apply { mkdirs() }
        java.io.File(dir, "$groupId-$date.png").apply { writeBytes(bytes) }
    }

    /** Проверяем границы периода, поскольку в расписании может отсутствовать сам день, например воскресенье. */
    private fun coversToday(saved: ScheduleDto?): Boolean {
        if (saved == null) return false
        val today = ru.whensclass.widget.collegeToday().toString()
        return saved.days.any { it.date >= today } && saved.days.any { it.date <= today }
    }

    /** Уведомления об изменениях касаются только сегодняшних и завтрашних пар. */
    private suspend fun announceChanges(old: ScheduleDto?, fresh: ScheduleDto, adopted: Boolean = false) {
        if (!store.notifyChangesEnabled()) return
        val today = ru.whensclass.widget.collegeToday()
        val soon = setOf(today.toString(), today.plusDays(1).toString())
        // При переименовании на сервере продолжаем сравнивать расписания с разными id.
        val changes = ScheduleDiff.compare(old, fresh, sameSubject = adopted.takeIf { it })
            .filter { it.day in soon }
        if (changes.isEmpty()) return

        // Дополняем только ночную сводку или ещё видимое уведомление ([ScheduleStore.pendingChanges]).
        val held = store.changesHeld()
        val pending = if (held || Notifications.changesShown(context)) store.pendingChanges() else emptyList()
        val lines = mergeChanges(pending, changes.map { it.day to it.text }, today)
        store.putPendingChanges(lines)
        if (quietHours(ru.whensclass.widget.collegeNow())) {
            store.setChangesHeld(true)
            return
        }
        if (held) store.setChangesHeld(false)
        showChanges(lines)
    }

    /** По окончании [quietHours] отправляем накопленные изменения одним уведомлением. */
    private suspend fun releaseHeldChanges() {
        if (!store.changesHeld() || quietHours(ru.whensclass.widget.collegeNow())) return
        // Отмена корутины не должна прервать показ уведомления и сброс флага.
        withContext(NonCancellable) {
            if (store.notifyChangesEnabled()) {
                val lines = mergeChanges(store.pendingChanges(), emptyList(), ru.whensclass.widget.collegeToday())
                store.putPendingChanges(lines)
                if (lines.isNotEmpty()) showChanges(lines)
            }
            store.setChangesHeld(false)
        }
    }

    private fun showChanges(lines: List<Pair<String, String>>) {
        // Указываем дату, поскольку после полуночи «завтра» станет неверным. Уведомление действует до конца последнего дня.
        val text = lines.joinToString("\n") { (day, change) ->
            "${ru.whensclass.widget.formatDayDate(java.time.LocalDate.parse(day))}: $change"
        }
        val lastDay = lines.maxOf { java.time.LocalDate.parse(it.first) }
        val until = lastDay.plusDays(1).atStartOfDay(ru.whensclass.widget.COLLEGE_ZONE)
            .toInstant().toEpochMilli()
        Notifications.changes(context, "Расписание изменилось", text, until)
    }

    /**
     * Для недоступного сервера [countFrom] задаёт начало текущей серии неудач.
     * Длинный перерыв между проверками не засчитывается в длительность сбоя.
     */
    private suspend fun announceStale(status: String?, sinceIso: String?, countFrom: java.time.Instant? = null) {
        if (status == "ok" || sinceIso == null) {
            if (store.staleNotifiedFor() != null) {
                store.setStaleNotifiedFor(null)
                Notifications.serverBack(context)
            }
            return
        }
        if (!store.notifyServerEnabled()) return
        // Во время правки таблицы предупреждение о сбое не требуется.
        if (status == STATUS_EDITING) return
        if (store.staleNotifiedFor() == sinceIso) return
        val since = runCatching { java.time.Instant.parse(sinceIso) }.getOrNull() ?: return
        if (System.currentTimeMillis() - (countFrom ?: since).toEpochMilli() < STALE_NOTIFY_AFTER_MILLIS) return
        val silent = status == STATUS_UNREACHABLE
        val shown = Notifications.serverDown(
            context,
            if (silent) "Сервер расписания не отвечает" else "Сервер расписания не обновляется",
            "Сбой с ${ru.whensclass.widget.formatSinceMoment(sinceIso)}. " +
                "Приложение и виджеты показывают прежнее, пары могли поменяться. " +
                "Таблицу колледжа можно открыть из приложения.",
        )
        if (shown) store.setStaleNotifiedFor(sinceIso)
    }

    /** Отсутствие связи на телефоне не учитываем как сбой сервера. */
    private fun networkUp(): Boolean = runCatching {
        val manager = context.getSystemService(android.net.ConnectivityManager::class.java)
        manager.getNetworkCapabilities(manager.activeNetwork)
            ?.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true
    }.getOrDefault(false)

    /** Сведения для отчёта об ошибке — см. [collectDiagnostics]. */
    suspend fun diagnostics(): String =
        withContext(Dispatchers.IO) { collectDiagnostics(context, store) }

    /** Перерисовать виджеты по тому, что уже лежит на телефоне. */
    suspend fun redrawWidgets() = updateWidgets()

    internal suspend fun updateWidgets() {
        // После записи снимка ещё нужно обновить уведомления и будильники.
        ru.whensclass.bestEffort("Обновление виджетов") {
            ru.whensclass.widget.redrawWidgets(context)
        }
    }

    /** Запрашиваем дополнительные группы параллельно. При ошибке сохраняем прежний снимок группы. */
    private suspend fun fetchExtras(
        extras: List<ExtraGroup>, serverOk: Boolean, from: java.time.LocalDate,
    ): Extras = coroutineScope {
        val answers = extras.map { group ->
            async { group to runCatching { api.schedule(group.id, from = from, days = DAYS) } }
        }.awaitAll()
        val result = Extras()
        if (answers.isEmpty()) return@coroutineScope result
        val saved = store.currentExtraSchedules()
        for ((group, answer) in answers) {
            val schedule = answer.getOrElse { error ->
                if (error is CancellationException) throw error
                // Одного 404 недостаточно. Проверяем отсутствие группы через час при исправном сервере.
                val notFound = error is HttpFailure && error.code == 404 && serverOk
                if (notFound && store.noteExtraNotFound(group.id, System.currentTimeMillis())) {
                    result.gone += group
                } else if (!group.gone && !notFound) {
                    result.missed += group.name
                    if (saved[group.id] == null) result.fresh += group.name
                }
                continue
            }
            result.found += group.id
            result.schedules[group.id] = schedule
            // Новый id записываем после проверки выбора. До проверки он выглядел бы как смена группы.
            if (schedule.groupId != group.id) result.renamed[group.id] = schedule.groupId to schedule.groupName
        }
        result
    }

    /**
     * Сверяем gen каждой дополнительной группы с gen основной. Даже при наличии пар на сегодня
     * снимок может содержать уже отменённые занятия.
     */
    private suspend fun extrasMissing(groups: List<ExtraGroup>, from: String): Boolean {
        val asked = groups.filterNot { it.gone }
        if (asked.isEmpty()) return false
        val saved = store.currentExtraSchedules()
        val gen = store.generatedAt.first()
        // При сбое загрузки в понедельник мог сохраниться снимок прошлой недели с тем же gen.
        return asked.any { group ->
            val one = saved[group.id]
            one == null || one.generatedAt != gen || one.days.firstOrNull()?.date?.let { it < from } == true
        }
    }

    /** Записываем изменения дополнительных групп после сверки выбора. При ошибке запроса сохраняется прежний снимок. */
    private suspend fun writeExtras(extras: Extras) {
        extras.renamed.forEach { (old, new) -> store.adoptExtra(old, new.first, new.second) }
        store.clearExtrasNotFound(extras.found.map { extras.renamed[it]?.first ?: it }.toSet())
        // Сохраняем выбор на случай возвращения группы. Все пропавшие группы перечисляем вместе,
        // поскольку уведомления с одним id заменяют друг друга.
        extras.gone.forEach { store.markExtraGone(it.id) }
        // Если система не разрешила показ, повторим уведомление после выдачи разрешения.
        val untold = store.currentExtraGroups().filter { it.gone && !it.told }
        val newlyGone = untold.map { it.name }
        if (newlyGone.isNotEmpty() && store.notifyGroupsGoneEnabled()) {
            val one = newlyGone.size == 1
            val shown = Notifications.subgroupGone(
                context,
                if (one) "Группы ${newlyGone[0]} сейчас нет в таблице"
                else "Групп ${newlyGone.joinToString(", ")} сейчас нет в таблице",
                (if (one) "Её пары пока не показываются и вернутся сами, когда она появится. " +
                    "Если её переименовали — выберите заново в настройках."
                else "Их пары пока не показываются и вернутся сами, когда они появятся. " +
                    "Если их переименовали — выберите заново в настройках."),
            )
            if (shown) store.markExtrasTold(untold.map { it.id }.toSet())
        }
        if (extras.schedules.isEmpty()) return
        store.putExtraSchedules(extras.schedules.values)
    }

    /** Результаты обновления дополнительных групп. */
    private class Extras {
        val schedules = mutableMapOf<String, ScheduleDto>()
        /** Прежний id → новые id и имя. */
        val renamed = mutableMapOf<String, Pair<String, String>>()
        /** Группы, для которых нужно снять отметку о пропаже. */
        val found = mutableSetOf<String>()
        /** Группы, отсутствие которых подтвердилось при обновлении. */
        val gone = mutableListOf<ExtraGroup>()
        /** Названия групп, которые не удалось обновить. */
        val missed = mutableListOf<String>()
        /** Группы из [missed] без сохранённого расписания. */
        val fresh = mutableSetOf<String>()
    }

    /** Последовательное обновление защищает флаги и свежие данные от перезаписи запоздавшим ответом. */
    private val refreshLock = Mutex()
    // Проверка выбора и запись снимка выполняются под одной блокировкой.
    // Запросы к серверу остаются вне неё, чтобы не задерживать смену группы.
    internal val choiceLock = Mutex()

    /** Идёт ли сейчас обновление. */
    val refreshing: Boolean get() = refreshLock.isLocked

    @Volatile
    internal var lastRefresh = 0L
        private set

    /**
     * При обычной проверке сначала запрашиваем /v2/meta. Если снимок и календарь не изменились,
     * повторная загрузка расписания не нужна. При ошибке сохраняем прежние данные.
     */
    suspend fun refresh(
        force: Boolean = false,
        ifOlderThan: Long = Long.MAX_VALUE,
        widgetRequest: Long? = null,
    ): RefreshResult {
        val asked = System.currentTimeMillis()
        return refreshLock.withLock {
            // Звонок виджета и опрос открытого экрана могут совпасть.
            if (lastRefresh >= ifOlderThan) return@withLock RefreshResult.AlreadyFresh
            // Проверяем под блокировкой, когда экран уже записал результат. lastRefresh отмечает и неудачные попытки.
            if (!force && widgetRequest != null &&
                widgetCheckCovered(widgetRequest, store.widgetState().fetchedAt, System.currentTimeMillis())
            ) {
                return@withLock RefreshResult.AlreadyFresh
            }
            lastRefresh = System.currentTimeMillis()
            // Если параллельный запрос уже завершился сетевой ошибкой, повторно ждать таймаута не нужно.
            silentFailure?.takeIf { (at, _) -> at in asked..System.currentTimeMillis() }?.let { (_, result) -> return@withLock result }
            refreshOnce(force).also { result ->
                silentFailure = if (result is RefreshResult.Failed && result.error is java.io.IOException &&
                    result.error !is HttpFailure
                ) {
                    System.currentTimeMillis() to result
                } else {
                    null
                }
            }
        }
    }

    /** Время окончания и результат последней сетевой ошибки. Доступ под [refreshLock]. */
    private var silentFailure: Pair<Long, RefreshResult>? = null

    private suspend fun refreshOnce(force: Boolean): RefreshResult = withContext(Dispatchers.IO) {
        // До 0.1.4 снимок включал пары соседней подгруппы. Без миграции они выглядели бы отменёнными.
        store.migrateGroups()
        store.migrateFormat()
        store.forgetUnsupportedAfterUpdate()
        val asked = store.subject()
        val teacherMode = asked.teacher
        val subject = asked.id
        val extraGroups = if (teacherMode) emptyList() else store.currentExtraGroups().filter { it.id in asked.extras }
        if (subject == null) return@withContext RefreshResult.NoGroup
        releaseHeldChanges()
        // Фиксируем начало недели на весь запрос, чтобы при переходе через полночь метка совпала с данными.
        val from = weekStart()
        try {
            // Даже при прежнем gen виджету нужны данные за сегодня.
            val outdated = !coversToday(store.currentSchedule()) ||
                // После смены недели нужен снимок с новой начальной датой.
                store.windowFrom() != windowMark(from) ||
                // При неполном наборе дополнительных групп повторяем запрос.
                extrasMissing(extraGroups, from.toString())
            // При холодном старте или ручном обновлении получаем состояние вместе с парами.
            val homeAnswer = runCatching {
                if (outdated || force) api.home(subject, teacherMode, from, DAYS) else null
            }
            val home = homeAnswer.getOrNull()
            val metaAnswer = if (homeAnswer.isFailure || home != null) homeAnswer.map { it?.meta }
                else runCatching { api.meta() }
            val meta = metaAnswer.getOrNull()
            // 429 — сервер занят (лимит nginx на адрес оператора), это не «не отвечает».
            val busy = (metaAnswer.exceptionOrNull() as? HttpFailure)?.code == 429
            val tooOld = (metaAnswer.exceptionOrNull() as? HttpFailure)?.code == 426 ||
                (meta?.minBuild ?: 0) > appBuild(BuildConfig.VERSION_CODE, BuildConfig.CHANNEL)
            if (tooOld) {
                markUnsupported(meta?.sourceUrl)
                return@withContext RefreshResult.Failed(HttpFailure(426, "/v2/meta"))
            }
            if (meta != null) {
                store.clearUnreachable()
                store.putServerState(meta.health, meta.sourceUrl, meta.since, meta.checked)
                store.putNotice(meta.notice)
                announceStale(meta.health, meta.since)
            } else if (!busy && networkUp()) {
                val now = java.time.Instant.now()
                val down = store.noteUnreachable(now)
                if (now.toEpochMilli() - down.run.toEpochMilli() >= UNREACHABLE_BROKEN_AFTER_MILLIS) {
                    store.putServerState(STATUS_UNREACHABLE, null, down.since.toString())
                    announceStale(STATUS_UNREACHABLE, down.since.toString(), countFrom = down.run)
                }
            }
            // При перегрузке запросы других групп попадут под тот же лимит.
            if (busy) return@withContext RefreshResult.Failed(metaAnswer.exceptionOrNull()!!)
            // После сетевой ошибки запроса метаданных нет смысла повторно ждать таймаута.
            metaAnswer.exceptionOrNull()?.takeIf { it is java.io.IOException && it !is HttpFailure }?.let { throw it }
            if (!force && !outdated && meta != null) {
                if (meta.generatedAt == store.generatedAt.first() && meta.calendar == store.scheduleCalendar()) {
                    // Обновляем время проверки на экране даже при неизменном расписании.
                    store.touchChecked()
                    updateWidgets()
                    return@withContext RefreshResult.AlreadyFresh
                }
            }
            coroutineScope {
                // Запускаем запросы параллельно, чтобы не задерживать сохранение основного расписания.
                val extrasAsked = async { fetchExtras(extraGroups, serverOk = meta?.health == "ok", from = from) }
                val fresh = try {
                    if (home != null) {
                        home.schedule
                    } else if (teacherMode) {
                        api.teacher(subject, from = from, days = DAYS)
                    } else {
                        api.schedule(subject, from = from, days = DAYS)
                    }
                } catch (error: HttpFailure) {
                    extrasAsked.cancel()
                    // Подтверждаем отсутствие группы только при повторном 404 и исправном сервере ([ScheduleStore.gone]).
                    if (error.code == 404 && meta?.health == "ok") {
                        val confirmed = choiceLock.withLock {
                            writeIfStillAsked(asked.own(), { store.subject().own() }) {
                                store.noteNotFound(System.currentTimeMillis())
                            }
                        } ?: return@coroutineScope RefreshResult.AlreadyFresh
                        if (confirmed) {
                            updateWidgets()
                            // Сразу отменяем будильники для исчезнувшей группы.
                            LessonAlarms.reschedule(context)
                            return@coroutineScope RefreshResult.Gone
                        }
                    }
                    throw error
                }
                // Успешная загрузка расписания подтверждает доступность сервера даже без /v2/meta.
                store.clearUnreachable()
                if (store.forgetUnreachable()) announceStale("ok", null)
                val extras = extrasAsked.await()

                // writeIfStillAsked проверяет основную группу под блокировкой. Дополнительные группы обрабатывает writeExtras.
                choiceLock.withLock { writeIfStillAsked(asked.own(), { store.subject().own() }) {
                    val previous = store.currentSchedule()
                    // При временном переходе на старый снимок резерва получили бы два ложных уведомления.
                    if (fresh.isRollback(previous, meta)) {
                        updateWidgets()
                        return@writeIfStillAsked RefreshResult.AlreadyFresh
                    }
                    store.clearNotFound()
                    // После переименования сервер может вернуть новый id в ответ на запрос по прежнему.
                    val adopted = fresh.groupId != subject
                    if (adopted) {
                        if (teacherMode) store.adoptTeacher(fresh.groupId, fresh.groupName)
                        else store.adoptGroup(fresh.groupId, fresh.groupName)
                    }
                    writeExtras(extras)

                    // В старых снимках без метки периода неполные данные могут вызвать ложное сообщение о новой паре.
                    val comparable = store.windowFrom() != null
                    // После записи снимка повторное сравнение уже не обнаружит изменения.
                    // Завершаем отправку уведомлений и перенос будильников даже при отмене корутины.
                    withContext(NonCancellable) {
                        store.putSchedule(
                            fresh, windowFrom = windowMark(from),
                            calendar = meta?.calendar?.takeIf { extras.missed.isEmpty() },
                        )
                        updateWidgets()
                        // Уведомляем только об изменениях в основной группе.
                        if (comparable) announceChanges(previous, fresh, adopted)
                        LessonAlarms.reschedule(context)
                        // После первой загрузки становится известно время звонков для обновления виджетов.
                        MidnightUpdater.schedule(context)
                    }
                    // К моменту ответа пользователь мог удалить группу из списка.
                    val chosen = store.currentExtraGroups().map { it.name }.toSet()
                    val missed = extras.missed.filter { it in chosen }
                    if (missed.isEmpty()) RefreshResult.Updated
                    else RefreshResult.Partial(missed, extras.fresh.filter { it in chosen }.toSet())
                } } ?: RefreshResult.AlreadyFresh
            }
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            // Виджеты должны показать состояние сервера сразу, не дожидаясь следующего звонка.
            withContext(NonCancellable) { updateWidgets() }
            RefreshResult.Failed(error)
        }
    }
}

/** Ответ /v2/rooms: `missing` — дня в таблице нет, а не сбой связи. */
data class RoomsAnswer(val body: RoomsDto?, val missing: Boolean = false, val answered: Boolean = false)

/** При ошибке загрузки body равен null. Если сервер ответил, в code хранится код HTTP. */
data class ScheduleAnswer(val body: ScheduleDto?, val code: Int? = null)

data class RetakesAnswer(val body: RetakesDto?, val answered: Boolean = false)
