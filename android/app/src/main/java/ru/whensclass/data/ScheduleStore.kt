package ru.whensclass.data

import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.Dispatchers
import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.MutablePreferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import ru.whensclass.BuildConfig

// Испорченный файл настроек — начать с пустого: иначе каждый старт падает на CorruptionException.
internal val Context.dataStore: DataStore<Preferences> by preferencesDataStore(
    "whensclass",
    corruptionHandler = androidx.datastore.core.handlers.ReplaceFileCorruptionHandler {
        androidx.datastore.preferences.core.emptyPreferences()
    },
)

/** За сколько минут напоминать о паре, пока человек не выбрал своё время. */
const val DEFAULT_NOTIFY_BEFORE = 20

/** Выключатель, отделённый от «изменений»; пока его не трогали, повторяет «изменения». */
internal fun notifyFlag(own: String?, changes: String?): Boolean =
    own?.let { it != "0" } ?: (changes != "0")

/**
 * Всё, что приложение помнит между запусками: выбранная группа и последний ответ сервера.
 * Виджет рисуется только отсюда, не из сети.
 */
class ScheduleStore(internal val context: Context) {
    internal val json = Json { ignoreUnknownKeys = true }

    internal val readSchedule = SnapshotCache { body ->
        body?.let { runCatching { json.decodeFromString<ScheduleDto>(it) }.getOrNull() }
    }
    internal val decodeExtraSchedules = SnapshotCache(::parseExtraSchedules)
    internal val screen = context.dataStore.data.map(::screenState).distinctUntilChanged().flowOn(Dispatchers.Default)

    internal suspend fun currentSchedule() = readSchedule(context.dataStore.data.first()[KEY_SCHEDULE])
    internal suspend fun currentExtraSchedules() = decodeExtraSchedules(context.dataStore.data.first()[KEY_EXTRA_SCHEDULES])

    val groupsJson: Flow<String?> = context.dataStore.data.map { it[KEY_GROUPS] }
    val generatedAt: Flow<String?> = context.dataStore.data.map { it[KEY_GENERATED_AT] }

    /**
     * Что сервер сказал о себе в последний раз: `ok`, `stale` или `empty`.
     * Может устареть: сервер мог починиться, пока телефон был вне сети.
     */
    val serverStatus: Flow<String> = context.dataStore.data.map { it[KEY_SERVER_STATUS] ?: "ok" }

    /** Сервер отказал прежней сборке (426), а приложение обновили: отказ к нынешней не относится. */
    suspend fun forgetUnsupportedAfterUpdate() {
        context.dataStore.edit {
            if (it[KEY_SERVER_STATUS] != STATUS_UNSUPPORTED) return@edit
            if (it[KEY_UNSUPPORTED_BUILD] == BuildConfig.VERSION_CODE.toString()) return@edit
            it[KEY_SERVER_STATUS] = "ok"
            it.remove(KEY_SERVER_SINCE)
            it.remove(KEY_UNSUPPORTED_BUILD)
        }
    }

    data class Unreachable(val since: java.time.Instant, val run: java.time.Instant)

    suspend fun notifyBeforeMinutes(): Int = context.dataStore.data.first().let {
        if (it.notifyOn) it.reminderMinutes else 0
    }

    suspend fun setNotifyBefore(minutes: Int) {
        context.dataStore.edit {
            it[KEY_NOTIFY_BEFORE] = minutes.toString()
            it[KEY_NOTIFY_ON] = "1"
        }
    }

    suspend fun setNotifyEnabled(enabled: Boolean) {
        context.dataStore.edit { it[KEY_NOTIFY_ON] = if (enabled) "1" else "0" }
    }

    /** Вечерняя сводка: минута дня по часам колледжа; 0 — выключена. */
    suspend fun digestMinutes(): Int = context.dataStore.data.first().digestMinutes

    suspend fun setDigestMinutes(minutes: Int) {
        context.dataStore.edit {
            it[KEY_DIGEST] = minutes.toString()
            // Выключение помнит выбранный вечер: включив снова, человек ждёт своё время.
            if (minutes > 0) it[KEY_DIGEST_LAST] = minutes.toString()
        }
    }

    /** Когда приходила сводка, пока её не выключили; по умолчанию 20:00. */
    suspend fun digestLast(): Int = context.dataStore.data.first()[KEY_DIGEST_LAST]
        ?.toIntOrNull()?.takeIf { it > 0 } ?: ru.whensclass.notify.Digest.DEFAULT

    /** Закреплённые преподаватели — вверху списка. */
    val pinnedTeachers: Flow<List<String>> = context.dataStore.data.map {
        it[KEY_PINNED_TEACHERS].asLines()
    }

