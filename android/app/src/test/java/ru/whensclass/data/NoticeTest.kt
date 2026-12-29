package ru.whensclass.data

import androidx.datastore.preferences.core.mutablePreferencesOf
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class NoticeTest {
    private val notice = NoticeDto("Текст", "2027-01-06T00:00:00+07:00", id = "poll")
    private val end = java.time.Instant.parse("2027-01-05T17:00:00Z").toEpochMilli()

    @Test fun onlyNewAnnouncementsAlertEvenAfterRestart() {
        val prefs = mutablePreferencesOf()
        assertEquals(NoticeChange.SHOW, prefs.receiveNotice(notice, end - 1))
        prefs[KEY_ANNOUNCED_NOTICE] = notice.key
        val restored = prefs.toPreferences().toMutablePreferences()
        assertEquals(NoticeChange.NONE, restored.receiveNotice(notice, end - 1))
        val edit = notice.copy(text = "Другой текст", until = "2027-01-10T00:00:00Z")
        assertEquals(NoticeChange.UPDATE, restored.receiveNotice(edit, end))
        assertEquals(NoticeChange.SHOW, restored.receiveNotice(edit.copy(id = "new"), end))
    }

    @Test fun disablingAlertsPreservesTheCardButDoesNotQueueMessages() {
        val prefs = mutablePreferencesOf(KEY_NOTIFY_NOTICES to "0")
        assertEquals(NoticeChange.NONE, prefs.receiveNotice(notice, end - 1))
        assertEquals(notice, Json.decodeFromString<NoticeDto>(prefs[KEY_SERVER_NOTICE]!!))
        prefs[KEY_NOTIFY_NOTICES] = "1"
        assertEquals(NoticeChange.NONE, prefs.receiveNotice(notice, end - 1))
        assertEquals(NoticeChange.CLEAR, prefs.receiveNotice(null, end - 1))
        assertNull(prefs[KEY_SERVER_NOTICE])
    }

    @Test fun deadlinesAndLegacyTexts() {
        val prefs = mutablePreferencesOf()
        val legacy = notice.copy(id = null)
        assertEquals(NoticeChange.SHOW, prefs.receiveNotice(legacy, end - 1))
        prefs[KEY_ANNOUNCED_NOTICE] = legacy.key
        assertEquals(NoticeChange.CLEAR, prefs.receiveNotice(legacy, end))
        assertEquals(NoticeChange.NONE, prefs.receiveNotice(legacy.copy(until = "?"), end))
        assertNull(prefs[KEY_SERVER_NOTICE])
        assertEquals(NoticeChange.UPDATE, prefs.receiveNotice(legacy.copy(until = "2027-02-01T00:00:00Z"), end))
    }
}
