package ru.whensclass.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Короткие названия предметов: что показывать и как читаются свои. */
class SubjectsTest {

    private val lesson = LessonDto(number = 1, subject = "Основы алгоритмизации и программирования", shortSubject = "алгоритмы")
    private val plain = LessonDto(number = 2, subject = "Физика")

    @Test
    fun `по умолчанию полное имя`() {
        assertEquals("Основы алгоритмизации и программирования", SubjectNames().text(lesson))
        assertEquals("Физика", SubjectNames().text(plain))
    }

    @Test
    fun `короткое — от службы, а без него полное`() {
        val names = SubjectNames(short = true)
        // Словарь отдаёт строчными; в карточке — с заглавной, как обычный текст.
        assertEquals("Алгоритмы", names.text(lesson))
        // Служба короткого не дала — показываем полное, а не пустое.
        assertEquals("Физика", names.text(plain))
    }

    @Test
    fun `своё важнее словаря и работает при выключенных коротких`() {
        val names = SubjectNames(short = true, custom = mapOf("Основы алгоритмизации и программирования" to "Алг"))
        assertEquals("Алг", names.text(lesson))
        val off = SubjectNames(short = false, custom = mapOf("Физика" to "Физ"))
        assertEquals("Физ", off.text(plain))
    }

    @Test
    fun `свои названия читаются из строк хранилища`() {
        assertEquals(
            mapOf("Основы алгоритмизации и программирования" to "алг", "Физика" to "Физ"),
            readShorts("Основы алгоритмизации и программирования\tалг\nФизика\tФиз"),
        )
        // Испорченные строки не ломают остальные: без таба или с пустым хвостом.
        assertEquals(mapOf("Физика" to "Физ"), readShorts("мусор\n\t\nФизика\tФиз\nЕщё\t"))
        assertEquals(emptyMap<String, String>(), readShorts(null))
    }

    @Test
    fun `предмет с пометкой ЗАЧЕТ — та же строка таблицы`() {
        val lessons = listOf(
            LessonDto(number = 1, subject = "Экономика отрасли", shortSubject = "экономика"),
            LessonDto(number = 2, subject = "Экономика отрасли ЗАЧЕТ", shortSubject = "экономика (зачёт)"),
            LessonDto(number = 3, subject = "Физика"),
        )
        val lines = subjectLines(lessons)
        assertEquals(listOf("Физика", "Экономика отрасли"), lines.map { it.subject })
        val economy = lines.first { it.subject == "Экономика отрасли" }
        // Своё имя из строки пишется обоим вариантам — они и записаны в ней поимённо.
        assertEquals(listOf("Экономика отрасли", "Экономика отрасли ЗАЧЕТ"), economy.variants)
        // В подсказке только название предмета, даже если в расписании есть один зачёт.
        assertEquals("экономика", economy.short)
        val onlyMarked = subjectLines(listOf(LessonDto(1, "История ЗАЧЕТ", shortSubject = "История (зачёт)")))
        assertEquals("История", onlyMarked.single().subject)
        assertEquals("История", onlyMarked.single().short)
    }

    @Test
    fun `прошедший предмет и сохранённое своё имя остаются в редакторе`() {
        val previous = rememberSubjects(emptyMap(), listOf(LessonDto(1, "История (зачёт)", shortSubject = "История (зачёт)")))
        val lines = subjectLines(listOf(LessonDto(1, "Физика")), previous, mapOf("География ЗАЧЕТ" to "Гео"))
        assertEquals(setOf("История", "Физика", "География"), lines.map { it.subject }.toSet())
        assertEquals("История", lines.first { it.subject == "История" }.short)
        assertTrue(LessonDto(1, "История (зачёт)").hasCredit)
        assertFalse(LessonDto(1, "Подготовка к зачёту").hasCredit)
        assertEquals("Гео", SubjectNames(custom = mapOf("География ЗАЧЕТ" to "Гео (зачёт)")).text(LessonDto(1, "География")))
    }

    @Test
    fun `короткое имя с пометкой показывается как есть`() {
        val marked = LessonDto(number = 1, subject = "Экономика отрасли ЗАЧЕТ", shortSubject = "экономика (зачёт)")
        assertEquals("Экономика (зачёт)", SubjectNames(short = true).text(marked))
    }
}