    /**
     * Прежний выбор больше не в силе: пропажа, снимок, время загрузки и непрочитанные изменения —
     * прочь. Иначе «обновлено в …» и «добавилась пара» относились бы к прежней группе или себе.
     */
    private fun clearChoice(prefs: MutablePreferences) {
        readSchedule(prefs[KEY_SCHEDULE])?.let { rememberSubjectCatalog(prefs, listOf(it)) }
        prefs.remove(KEY_GONE_SINCE)
        prefs.remove(KEY_GONE)
        prefs.remove(KEY_SCHEDULE)
        prefs.remove(KEY_GENERATED_AT)
        prefs.remove(KEY_SCHEDULE_CALENDAR)
        prefs.remove(KEY_FETCHED_AT)
        prefs.remove(KEY_PENDING_CHANGES)
        prefs.remove(KEY_EXAM_LINKS)
        prefs.remove(KEY_CHANGES_HELD)
    }

    suspend fun markWelcomeSeen() {
        context.dataStore.edit { it[KEY_WELCOME] = "1" }
    }

    suspend fun setTheme(value: String) {
        context.dataStore.edit { it[KEY_THEME] = value }
    }

    suspend fun setComparisonGroup(id: String) {
        context.dataStore.edit { it[KEY_COMPARISON_GROUP] = id }
    }

    suspend fun setGlow(on: Boolean) {
        context.dataStore.edit {
            it[KEY_GLOW] = if (on) "1" else "0"
            if (on) it[KEY_VICE] = "0"
        }
    }

    suspend fun setVice(on: Boolean) {
        context.dataStore.edit {
            it[KEY_VICE] = if (on) "1" else "0"
            if (on) it[KEY_GLOW] = "0"
        }
    }

    suspend fun setRowStays(on: Boolean) {
        context.dataStore.edit { it[KEY_ROW_STAYS] = if (on) "1" else "0" }
    }

    suspend fun setCompact(on: Boolean) {
        context.dataStore.edit { it[KEY_COMPACT] = if (on) "1" else "0" }
    }

    suspend fun setShowAnthem(on: Boolean) {
        context.dataStore.edit { it[KEY_SHOW_ANTHEM] = if (on) "1" else "0" }
    }

    internal suspend fun subject(): Subject {
        val prefs = context.dataStore.data.first()
        val teacher = prefs[KEY_ROLE] == "teacher"
        return Subject(teacher, prefs[if (teacher) KEY_TEACHER_ID else KEY_GROUP_ID], readExtras(prefs).map { it.id })
    }

    /** Всё, что нужно виджету, за одно чтение: по чтению на поле переключение дня тормозило. */
    suspend fun widgetState(): WidgetState = widgetStates.first()

    /**
     * То же потоком — за ним следит разметка виджета. Разовое чтение годится только на создание
     * сессии: код до `provideContent` больше не выполняется, и после смены роли виджет рисовал бы прежнюю.
     */
    val widgetStates: Flow<WidgetState> = context.dataStore.data.map(::toWidgetState)
        .distinctUntilChanged().flowOn(Dispatchers.Default)

    internal fun toWidgetState(prefs: Preferences): WidgetState {
        val teacher = prefs[KEY_ROLE] == "teacher"
        return WidgetState(
            // Виджету всё равно, чьё расписание, — он рисует то, что лежит.
            groupName = if (teacher) prefs[KEY_TEACHER_NAME] else prefs[KEY_GROUP_NAME],
            schedule = readSchedule(prefs[KEY_SCHEDULE]),
            serverBroken = (prefs[KEY_SERVER_STATUS] ?: "ok") != "ok",
            unsupported = prefs[KEY_SERVER_STATUS] == STATUS_UNSUPPORTED,
            editing = prefs[KEY_SERVER_STATUS] == STATUS_EDITING,
            sourceUrl = prefs[KEY_SOURCE_URL],
            gone = prefs[KEY_GONE] == "1",
            fetchedAt = prefs[KEY_FETCHED_AT]?.toLongOrNull() ?: 0L,
            theme = prefs[KEY_THEME] ?: "system",
            subjects = SubjectNames(
                short = prefs[KEY_SHORT_SUBJECTS] == "1",
                custom = readShorts(prefs[KEY_SUBJECT_SHORTS]),
            ),
        )
    }

