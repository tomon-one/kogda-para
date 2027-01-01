package ru.whensclass.data

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Перед записью ответа [writeIfStillAsked] сверяет текущую роль, идентификатор и список групп. */
class SubjectTest {

    private val asked = Subject(teacher = false, id = "isp-924-1", extras = listOf("isp-924-2", "isp-924-3"))

    @Test
    fun `сменилась группа — ответ уже чужой`() {
        assertNotEquals(asked, asked.copy(id = "isp-924-2"))
    }

    @Test
    fun `сменилась роль — ответ уже чужой`() {
        // У группы и преподавателя могут совпасть идентификаторы.
        assertNotEquals(asked, asked.copy(teacher = true))
    }

    @Test
    fun `сменилась другая группа — ответ уже чужой`() {
        // Изменение набора дополнительных групп делает общий ответ неактуальным.
        assertNotEquals(asked, asked.copy(extras = listOf("isp-924-2", "isp-924-4")))
    }

    @Test
    fun `группу убрали или добавили — тоже смена`() {
        assertNotEquals(asked, asked.copy(extras = listOf("isp-924-2")))
        assertNotEquals(asked, asked.copy(extras = asked.extras + "isp-924-4"))
    }

    @Test
    fun `порядок групп — тоже часть выбора`() {
        // Порядок групп определяет их обозначения у пар.
        assertNotEquals(asked, asked.copy(extras = asked.extras.reversed()))
    }

    @Test
    fun `группу не выбрали вовсе — это не то же самое, что выбрали`() {
        assertNotEquals(asked, asked.copy(id = null))
    }

    @Test
    fun `чужой ответ не записывается, свой — записывается`() = runBlocking {
        val written = mutableListOf<String>()
        val stale = writeIfStillAsked(asked, { asked.copy(extras = emptyList()) }) {
            written += "чужое"
            "записано"
        }
        assertNull(stale)
        assertEquals(emptyList<String>(), written)

        val fresh = writeIfStillAsked(asked, { asked.copy() }) {
            written += "своё"
            "записано"
        }
        assertEquals("записано", fresh)
        assertEquals(listOf("своё"), written)
    }

    @Test
    fun `кто выбран, спрашивается в момент записи, а не заранее`() = runBlocking {
        // Перед записью ответа повторно проверяется выбранная группа.
        var now = asked
        val result = writeIfStillAsked(asked, { now }) { "записано" }
        assertEquals("записано", result)
        now = asked.copy(id = "isp-924-3")
        assertNull(writeIfStillAsked(asked, { now }) { "записано" })
    }
    @Test
    fun `своё сверяется без других групп`() = runBlocking {
        // Удаление дополнительной группы не мешает сохранить новое расписание основной.
        val removed = asked.copy(extras = listOf("isp-924-2"))
        assertEquals("записано", writeIfStillAsked(asked.own(), { removed.own() }) { "записано" })
        assertNull(writeIfStillAsked(asked.own(), { removed.copy(id = "isp-924-3").own() }) { "записано" })
    }
}
