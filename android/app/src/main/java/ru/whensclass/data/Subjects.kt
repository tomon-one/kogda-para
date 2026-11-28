package ru.whensclass.data

/**
 * Как показывать названия предметов. Короткие имена приходят от службы (`sn`),
 * свои человек пишет в настройках — они живут на телефоне и важнее словаря.
 */
data class SubjectNames(
    val short: Boolean = false,
    val custom: Map<String, String> = emptyMap(),
) {
    private val bySubject = custom.entries.associate { subjectKey(it.key) to it.value }

    fun text(lesson: LessonDto): String =
        (custom[lesson.subject] ?: bySubject[subjectKey(lesson.subject)])?.let(::withoutCredit)
            ?: if (short) lesson.shortSubject?.let(::withCapital) ?: lesson.subject else lesson.subject
}

/**
 * Строка таблицы сокращений: один предмет — одна строка, даже если колледж пишет его с пометкой
 * («Экономика отрасли» и «Экономика отрасли ЗАЧЕТ»). Своё имя из строки пишется всем вариантам.
 */
data class SubjectLine(
    /** Полное имя для строки — без пометки таблицы. */
    val subject: String,
    /** Как предмет записан в таблице: по этим именам и сохраняется своё. */
    val variants: List<String>,
    /** Короткое имя службы для подсказки в поле. */
    val short: String?,
)

// Пометка после названия — свойство пары, а не другого предмета (как у службы).
private val CREDIT_MARK = Regex("""\s+(?:\(зач[её]ты?\)|зач[её]ты?)\s*$""", RegexOption.IGNORE_CASE)
private val EXAM_MARK = Regex("""\s+экзамен\s*$""", RegexOption.IGNORE_CASE)

fun withoutCredit(subject: String): String = subject.replace(CREDIT_MARK, "").trim()

val LessonDto.hasCredit: Boolean get() = CREDIT_MARK.containsMatchIn(subject) ||
    shortSubject?.let(CREDIT_MARK::containsMatchIn) == true

private fun subjectBase(subject: String): String = withoutCredit(subject).replace(EXAM_MARK, "").trim()

/** Ключ строки: полное имя без пометки, строчными. «Экономика отрасли» и «… ЗАЧЕТ» — один ключ. */
private fun subjectKey(subject: String): String = subjectBase(subject).lowercase()

internal fun rememberSubjects(previous: Map<String, String?>, lessons: List<LessonDto>): Map<String, String?> =
    previous.toMutableMap().apply {
        lessons.forEach { lesson ->
            if (!lesson.isCancelled && (lesson.shortSubject != null || lesson.subject !in this)) {
                put(lesson.subject, lesson.shortSubject?.let(::withoutCredit))
            }
        }
    }

/** Строки таблицы сокращений: предметы из расписания, по одной строке на предмет. */
fun subjectLines(
    lessons: List<LessonDto>,
    catalog: Map<String, String?> = emptyMap(),
    custom: Map<String, String> = emptyMap(),
): List<SubjectLine> {
    val subjects = rememberSubjects(catalog, lessons).toMutableMap()
    custom.keys.forEach { subjects.putIfAbsent(it, null) }
    return subjects.entries.groupBy { subjectKey(it.key) }.values.map { group ->
        val variants = group.map { it.key }
        val base = subjectBase(variants.first())
        SubjectLine(
            subject = base,
            variants = variants,
            short = subjects[base] ?: group.firstNotNullOfOrNull { it.value },
        )
    }.sortedBy { it.subject.lowercase() }
}

/** Словарь приходит строчными («физра», «адм. право»): в карточке — с заглавной, как обычный текст. */
private fun withCapital(name: String): String = name.replaceFirstChar { it.uppercase() }
