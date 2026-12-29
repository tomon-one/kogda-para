package ru.whensclass.data

import androidx.datastore.preferences.core.preferencesOf
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Выключатели сбоя сервера и пропажи подгруппы отделены от «изменений», но
 * пока человек их не трогал, повторяют их.
 */
class NotifyFlagTest {

    @Test
    fun `не трогали — как у изменений`() {
        assertTrue(notifyFlag(own = null, changes = null))
        assertTrue(notifyFlag(own = null, changes = "1"))
        assertFalse(notifyFlag(own = null, changes = "0"))
    }

    @Test
    fun `тронули — своё`() {
        assertTrue(notifyFlag(own = "1", changes = "0"))
        assertFalse(notifyFlag(own = "0", changes = "1"))
    }

    @Test
    fun legacyMinutesAndExplicitSwitch() {
        val old = preferencesOf(KEY_NOTIFY_BEFORE to "25")
        assertTrue(old.notifyOn)
        assertEquals(25, old.reminderMinutes)
        val disabled = preferencesOf(KEY_NOTIFY_BEFORE to "25", KEY_NOTIFY_ON to "0")
        assertFalse(disabled.notifyOn)
        assertEquals(25, disabled.reminderMinutes)
        val absent = preferencesOf(KEY_NOTIFY_BEFORE to "0", KEY_NOTIFY_CHANGES to "0")
        assertFalse(absent.notifyOn)
        assertFalse(absent.notifyServer)
        assertFalse(absent.notifyGroupsGone)
        assertEquals(DEFAULT_NOTIFY_BEFORE, absent.reminderMinutes)
    }
}
