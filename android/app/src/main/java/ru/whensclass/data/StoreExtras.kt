package ru.whensclass.data

import androidx.datastore.preferences.core.MutablePreferences
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement

internal suspend fun ScheduleStore.putExtraSchedules(fresh: Collection<ScheduleDto>) {
    context.dataStore.edit { prefs ->
        // Пока шёл запрос, группу могли убрать. Выбор и снимки сверяем в одной записи.
        val keep = readExtras(prefs).map { it.id }.toSet()
        val previous = decodeExtraSchedules(prefs[KEY_EXTRA_SCHEDULES])
        val updated = fresh.filter { it.groupId in keep }
        rememberSubjectCatalog(prefs, previous.values + updated)
        val saved = previous.filterKeys { it in keep } + updated.associateBy { it.groupId }
        if (saved.isEmpty()) prefs.remove(KEY_EXTRA_SCHEDULES)
        else prefs[KEY_EXTRA_SCHEDULES] = json.encodeToString(saved)
    }
}

internal fun ScheduleStore.parseExtraSchedules(body: String?): Map<String, ScheduleDto> {
    val entries = body?.let { runCatching { json.decodeFromString<JsonObject>(it) }.getOrNull() }
    return buildMap {
        entries?.forEach { (id, value) ->
            runCatching { json.decodeFromJsonElement<ScheduleDto>(value) }.getOrNull()?.let { put(id, it) }
        }
    }
}

/** Группу переименовали: сервер ответил за неё под новым id. */
suspend fun ScheduleStore.adoptExtra(oldId: String, id: String, name: String) {
    context.dataStore.edit { prefs ->
        writeExtras(prefs, readExtras(prefs).map { if (it.id == oldId) it.copy(id = id, name = name) else it })
        if (prefs[KEY_COMPARISON_GROUP] == oldId) prefs[KEY_COMPARISON_GROUP] = id
    }
}

/**
 * Группа ответила 404 при здоровом сервере. Подтверждается тем же часом, что и пропажа своей
 * ([gone]). true — подтверждено.
 */
suspend fun ScheduleStore.noteExtraNotFound(id: String, nowMillis: Long): Boolean {
    var confirmed = false
    editExtras { list ->
        list.map {
            if (it.id != id) return@map it
            val since = it.goneSince
            if (since != null && nowMillis - since >= GONE_CONFIRM_MILLIS) confirmed = true
            if (since == null) it.copy(goneSince = nowMillis) else it
        }
    }
    return confirmed
}

/** Группы снова отвечают: отметки о пропаже — прочь, их пары вернутся. */
suspend fun ScheduleStore.clearExtrasNotFound(ids: Set<String>) {
    if (ids.isEmpty()) return
    editExtras { list ->
        list.map { if (it.id in ids && (it.gone || it.goneSince != null)) it.copy(gone = false, goneSince = null, told = false) else it }
    }
}

/** Пропавшие группы, о которых уведомление сказало. */
suspend fun ScheduleStore.markExtrasTold(ids: Set<String>) {
    editExtras { list -> list.map { if (it.id in ids) it.copy(told = true) else it } }
}

suspend fun ScheduleStore.markExtraGone(id: String): Boolean {
    var fresh = false
    editExtras { list ->
        list.map {
            if (it.id != id || it.gone) it
            else it.copy(gone = true).also { fresh = true }
        }
    }
    return fresh
}

internal fun ScheduleStore.readExtras(prefs: Preferences): List<ExtraGroup> =
    prefs[KEY_EXTRA_GROUPS]
        ?.let { body -> runCatching { json.decodeFromString<List<ExtraGroup>>(body) }.getOrNull() }
        .orEmpty()

internal fun ScheduleStore.writeExtras(prefs: MutablePreferences, groups: List<ExtraGroup>) {
    if (groups.isEmpty()) prefs.remove(KEY_EXTRA_GROUPS)
    else prefs[KEY_EXTRA_GROUPS] = json.encodeToString(groups)
    val keep = groups.map { it.id }.toSet()
    val schedules = prefs[KEY_EXTRA_SCHEDULES]
        ?.let { runCatching { json.decodeFromString<JsonObject>(it) }.getOrNull() }
        ?: return
    val left = JsonObject(schedules.filterKeys { it in keep })
    if (left.size == schedules.size) return
    val removed = schedules.filterKeys { it !in keep }.values.mapNotNull {
        runCatching { json.decodeFromJsonElement<ScheduleDto>(it) }.getOrNull()
    }
    rememberSubjectCatalog(prefs, removed)
    if (left.isEmpty()) prefs.remove(KEY_EXTRA_SCHEDULES)
    else prefs[KEY_EXTRA_SCHEDULES] = json.encodeToString(left)
}

/**
 * Правка списка остальных групп одной записью: прочитанное и записанное — из одного состояния.
 * Расписания убранных — прочь сразу ([writeExtras]): иначе при повторном выборе вернулся бы прошлый
 * снимок.
 */
internal suspend fun ScheduleStore.editExtras(change: (List<ExtraGroup>) -> List<ExtraGroup>) {
    editExtras { list, _ -> change(list) }
}

internal suspend fun ScheduleStore.editExtras(change: (List<ExtraGroup>, String?) -> List<ExtraGroup>) {
    context.dataStore.edit { prefs ->
        val before = readExtras(prefs)
        val after = change(before, prefs[KEY_GROUP_ID])
        if (before != after) writeExtras(prefs, after)
    }
}
