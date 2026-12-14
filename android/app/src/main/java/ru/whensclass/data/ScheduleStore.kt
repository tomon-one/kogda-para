package ru.whensclass.data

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

    /** Прочитаны ли настройки с диска. Пока нет — показывать нечего: иначе мелькает экран выбора группы. */
    val loaded: Flow<Boolean> = context.dataStore.data.map { true }

    val groupId: Flow<String?> = context.dataStore.data.map { it[KEY_GROUP_ID] }
    val groupName: Flow<String?> = context.dataStore.data.map { it[KEY_GROUP_NAME] }
    val scheduleJson: Flow<String?> = context.dataStore.data.map { it[KEY_SCHEDULE] }
    val groupsJson: Flow<String?> = context.dataStore.data.map { it[KEY_GROUPS] }
    val fetchedAt: Flow<Long> = context.dataStore.data.map { it[KEY_FETCHED_AT]?.toLongOrNull() ?: 0L }
    val generatedAt: Flow<String?> = context.dataStore.data.map { it[KEY_GENERATED_AT] }

    /**
     * Что сервер сказал о себе в последний раз: `ok`, `stale` или `empty`.
     * Может устареть: сервер мог починиться, пока телефон был вне сети.
     */
    val serverStatus: Flow<String> = context.dataStore.data.map { it[KEY_SERVER_STATUS] ?: "ok" }

    /** Адрес таблицы колледжа, как его назвал сервер. */
    val sourceUrl: Flow<String?> = context.dataStore.data.map { it[KEY_SOURCE_URL] }

    /** С какого момента сервер лежит (ISO, UTC); null, когда всё в порядке. */
    val serverSince: Flow<String?> = context.dataStore.data.map { it[KEY_SERVER_SINCE] }

    /** Когда служба последний раз читала таблицу (ISO, UTC); null — ещё ни разу. */
    val serverChecked: Flow<String?> = context.dataStore.data.map { it[KEY_SERVER_CHECKED] }
    val serverNotice: Flow<NoticeDto?> = context.dataStore.data.map { prefs ->
        prefs[KEY_SERVER_NOTICE]?.let { runCatching { json.decodeFromString<NoticeDto>(it) }.getOrNull() }
    }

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

    /**
     * Группы (или преподавателя) в таблице больше нет: сервер ответил 404 при здоровом состоянии.
     * Верим не первому ответу: опечатку в заголовке колледж чинит минут за двадцать,
     * 404 должен повториться не раньше чем через час.
     */
    val gone: Flow<Boolean> = context.dataStore.data.map { it[KEY_GONE] == "1" }

    /** Сервер ответил 404 на свою группу, но час ещё не прошёл ([noteNotFound]). */
    val notFoundPending: Flow<Boolean> = context.dataStore.data.map { it[KEY_GONE_SINCE] != null }

    /**
     * За сколько минут напоминать о паре; общее для студента и преподавателя. Выключатель
     * отдельный: время переживает выключение.
     */
    val notifyBefore: Flow<Int> = context.dataStore.data.map(::rememberedMinutes)

    /** Включены ли напоминания. */
    val notifyEnabled: Flow<Boolean> = context.dataStore.data.map(::notifyOn)

    suspend fun notifyBeforeMinutes(): Int = context.dataStore.data.first().let {
        if (notifyOn(it)) rememberedMinutes(it) else 0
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
    val digestMinutes: Flow<Int> = context.dataStore.data.map { it[KEY_DIGEST]?.toIntOrNull() ?: 0 }

    suspend fun digestMinutes(): Int = digestMinutes.first()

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

    private fun rememberedMinutes(prefs: Preferences): Int =
        prefs[KEY_NOTIFY_BEFORE]?.toIntOrNull()?.takeIf { it > 0 } ?: DEFAULT_NOTIFY_BEFORE

    // Без выключателя в хранилище (обновились с прежней сборки) судим по старому полю: ноль — «выключено».
    private fun notifyOn(prefs: Preferences): Boolean =
        prefs[KEY_NOTIFY_ON]?.let { it == "1" }
            ?: ((prefs[KEY_NOTIFY_BEFORE]?.toIntOrNull() ?: 0) > 0)

    /** Сообщать ли о новой версии приложения: магазина нет, иначе человек останется со старой сборкой. */
    val notifyUpdates: Flow<Boolean> = context.dataStore.data.map {
        it[KEY_NOTIFY_UPDATES] != "0"
    }

    /** Сообщать ли об изменениях в расписании. */
    val notifyChanges: Flow<Boolean> = context.dataStore.data.map {
        it[KEY_NOTIFY_CHANGES] != "0"
    }

    /** Сообщать ли о сбое сервера — своим выключателем, а не «изменениями». */
    val notifyServer: Flow<Boolean> = context.dataStore.data.map {
        notifyFlag(it[KEY_NOTIFY_SERVER], it[KEY_NOTIFY_CHANGES])
    }

    /** Сообщать ли о пропаже из таблицы одной из остальных выбранных групп. */
    val notifyGroupsGone: Flow<Boolean> = context.dataStore.data.map {
        notifyFlag(it[KEY_NOTIFY_SUBGROUP], it[KEY_NOTIFY_CHANGES])
    }

    /** Закреплённые преподаватели — вверху списка. */
    val pinnedTeachers: Flow<List<String>> = context.dataStore.data.map {
        it[KEY_PINNED_TEACHERS].asLines()
    }

    /** Закреплённые группы — для тех, кто смотрит чужие расписания. */
    val pinnedGroups: Flow<List<String>> = context.dataStore.data.map {
        it[KEY_PINNED_GROUPS].asLines()
    }

    /**
     * Кто пользуется приложением: студент или преподаватель. От этого зависит, чьё расписание
     * качается и показывается.
     */
    val isTeacher: Flow<Boolean> = context.dataStore.data.map { it[KEY_ROLE] == "teacher" }

    suspend fun teacherMode(): Boolean = isTeacher.first()

    /** Выбранный преподаватель — для роли преподавателя. */
    val teacherId: Flow<String?> = context.dataStore.data.map { it[KEY_TEACHER_ID] }
    val teacherName: Flow<String?> = context.dataStore.data.map { it[KEY_TEACHER_NAME] }

    /**
     * Прежний выбор больше не в силе: пропажа, снимок, время загрузки и непрочитанные изменения —
     * прочь. Иначе «обновлено в …» и «добавилась пара» относились бы к прежней группе или себе.
     */
    private fun clearChoice(prefs: MutablePreferences) {
        prefs[KEY_SCHEDULE]?.let { body ->
            runCatching { json.decodeFromString<ScheduleDto>(body) }.getOrNull()?.let { old ->
                rememberSubjectCatalog(prefs, listOf(old))
            }
        }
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

    /** Прочитано ли приветствие при первом запуске. */
    val welcomeSeen: Flow<Boolean> = context.dataStore.data.map { it[KEY_WELCOME] == "1" }

    suspend fun markWelcomeSeen() {
        context.dataStore.edit { it[KEY_WELCOME] = "1" }
    }

    /** «system», «light» или «dark». По умолчанию — как в системе. */
    val theme: Flow<String> = context.dataStore.data.map { it[KEY_THEME] ?: "system" }

    suspend fun setTheme(value: String) {
        context.dataStore.edit { it[KEY_THEME] = value }
    }

    val settingsPage: Flow<String?> = context.dataStore.data.map { it[KEY_SETTINGS_PAGE] }

    suspend fun setSettingsPage(page: String) {
        context.dataStore.edit { it[KEY_SETTINGS_PAGE] = page }
    }

    val comparisonGroup: Flow<String?> = context.dataStore.data.map { it[KEY_COMPARISON_GROUP] }

    suspend fun setComparisonGroup(id: String) {
        context.dataStore.edit { it[KEY_COMPARISON_GROUP] = id }
    }

    data class ThemeEffects(val glass: Boolean, val vice: Boolean)

    /** Оба переключателя считываются из одного снимка настроек. */
    val themeEffects: Flow<ThemeEffects> = context.dataStore.data.map {
        ThemeEffects(glass = it[KEY_GLOW] == "1", vice = it[KEY_VICE] == "1")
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

    /** Ряд «Пересдачи · Аудитории · Экзамены» стоит при листании. По умолчанию уезжает. */
    val rowStays: Flow<Boolean> = context.dataStore.data.map { it[KEY_ROW_STAYS] == "1" }

    suspend fun setRowStays(on: Boolean) {
        context.dataStore.edit { it[KEY_ROW_STAYS] = if (on) "1" else "0" }
    }

    /** Компактный вид; null — человек не выбирал, и решает ширина экрана (как на сайте). */
    val compact: Flow<Boolean?> = context.dataStore.data.map { prefs ->
        prefs[KEY_COMPACT]?.let { it == "1" }
    }

    suspend fun setCompact(on: Boolean) {
        context.dataStore.edit { it[KEY_COMPACT] = if (on) "1" else "0" }
    }

    suspend fun currentGroupId(): String? = groupId.first()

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

    private fun toWidgetState(prefs: Preferences): WidgetState {
        val teacher = prefs[KEY_ROLE] == "teacher"
        return WidgetState(
            // Виджету всё равно, чьё расписание, — он рисует то, что лежит.
            groupName = if (teacher) prefs[KEY_TEACHER_NAME] else prefs[KEY_GROUP_NAME],
            scheduleJson = prefs[KEY_SCHEDULE],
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

    /** Короткие названия предметов вместо полных; по умолчанию полные. */
    val shortSubjects: Flow<Boolean> = context.dataStore.data.map { it[KEY_SHORT_SUBJECTS] == "1" }

    suspend fun setShortSubjects(on: Boolean) {
        context.dataStore.edit { it[KEY_SHORT_SUBJECTS] = if (on) "1" else "0" }
    }

    /** Свои короткие названия: полное имя → как человек хочет видеть, строки через перевод строки. */
    val subjectShorts: Flow<Map<String, String>> = context.dataStore.data.map { readShorts(it[KEY_SUBJECT_SHORTS]) }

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

    /** Плашку о канале новостей уже видели (открыли канал или закрыли её). */
    val channelSeen: Flow<Boolean> = context.dataStore.data.map { it[KEY_CHANNEL_SEEN] == "1" }

    suspend fun setChannelSeen() {
        context.dataStore.edit { it[KEY_CHANNEL_SEEN] = "1" }
    }

    /** Остальные выбранные группы по порядку выбора ([combineGroups]); своя сюда не входит. */
    val extraGroups: Flow<List<ExtraGroup>> = context.dataStore.data.map { readExtras(it) }

    suspend fun currentExtraGroups(): List<ExtraGroup> = extraGroups.first()

    /** Их расписания: объект «id → расписание». Разбирает репозиторий; хранилищу нужно только выбросить лишние. */
    val extraSchedulesJson: Flow<String?> = context.dataStore.data.map { it[KEY_EXTRA_SCHEDULES] }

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
            prefs[KEY_SCHEDULE]?.let { body ->
                runCatching { json.decodeFromString<ScheduleDto>(body) }.getOrNull()?.let { saved ->
                    prefs[KEY_SCHEDULE] = json.encodeToString(saved.ownOnly())
                }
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
            val previous = it[KEY_SCHEDULE]?.let { text ->
                runCatching { json.decodeFromString<ScheduleDto>(text) }.getOrNull()
            }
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
    suspend fun countOpen() = bump(KEY_TALLY_OPENS)

    suspend fun tally(): Tally = context.dataStore.data.first().let {
        Tally(
            opens = it[KEY_TALLY_OPENS]?.toLongOrNull() ?: 0L,
            since = it[KEY_TALLY_SINCE]?.toLongOrNull() ?: 0L,
        )
    }

    private suspend fun bump(key: Preferences.Key<String>) {
        context.dataStore.edit { prefs ->
            prefs[key] = ((prefs[key]?.toLongOrNull() ?: 0L) + 1).toString()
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
        val scheduleJson: String?,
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
