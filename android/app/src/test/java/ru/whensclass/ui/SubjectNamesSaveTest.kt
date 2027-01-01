package ru.whensclass.ui

import java.io.File
import org.junit.Assert.assertTrue
import org.junit.Test

/** Сохранение названий сразу обновляет виджеты и напоминания. Тест проверяет исходник без запуска Compose. */
class SubjectNamesSaveTest {

    @Test
    fun `сохранение имён перерисовывает виджеты и переставляет напоминания`() {
        val lines = File("src/main/java/ru/whensclass/ui/App.kt").readLines()
        // Оба способа сохранения должны обновить виджеты и напоминания.
        listOf("setShortSubjects(", "setSubjectShorts(").forEach { call ->
            val at = lines.indexOfFirst { call in it }
            assertTrue("в App.kt нет $call", at >= 0)
            val after = lines.drop(at).take(8).joinToString("\n")
            assertTrue("$call без redrawWidgets()", "redrawWidgets()" in after)
            assertTrue("$call без LessonAlarms.reschedule", "LessonAlarms.reschedule" in after)
        }
    }
}
