package ru.whensclass.data

import androidx.datastore.preferences.core.Preferences

/** Последний ответ общий для экрана, виджетов и напоминаний. */
internal class SnapshotCache<T>(private val decode: (String?) -> T) {
    private var last: Pair<String?, T>? = null

    @Synchronized
    operator fun invoke(body: String?): T {
        last?.let { if (it.first == body) return it.second }
        return decode(body).also { last = body to it }
    }
}

internal const val ALL_GROUPS = ""

/** Выбор, вид расписания и сами пары должны попадать в кадр из одной записи DataStore. */
internal data class ScreenState(
    val main: ScheduleStore.WidgetState,
    val teacherMode: Boolean,
    val teacherId: String?,
    val groupId: String?,
    val extraGroups: List<ExtraGroup>,
    val extraSchedules: Map<String, ScheduleDto>,
    val comparisonGroup: String?,
    val pinnedGroups: List<String>,
    val pinnedTeachers: List<String>,
    val welcomeSeen: Boolean,
    val channelSeen: Boolean,
    val glass: Boolean,
    val vice: Boolean,
    val rowStays: Boolean,
    val compact: Boolean?,
    val showAnthem: Boolean,
    val notifyBefore: Int,
    val notifyEnabled: Boolean,
    val notifyChanges: Boolean,
    val notifyUpdates: Boolean,
    val notifyNotices: Boolean,
    val notifyServer: Boolean,
    val notifyGroupsGone: Boolean,
    val digestMinutes: Int,
    val serverStatus: String,
    val serverSince: String?,
    val serverChecked: String?,
    val serverNotice: NoticeDto?,
    val notFoundPending: Boolean,
) {
    val shownSchedule = main.schedule?.let { own ->
        if (teacherMode || comparisonGroup != ALL_GROUPS || extraGroups.isEmpty()) own
        else combineGroups(own, extraGroups.filter { it.id != own.groupId }.map { group ->
            group.name to extraSchedules[group.id]?.takeUnless { group.gone }
        })
    }
}

internal fun ScheduleStore.screenState(prefs: Preferences): ScreenState {
    val teacher = prefs[KEY_ROLE] == "teacher"
    val extras = if (teacher) emptyList() else readExtras(prefs)
    return ScreenState(
        main = toWidgetState(prefs),
        teacherMode = teacher,
        teacherId = prefs[KEY_TEACHER_ID],
        groupId = prefs[KEY_GROUP_ID],
        extraGroups = extras,
        extraSchedules = if (extras.isEmpty()) emptyMap() else decodeExtraSchedules(prefs[KEY_EXTRA_SCHEDULES]),
        comparisonGroup = prefs[KEY_COMPARISON_GROUP],
        pinnedGroups = prefs[KEY_PINNED_GROUPS].asLines(),
        pinnedTeachers = prefs[KEY_PINNED_TEACHERS].asLines(),
        welcomeSeen = prefs[KEY_WELCOME] == "1",
        channelSeen = prefs[KEY_CHANNEL_SEEN] == "1",
        glass = prefs[KEY_GLOW] == "1",
        vice = prefs[KEY_VICE] == "1",
        rowStays = prefs[KEY_ROW_STAYS] == "1",
        compact = prefs[KEY_COMPACT]?.let { it == "1" },
        showAnthem = prefs[KEY_SHOW_ANTHEM] == "1",
        notifyBefore = prefs.reminderMinutes,
        notifyEnabled = prefs.notifyOn,
        notifyChanges = prefs.notifyChanges,
        notifyUpdates = prefs.notifyUpdates,
        notifyNotices = prefs.notifyNotices,
        notifyServer = prefs.notifyServer,
        notifyGroupsGone = prefs.notifyGroupsGone,
        digestMinutes = prefs.digestMinutes,
        serverStatus = prefs[KEY_SERVER_STATUS] ?: "ok",
        serverSince = prefs[KEY_SERVER_SINCE],
        serverChecked = prefs[KEY_SERVER_CHECKED],
        serverNotice = prefs[KEY_SERVER_NOTICE]?.let { runCatching { json.decodeFromString<NoticeDto>(it) }.getOrNull() },
        notFoundPending = prefs[KEY_GONE_SINCE] != null,
    )
}
