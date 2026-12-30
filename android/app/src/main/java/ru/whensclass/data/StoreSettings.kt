package ru.whensclass.data

import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import kotlinx.coroutines.flow.first

// ScheduleStore: выключатели уведомлений и закреплённые группы и преподаватели.

internal val Preferences.reminderMinutes: Int
    get() = this[KEY_NOTIFY_BEFORE]?.toIntOrNull()?.takeIf { it > 0 } ?: DEFAULT_NOTIFY_BEFORE

// До появления выключателя ноль минут означал «выключено».
internal val Preferences.notifyOn: Boolean
    get() = this[KEY_NOTIFY_ON]?.let { it == "1" } ?: ((this[KEY_NOTIFY_BEFORE]?.toIntOrNull() ?: 0) > 0)

internal val Preferences.digestMinutes: Int get() = this[KEY_DIGEST]?.toIntOrNull() ?: 0
internal val Preferences.notifyUpdates: Boolean get() = this[KEY_NOTIFY_UPDATES] != "0"
internal val Preferences.notifyNotices: Boolean get() = this[KEY_NOTIFY_NOTICES] != "0"
internal val Preferences.notifyChanges: Boolean get() = this[KEY_NOTIFY_CHANGES] != "0"
internal val Preferences.notifyServer: Boolean get() = notifyFlag(this[KEY_NOTIFY_SERVER], this[KEY_NOTIFY_CHANGES])
internal val Preferences.notifyGroupsGone: Boolean get() = notifyFlag(this[KEY_NOTIFY_SUBGROUP], this[KEY_NOTIFY_CHANGES])

/** Значения DataStore списком: строки через перевод строки, пустые выброшены. */
internal fun String?.asLines(): List<String> = this?.split("\n")?.filter(String::isNotBlank).orEmpty()

suspend fun ScheduleStore.notifyUpdatesEnabled(): Boolean = context.dataStore.data.first().notifyUpdates

suspend fun ScheduleStore.setNotifyUpdates(enabled: Boolean) = setFlag(KEY_NOTIFY_UPDATES, enabled)

suspend fun ScheduleStore.setNotifyNotices(enabled: Boolean) {
    setFlag(KEY_NOTIFY_NOTICES, enabled)
    if (!enabled) ru.whensclass.notify.Notifications.noticeGone(context)
}

suspend fun ScheduleStore.notifyChangesEnabled(): Boolean = context.dataStore.data.first().notifyChanges

suspend fun ScheduleStore.setNotifyChanges(enabled: Boolean) {
    context.dataStore.edit { prefs ->
        prefs[KEY_NOTIFY_CHANGES] = if (enabled) "1" else "0"
        if (!enabled) {
            prefs.remove(KEY_EXAM_LINKS)
            prefs.remove(KEY_PENDING_CHANGES)
            prefs.remove(KEY_CHANGES_HELD)
        }
    }
    if (!enabled) ru.whensclass.notify.Notifications.changesGone(context)
}

suspend fun ScheduleStore.notifyServerEnabled(): Boolean = context.dataStore.data.first().notifyServer

suspend fun ScheduleStore.setNotifyServer(enabled: Boolean) = setFlag(KEY_NOTIFY_SERVER, enabled)

suspend fun ScheduleStore.notifyGroupsGoneEnabled(): Boolean = context.dataStore.data.first().notifyGroupsGone

suspend fun ScheduleStore.setNotifyGroupsGone(enabled: Boolean) = setFlag(KEY_NOTIFY_SUBGROUP, enabled)

/** Выключатель в DataStore: «1» — включён, «0» — выключен. */
private suspend fun ScheduleStore.setFlag(key: Preferences.Key<String>, enabled: Boolean) {
    context.dataStore.edit { it[key] = if (enabled) "1" else "0" }
}

suspend fun ScheduleStore.togglePinnedGroup(id: String) = togglePinned(KEY_PINNED_GROUPS, id)

suspend fun ScheduleStore.togglePinnedTeacher(id: String) = togglePinned(KEY_PINNED_TEACHERS, id)

/** Закреплённый id сменился — имя исправили. */
suspend fun ScheduleStore.replacePinnedTeacher(old: String, new: String) = replacePinned(KEY_PINNED_TEACHERS, old, new)

internal suspend fun ScheduleStore.replacePinned(key: Preferences.Key<String>, old: String, new: String) {
    context.dataStore.edit { prefs ->
        val current = prefs[key].asLines()
        prefs[key] = current.map { if (it == old) new else it }.distinct().joinToString("\n")
    }
}

/** Список id в строку через перевод строки; пустой — пустая строка. */
private suspend fun ScheduleStore.togglePinned(key: Preferences.Key<String>, id: String) {
    context.dataStore.edit { prefs ->
        val current = prefs[key].asLines()
        prefs[key] = (if (id in current) current - id else current + id).joinToString("\n")
    }
}
