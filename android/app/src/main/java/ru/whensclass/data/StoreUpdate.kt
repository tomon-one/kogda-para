package ru.whensclass.data

import androidx.datastore.preferences.core.edit
import kotlinx.coroutines.flow.first

// Состояние обновления приложения в ScheduleStore.

/** Номер сборки, о которой уже показано уведомление. */
suspend fun ScheduleStore.announcedVersion(): Int =
    context.dataStore.data.first()[KEY_UPDATE_ANNOUNCED]?.toIntOrNull() ?: 0

suspend fun ScheduleStore.setAnnouncedVersion(code: Int) {
    context.dataStore.edit { it[KEY_UPDATE_ANNOUNCED] = code.toString() }
}

/** Номер переданной установщику сборки для сверки после обновления. */
suspend fun ScheduleStore.setInstalling(code: Int) {
    context.dataStore.edit { it[KEY_INSTALL_PENDING] = code.toString() }
}

/** Сбрасывает ожидание установки. Возвращает true, если установлена ожидаемая сборка. */
suspend fun ScheduleStore.takeInstalling(code: Int): Boolean {
    var mine = false
    context.dataStore.edit {
        mine = it[KEY_INSTALL_PENDING]?.toIntOrNull() == code
        it.remove(KEY_INSTALL_PENDING)
    }
    return mine
}

/** Результат последней установки для раздела «Сведения для отчёта». */
suspend fun ScheduleStore.lastInstall(): String? = context.dataStore.data.first()[KEY_LAST_INSTALL]

suspend fun ScheduleStore.setLastInstall(text: String) {
    context.dataStore.edit { it[KEY_LAST_INSTALL] = text }
}
