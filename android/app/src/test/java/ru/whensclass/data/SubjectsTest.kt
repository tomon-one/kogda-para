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
        val lines = subjectLines(mapOf("своя" to rememberSubjects(emptyMap(), lessons)))
        assertEquals(listOf("Физика", "Экономика отрасли"), lines.map { it.subject })
        val economy = lines.first { it.subject == "Экономика отрасли" }
        // Своё имя из строки пишется обоим вариантам — они и записаны в ней поимённо.
        assertEquals(listOf("Экономика отрасли", "Экономика отрасли ЗАЧЕТ"), economy.variants)
        // В подсказке только название предмета, даже если в расписании есть один зачёт.
        assertEquals("экономика", economy.short)
        val history = rememberSubjects(emptyMap(), listOf(LessonDto(1, "История ЗАЧЕТ", shortSubject = "История (зачёт)")))
        val onlyMarked = subjectLines(mapOf("своя" to history))
        assertEquals("История", onlyMarked.single().subject)
        assertEquals("История", onlyMarked.single().short)
    }

    @Test
    fun `прошедший предмет и сохранённое своё имя остаются в редакторе`() {
        val previous = rememberSubjects(emptyMap(), listOf(LessonDto(1, "История (зачёт)", shortSubject = "История (зачёт)")))
        val history = rememberSubjects(previous, listOf(LessonDto(1, "Физика")))
        val lines = subjectLines(mapOf("своя" to history), custom = mapOf("География ЗАЧЕТ" to "Гео"))
        assertEquals(setOf("История", "Физика", "География"), lines.map { it.subject }.toSet())
        assertEquals("История", lines.first { it.subject == "История" }.short)
        assertTrue(LessonDto(1, "История (зачёт)").hasCredit)
        assertFalse(LessonDto(1, "Подготовка к зачёту").hasCredit)
        assertEquals("Гео", SubjectNames(custom = mapOf("География ЗАЧЕТ" to "Гео (зачёт)")).text(LessonDto(1, "География")))
    }

    @Test
    fun `общий английский берёт название и подсказку основной группы`() {
        val lines = subjectLines(
            linkedMapOf(
                "своя" to mapOf("Иностранный язык, Английский" to "англ. яз."),
                "другая" to mapOf("иностранный язык, английский ЗАЧЕТ" to "английский", "География" to null),
            ),
            legacy = mapOf("Административное право" to "адм. право"),
        ).associateBy { it.subject }
        val english = lines.getValue("Иностранный язык, Английский")
        assertEquals(3, lines.size)
        assertEquals("своя", english.sourceId)
        assertEquals("англ. яз.", english.short)
        assertEquals(listOf("Иностранный язык, Английский", "иностранный язык, английский ЗАЧЕТ"), english.variants)
        assertEquals("другая", lines.getValue("География").sourceId)
        assertEquals(null, lines.getValue("Административное право").sourceId)
    }

    @Test
    fun `подсказка общей пары не заимствуется из другой группы`() {
        val line = subjectLines(
            linkedMapOf("своя" to mapOf("Физика" to null), "другая" to mapOf("Физика" to "Физ.")),
            legacy = mapOf("Физика" to "Физика"),
        ).single()
        assertEquals("своя", line.sourceId)
        assertEquals(null, line.short)
    }

    @Test
    fun `предмет сохраняет источник после смены снимка и исчезает после удаления группы`() {
        fun schedule(id: String, vararg lessons: LessonDto) = ScheduleDto(
            groupId = id,
            groupName = id,
            generatedAt = "",
            days = listOf(DayDto(date = "2026-12-12", lessons = lessons.toList())),
        )
        val before = rememberSubjectSources(emptyMap(), listOf(
            schedule("main", plain, LessonDto(3, "Доклад", cancelled = 1)),
            schedule("extra", LessonDto(1, "География")),
        ))
        val history = rememberSubjectSources(before, listOf(schedule("main")))
        val all = linkedMapOf("group:main" to "Своя", "group:extra" to "Другая")
        val legacy = mapOf("География" to "гео", "История" to null)
        assertEquals(
            mapOf("География" to "group:extra", "История" to null, "Физика" to "group:main"),
            subjectCatalog(all, history, legacy, emptyMap()).lines.associate { it.subject to it.sourceId },
        )
        val removed = subjectCatalog(all - "group:extra", history, legacy, mapOf("География" to "Гео"))
        assertEquals(listOf("История", "Физика"), removed.lines.map { it.subject })
    }

    @Test
    fun `короткое имя с пометкой показывается как есть`() {
        val marked = LessonDto(number = 1, subject = "Экономика отрасли ЗАЧЕТ", shortSubject = "экономика (зачёт)")
        assertEquals("Экономика (зачёт)", SubjectNames(short = true).text(marked))
    }
}