    /** Роль и выбор меняются вместе, чтобы виджеты не получили снимок прежней группы. */
    suspend fun select(row: GroupDto, teacher: Boolean) {
        context.dataStore.edit { prefs ->
            val idKey = if (teacher) KEY_TEACHER_ID else KEY_GROUP_ID
            val nameKey = if (teacher) KEY_TEACHER_NAME else KEY_GROUP_NAME
            val unchanged = (prefs[KEY_ROLE] == "teacher") == teacher && prefs[idKey] == row.id
            prefs[KEY_ROLE] = if (teacher) "teacher" else "student"
            prefs[idKey] = row.id
            prefs[nameKey] = row.name
            if (unchanged) return@edit
            clearChoice(prefs)
            if (!teacher) {
                val extras = readExtras(prefs)
                if (extras.any { it.id == row.id }) writeExtras(prefs, extras.filter { it.id != row.id })
            }
        }
    }

    /** Группу переименовали в таблице: пишем новый id и имя, ничего не стирая (сервер помнит старое имя недолго). */
    suspend fun adoptGroup(id: String, name: String) {
        context.dataStore.edit {
            it[KEY_GROUP_ID] = id
            it[KEY_GROUP_NAME] = name
        }
    }

    suspend fun adoptTeacher(id: String, name: String) {
        context.dataStore.edit {
            it[KEY_TEACHER_ID] = id
            it[KEY_TEACHER_NAME] = name
        }
    }

    suspend fun setShortSubjects(on: Boolean) {
        context.dataStore.edit { it[KEY_SHORT_SUBJECTS] = if (on) "1" else "0" }
    }

    internal val subjectCatalog: Flow<SubjectCatalog> = subjectCatalogFlow()

    suspend fun setSubjectShorts(changes: Map<String, String?>) {
        context.dataStore.edit { prefs ->
            val map = readShorts(prefs[KEY_SUBJECT_SHORTS]).toMutableMap()
            changes.forEach { (full, short) ->
                if (short.isNullOrBlank()) map.remove(full) else map[full] = short.trim()
            }
            prefs[KEY_SUBJECT_SHORTS] = map.entries.joinToString("\n") { "${it.key}\t${it.value}" }
        }
    }

    suspend fun setChannelSeen() {
        context.dataStore.edit { it[KEY_CHANNEL_SEEN] = "1" }
    }

    suspend fun currentExtraGroups(): List<ExtraGroup> = readExtras(context.dataStore.data.first())

    /**
     * Перевод со «соседней подгруппы» сборок до 0.1.4 на список групп. Снимок лежал склеенным с парами
     * соседки, а виджеты, напоминания и уведомления нужны только о своей группе: оставляем свои пары,
     * пары соседки придут своим снимком. Повторный вызов ничего не делает.
     */
    suspend fun migrateGroups() {
        context.dataStore.edit { prefs ->
            val id = prefs[KEY_GROUP2_ID]
            val name = prefs[KEY_GROUP2_NAME]
            if (id == null && prefs[KEY_PARTIAL] == null) return@edit
            // Свою же группу соседкой не переносим.
            if (id != null && name != null && prefs[KEY_EXTRA_GROUPS] == null && id != prefs[KEY_GROUP_ID]) {
                val gone = prefs[KEY_GROUP2_GONE] == "1"
                val since = prefs[KEY_GROUP2_GONE_SINCE]?.toLongOrNull()
                prefs[KEY_EXTRA_GROUPS] = json.encodeToString(listOf(ExtraGroup(id, name, gone, since)))
            }
            readSchedule(prefs[KEY_SCHEDULE])?.let { saved ->
                prefs[KEY_SCHEDULE] = json.encodeToString(saved.ownOnly())
            }
            prefs.remove(KEY_GROUP2_ID)
            prefs.remove(KEY_GROUP2_NAME)
            prefs.remove(KEY_GROUP2_GONE)
            prefs.remove(KEY_GROUP2_GONE_SINCE)
            prefs.remove(KEY_PARTIAL)
        }
    }

    /**
     * Расписание, сохранённое без нынешних полей (пометки непрочитанного дня), перезапрашивается
     * один раз: gen тот же, пометок не было бы.
     */
    suspend fun migrateFormat() {
        context.dataStore.edit { prefs ->
            if (prefs[KEY_FORMAT] == FORMAT) return@edit
            prefs.remove(KEY_GENERATED_AT)
            prefs[KEY_FORMAT] = FORMAT
        }
    }

    /** Дата последней перерисовки виджетов: по ней узнаём смену суток. */
    suspend fun lastWidgetDay(): String? = context.dataStore.data.first()[KEY_WIDGET_DAY]

    suspend fun setLastWidgetDay(day: String) {
        context.dataStore.edit { it[KEY_WIDGET_DAY] = day }
    }

