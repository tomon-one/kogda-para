package ru.whensclass.widget

import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import ru.whensclass.data.widgetCheckCovered

/**
 * Перерисовка виджетов — только через [redrawWidgets] и KEY_TICK: голый
 * updateAll при живой сессии виджета ничего не перерисовывает, а вернуть его
 * легко одной строкой.
 */
class RedrawGuardTest {

    @Test
    fun `только свежий ответ после запроса виджета заменяет вторую проверку`() {
        assertTrue(widgetCheckCovered(1_000, 1_500, 3_000))
        assertTrue(widgetCheckCovered(1_000, 1_000, 11_000))
        assertFalse(widgetCheckCovered(1_000, 0, 3_000))
        assertFalse(widgetCheckCovered(1_000, 999, 3_000))
        assertFalse(widgetCheckCovered(1_000, 1_000, 11_001))
        assertFalse(widgetCheckCovered(1_000, 3_001, 3_000))
    }

    @Test
    fun `при выходе из расписания накопленные тики дают одну перерисовку`() {
        val updates = WidgetUpdates()
        assertFalse(updates.deferRedraw())
        assertFalse(updates.cover(true))
        repeat(3) { assertTrue(updates.deferRedraw()) }
        assertFalse(updates.cover(true))
        assertTrue(updates.cover(false))
        assertFalse(updates.cover(false))
        assertFalse(updates.deferRedraw())
    }

    @Test
    fun `живая сессия получает последний снимок при возврате на рабочий стол`() = runBlocking {
        val updates = WidgetUpdates()
        val states = MutableStateFlow(1)
        val rendered = mutableListOf<Int>()
        val session = launch(Dispatchers.Unconfined) { updates.visible(states).toList(rendered) }
        updates.cover(true)
        states.value = 2
        states.value = 3
        assertEquals(listOf(1), rendered)
        assertFalse(updates.cover(false))
        updates.cover(true)
        updates.cover(false)
        states.value = 4
        session.cancelAndJoin()
        assertEquals(listOf(1, 3, 4), rendered)
    }

    @Test
    fun `нигде в коде нет голого updateAll`() {
        val main = File("src/main/java")
        val offenders = main.walkTopDown()
            .filter { it.extension == "kt" }
            .flatMap { file ->
                file.readLines().mapIndexedNotNull { index, line ->
                    val code = line.substringBefore("//")
                    if ("updateAll(" in code || "import androidx.glance.appwidget.updateAll" in code) {
                        "${file.name}:${index + 1}"
                    } else {
                        null
                    }
                }
            }
            .toList()
        assertEquals(emptyList<String>(), offenders)
    }
}
