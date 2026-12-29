package ru.whensclass.data

/**
 * Как показывать названия предметов. Короткие имена приходят от службы (`sn`),
 * свои человек пишет в настройках — они живут на телефоне и важнее словаря.
 */
data class SubjectNames(
    val short: Boolean = false,
    val custom: Map<String, String> = emptyMap(),
) {
    private val bySubject = custom.takeIf { it.isNotEmpty() }?.entries?.associate { subjectKey(it.key) to it.value }

    fun text(lesson: LessonDto): String =
        (custom[lesson.subject] ?: bySubject?.get(subjectKey(lesson.subject)))?.let(::withoutCredit)
            ?: if (short) lesson.shortSubject?.let(::withCapital) ?: lesson.subject else lesson.subject
}

/**
 * Строка таблицы сокращений: один предмет — одна строка, даже если колледж пишет его с пометкой
 * («Экономика отрасли» и «Экономика отрасли ЗАЧЕТ»). Своё имя из строки пишется всем вариантам.
 */
internal data class SubjectLine(
    /** Полное имя для строки — без пометки таблицы. */
    val subject: String,
    /** Как предмет записан в таблице: по этим именам и сохраняется своё. */
    val variants: List<String>,
    /** Короткое имя службы для подсказки в поле. */
    val short: String?,
    val sourceId: String?,
)

internal data class SubjectCatalog(
    val sources: Map<String, String> = emptyMap(),
    val lines: List<SubjectLine> = emptyList(),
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

internal fun subjectSourceId(id: String, teacher: Boolean): String =
    if (teacher) "teacher:$id" else "group:$id"

internal fun rememberSubjectSources(
    previous: Map<String, Map<String, String?>>,
    schedules: Iterable<ScheduleDto>,
): Map<String, Map<String, String?>> = previous.toMutableMap().apply {
    schedules.forEach { schedule ->
        val source = subjectSourceId(schedule.groupId, schedule.isTeacher)
        val lessons = schedule.days.flatMap { it.lessons }.filterNot(schedule::isNeighbours)
        put(source, rememberSubjects(get(source).orEmpty(), lessons))
    }
}

internal fun subjectCatalog(
    sources: Map<String, String>,
    history: Map<String, Map<String, String?>>,
    legacy: Map<String, String?>,
    custom: Map<String, String>,
): SubjectCatalog {
    val active = sources.keys.associateWith { history[it].orEmpty() }
    val known = history.values.flatMap { it.keys }.mapTo(mutableSetOf(), ::subjectKey)
    active.values.forEach { subjects -> subjects.keys.forEach { known.remove(subjectKey(it)) } }
    // Убранная группа остаётся в истории, но её предметы не попадают в раздел старых записей.
    return SubjectCatalog(
        sources = sources,
        lines = subjectLines(
            active,
            legacy.filterKeys { subjectKey(it) !in known },
            custom.filterKeys { subjectKey(it) !in known },
        ),
    )
}

/** Источники идут в порядке предпочтения: своя группа, выбранные группы, старые записи. */
internal fun subjectLines(
    catalogs: Map<String, Map<String, String?>>,
    legacy: Map<String, String?> = emptyMap(),
    custom: Map<String, String> = emptyMap(),
): List<SubjectLine> {
    data class Variant(val title: String, val short: String?, val sourceId: String?)

    val variants = buildList {
        catalogs.forEach { (source, subjects) ->
            subjects.forEach { (title, short) -> add(Variant(title, short, source)) }
        }
        legacy.forEach { (title, short) -> add(Variant(title, short, null)) }
        custom.keys.forEach { add(Variant(it, null, null)) }
    }
    return variants.groupBy { subjectKey(it.title) }.values.map { group ->
        val first = group.first()
        val base = subjectBase(first.title)
        val preferred = group.filter { it.sourceId == first.sourceId }
        SubjectLine(
            subject = base,
            variants = group.map { it.title }.distinct(),
            short = preferred.firstOrNull { it.title == base }?.short
                ?: preferred.firstNotNullOfOrNull { it.short },
            sourceId = first.sourceId,
        )
    }.sortedBy { it.subject.lowercase() }
}

/** Словарь приходит строчными («физра», «адм. право»): в карточке — с заглавной, как обычный текст. */
private fun withCapital(name: String): String = name.replaceFirstChar { it.uppercase() }