    suspend fun putSchedule(
        fresh: ScheduleDto,
        windowFrom: String? = null,
        calendar: String? = null,
    ) {
        val body = json.encodeToString(fresh)
        context.dataStore.edit {
            val previous = readSchedule(it[KEY_SCHEDULE])
            rememberSubjectCatalog(it, listOfNotNull(previous, fresh))
            it[KEY_SCHEDULE] = body
            it[KEY_GENERATED_AT] = fresh.generatedAt
            if (calendar != null) it[KEY_SCHEDULE_CALENDAR] = calendar else it.remove(KEY_SCHEDULE_CALENDAR)
            it[KEY_FETCHED_AT] = System.currentTimeMillis().toString()
            if (windowFrom != null) it[KEY_WINDOW_FROM] = windowFrom else it.remove(KEY_WINDOW_FROM)
        }
    }

    suspend fun scheduleCalendar(): String? = context.dataStore.data.first()[KEY_SCHEDULE_CALENDAR]

    /** С какого дня просили лежащее расписание (понедельник той недели). */
    suspend fun windowFrom(): String? = context.dataStore.data.first()[KEY_WINDOW_FROM]

    /** Отмечает, что расписание проверяли, даже если оно не изменилось. */
    suspend fun touchChecked() {
        context.dataStore.edit { it[KEY_FETCHED_AT] = System.currentTimeMillis().toString() }
    }

    suspend fun putGroups(body: String) {
        context.dataStore.edit { it[KEY_GROUPS] = body }
    }

    /** Когда списки групп и преподавателей пришли свежими целиком: качать их на каждый экран незачем. */
    suspend fun listsFetchedAt(): Long =
        context.dataStore.data.first()[KEY_LISTS_AT]?.toLongOrNull() ?: 0L

    suspend fun setListsFetchedAt(millis: Long) {
        context.dataStore.edit { it[KEY_LISTS_AT] = millis.toString() }
    }

    /** Когда фон последний раз спрашивал GitHub о выпусках ([AppUpdate.announceIfNew]). */
    suspend fun githubCheckedAt(): Long =
        context.dataStore.data.first()[KEY_GITHUB_AT]?.toLongOrNull() ?: 0L

    suspend fun setGithubCheckedAt(millis: Long) {
        context.dataStore.edit { it[KEY_GITHUB_AT] = millis.toString() }
    }

    /** Список преподавателей: полторы сотни имён, качать каждый раз незачем. */
    val teachersJson: Flow<String?> = context.dataStore.data.map { it[KEY_TEACHERS] }

    suspend fun putTeachers(body: String) {
        context.dataStore.edit { it[KEY_TEACHERS] = body }
    }

    /** Сколько раз приложение ответило вместо таблицы колледжа: открытия и возвращения. Виджеты не в счёт. */
    suspend fun tally(): Tally = context.dataStore.data.first().let {
        Tally(
            opens = it[KEY_TALLY_OPENS]?.toLongOrNull() ?: 0L,
            since = it[KEY_TALLY_SINCE]?.toLongOrNull() ?: 0L,
        )
    }

    suspend fun countOpen() {
        context.dataStore.edit { prefs ->
            prefs[KEY_TALLY_OPENS] = ((prefs[KEY_TALLY_OPENS]?.toLongOrNull() ?: 0L) + 1).toString()
            // Дата первого счёта: без неё число ни о чём не говорит.
            if (prefs[KEY_TALLY_SINCE] == null) {
                prefs[KEY_TALLY_SINCE] = System.currentTimeMillis().toString()
            }
        }
    }

    /** Счёт ответов: открытия приложения и с какого дня. */
    data class Tally(val opens: Long, val since: Long)

    data class WidgetState(
        val groupName: String?,
        val schedule: ScheduleDto?,
        /** Сервер сам признал, что расписание у него не обновилось. */
        val serverBroken: Boolean = false,
        /** Адрес таблицы колледжа: куда уйти, когда дня у нас нет. */
        val sourceUrl: String? = null,
        /** Группы в таблице больше нет — пора выбрать заново. */
        val gone: Boolean = false,
        /** Сервер эту сборку больше не обслуживает — нужно обновить приложение. */
        val unsupported: Boolean = false,
        /** Колледж правит таблицу ([STATUS_EDITING]): вместо «сбой» — «правка таблицы». */
        val editing: Boolean = false,
        val fetchedAt: Long,
        val theme: String,
        /** Как показывать названия предметов — виджету и напоминаниям тоже. */
        val subjects: SubjectNames = SubjectNames(),
    )
}
