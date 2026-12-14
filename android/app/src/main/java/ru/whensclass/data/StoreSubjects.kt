package ru.whensclass.data

import androidx.datastore.preferences.core.MutablePreferences
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.stringPreferencesKey
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.serialization.encodeToString

private val SUBJECT_CATALOG = stringPreferencesKey("subject_catalog")
private val SUBJECT_CATALOG_BY_SOURCE = stringPreferencesKey("subject_catalog_by_source")

/** Свои короткие названия из хранилища: «полное \t короткое» построчно. */
internal fun readShorts(raw: String?): Map<String, String> =
    raw.orEmpty().lineSequence()
        .mapNotNull { line ->
            val at = line.indexOf('\t')
            if (at <= 0 || at == line.lastIndex) null else line.substring(0, at) to line.substring(at + 1)
        }
        .toMap()

internal fun ScheduleStore.subjectCatalogFlow(): Flow<SubjectCatalog> = context.dataStore.data.map { prefs ->
    val teacher = prefs[KEY_ROLE] == "teacher"
    val id = prefs[if (teacher) KEY_TEACHER_ID else KEY_GROUP_ID]
    val name = prefs[if (teacher) KEY_TEACHER_NAME else KEY_GROUP_NAME]
    val sources = buildMap {
        if (id != null && name != null) put(subjectSourceId(id, teacher), name)
        if (!teacher) readExtras(prefs).forEach { group ->
            if (group.id != id) put(subjectSourceId(group.id, false), group.name)
        }
    }
    // Сразу после обновления источник ещё можно восстановить по сохранённым снимкам.
    val main = prefs[KEY_SCHEDULE]?.let {
        runCatching { json.decodeFromString<ScheduleDto>(it) }.getOrNull()
    }
    val extras = if (teacher) emptyList() else decodeExtraSchedules(prefs[KEY_EXTRA_SCHEDULES]).values
    val current = listOfNotNull(main) + extras
    val history = rememberSubjectSources(readSubjectSources(prefs), current)
    val legacy = prefs[SUBJECT_CATALOG]?.let {
        runCatching { json.decodeFromString<Map<String, String?>>(it) }.getOrNull()
    }.orEmpty()
    subjectCatalog(sources, history, legacy, readShorts(prefs[KEY_SUBJECT_SHORTS]))
}.flowOn(Dispatchers.Default)

private fun ScheduleStore.readSubjectSources(prefs: Preferences): Map<String, Map<String, String?>> =
    prefs[SUBJECT_CATALOG_BY_SOURCE]?.let {
        runCatching { json.decodeFromString<Map<String, Map<String, String?>>>(it) }.getOrNull()
    }.orEmpty()

internal fun ScheduleStore.rememberSubjectCatalog(prefs: MutablePreferences, schedules: Iterable<ScheduleDto>) {
    val previous = readSubjectSources(prefs)
    val current = rememberSubjectSources(previous, schedules)
    if (current != previous) prefs[SUBJECT_CATALOG_BY_SOURCE] = json.encodeToString(current)
}
