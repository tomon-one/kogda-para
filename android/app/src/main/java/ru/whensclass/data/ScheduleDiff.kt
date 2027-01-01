package ru.whensclass.data

/** Сравниваем занятия внутри каждого номера пары. У разных подгрупп в это время могут быть разные предметы. */
object ScheduleDiff {

    data class Change(val day: String, val text: String)

    /**
     * По умолчанию сравниваем расписания с одним id. При переименовании на сервере [sameSubject]
     * позволяет сравнить разные id. При смене выбора пользователем сравнение не нужно.
     */
    fun compare(old: ScheduleDto?, fresh: ScheduleDto, sameSubject: Boolean? = null): List<Change> {
        if (old == null) return emptyList()
        if (!(sameSubject ?: (old.groupId == fresh.groupId))) return emptyList()

        val changes = mutableListOf<Change>()
        val oldDays = old.days.associateBy { it.date }

        for (day in fresh.days) {
            val before = oldDays[day.date] ?: continue
            // Пропуск в одном из снимков дал бы ложную отмену или добавление пары.
            // У преподавателя исключаем только группы из `ug`.
            val unknown = unknownGroups(listOf(before, day), fresh.isTeacher) ?: continue
            val numbers = sortedSetOf<Int>().apply {
                before.lessons.forEach { add(it.number) }
                day.lessons.forEach { add(it.number) }
            }
            for (number in numbers) {
                val was = before.lessons.filter { it.number == number }
                val now = day.lessons.filter { it.number == number }
                if (!fresh.isTeacher) {
                    compareNumber(day.date, number, was, now, fresh, changes)
                    continue
                }
                // У общей пары изменение может касаться одной группы. Сравниваем группы по отдельности,
                // затем объединяем одинаковые сообщения (_per_group и _merge_groups в push/changes.py).
                val lines = mutableListOf<Change>()
                val wasOf = perGroup(was).filter { it.groups !in unknown }
                val nowOf = perGroup(now).filter { it.groups !in unknown }
                compareNumber(day.date, number, wasOf, nowOf, fresh, lines)
                changes += mergeGroups(lines, (wasOf + nowOf).mapNotNull { it.groups }.toSet())
            }
        }
        return changes
    }

    /** Группы без данных за день. null означает, что надо пропустить весь день. */
    private fun unknownGroups(days: List<DayDto>, teacher: Boolean): Set<String>? {
        val out = mutableSetOf<String>()
        for (day in days) {
            if (day.unread != UnreadDay.MISSING) continue
            if (!teacher || day.unreadGroups.isEmpty()) return null
            out += day.unreadGroups
        }
        return out
    }

    private fun perGroup(lessons: List<LessonDto>): List<LessonDto> = lessons.flatMap { lesson ->
        val groups = lesson.groups.orEmpty().split(",").map { it.trim() }.filter { it.isNotEmpty() }
        if (groups.isEmpty()) listOf(lesson) else groups.map { lesson.copy(groups = it) }
    }

    // Место групп в склеиваемой строке: такого знака в тексте пары не бывает.
    private const val SLOT = "\u0000"

    /**
     * Одинаковые изменения объединяем в одну строку со списком групп.
     * Имена сверяем с расписанием, поскольку в них бывают скобки, например «ФД(1)-926».
     */
    private fun mergeGroups(lines: List<Change>, groups: Set<String>): List<Change> {
        val merged = LinkedHashMap<Pair<String, String>, MutableList<String>>()
        val longestFirst = groups.sortedByDescending { it.length }
        for (line in lines) {
            val found = longestFirst.firstOrNull { " ($it)" in line.text }
            if (found == null) {
                merged.putIfAbsent(line.day to line.text, mutableListOf())
                continue
            }
            val key = line.text.replaceFirst(" ($found)", " ($SLOT)")
            merged.getOrPut(line.day to key) { mutableListOf() } += found
        }
        return merged.map { (key, groups) ->
            Change(key.first, if (groups.isEmpty()) key.second else key.second.replace(SLOT, groups.joinToString(", ")))
        }
    }

    /** У своей пары может быть явная подпись группы или отсутствовать подпись. */
    private fun groupsOf(lesson: LessonDto, fresh: ScheduleDto): Set<String> =
        (lesson.groups ?: fresh.groupName.takeIf { !fresh.isTeacher })
            ?.split(",")?.map { it.trim() }?.filter { it.isNotEmpty() }?.toSet().orEmpty()

    private fun norm(subject: String): String =
        subject.lowercase().map { if (it.isLetterOrDigit()) it else ' ' }.joinToString("")
            .split(' ').filter { it.isNotEmpty() }.joinToString(" ")

    private fun distance(a: String, b: String): Int {
        val row = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            var prev = row[0]
            row[0] = i
            for (j in 1..b.length) {
                val keep = row[j]
                row[j] = minOf(row[j] + 1, row[j - 1] + 1, prev + if (a[i - 1] == b[j - 1]) 0 else 1)
                prev = keep
            }
        }
        return row[b.length]
    }

    /**
     * Опечатки, регистр, сокращение составного названия и пометка зачёта не всегда означают замену.
     * Те же правила использует same_subject в server/src/whensclass/push/labels.py.
     */
    internal fun sameSubject(a: String, b: String): Boolean {
        if (a == b) return true
        val na = norm(a)
        val nb = norm(b)
        if (na == nb) return true
        if (withoutMark(na) == withoutMark(nb)) return true
        val headA = norm(a.substringBefore('/'))
        if (headA.isNotEmpty() && headA == norm(b.substringBefore('/'))) return true
        // Для длинных строк вычисление расстояния редактирования слишком затратно.
        if (maxOf(na.length, nb.length) > MAX_FUZZY || kotlin.math.abs(na.length - nb.length) > 2) return false
        return minOf(na.length, nb.length) >= 8 && distance(na, nb) <= 2
    }

    private const val MAX_FUZZY = 200

    // Пометка зачёта после типа пары («… (Пр) ЗАЧЕТ») остаётся в названии,
    // а пара та же.
    private val MARK = Regex(" (зачет|зачёт|зачеты|экзамен)$")

    private fun withoutMark(subject: String): String = subject.replace(MARK, "")

    /**
     * В предупреждении показываем хост, учитывая замену обратного слеша на прямой в браузере.
     * Если адрес разобрать не удалось, показываем его целиком.
     */
    internal fun urlHost(url: String): String =
        runCatching { java.net.URI(url.trim().replace('\\', '/')).host }.getOrNull() ?: url

    private fun compareNumber(
        day: String,
        number: Int,
        was: List<LessonDto>,
        now: List<LessonDto>,
        fresh: ScheduleDto,
        changes: MutableList<Change>,
    ) {
        // Группу указываем в скобках для преподавателя и для занятий других групп.
        fun whose(lesson: LessonDto): String = when {
            lesson.groups == null || lesson.groups == fresh.groupName && !fresh.isTeacher -> ""
            else -> " (${lesson.groups})"
        }
        fun say(text: String) = changes.add(Change(day, text))
        fun own(lesson: LessonDto) =
            !fresh.isTeacher && (lesson.groups == null || lesson.groups == fresh.groupName)
        // Одновременные занятия подгрупп различаем по предмету, а при совпадении — по преподавателю.
        val several = was.count(::own) > 1 || now.count(::own) > 1
        // Для одноимённых занятий подгрупп добавляем имя преподавателя.
        fun named(lesson: LessonDto): String {
            val twins = several && lesson.teachers.isNotEmpty() &&
                (was + now).any { it.subject == lesson.subject && it.teachers != lesson.teachers }
            return if (twins) "${lesson.subject}, ${lesson.teachers.first()}" else lesson.subject
        }
        // Подпись для сообщений без названия предмета, например «переехала».
        fun label(lesson: LessonDto) = if (several && own(lesson)) " (${named(lesson)})" else whose(lesson)
        fun groups(lesson: LessonDto) = groupsOf(lesson, fresh)
        // Разделение группы на подгруппы само по себе не меняет занятие.
        fun related(a: String, b: String) = a == b || b.startsWith("$a/") || a.startsWith("$b/")
        fun covered(group: String, among: Set<String>) = among.any { related(group, it) }
        fun overlap(a: LessonDto, b: LessonDto) = groups(a).any { covered(it, groups(b)) }
        // Только эти группы записи — в её порядке.
        fun listed(lesson: LessonDto, keep: Set<String>) =
            lesson.groups.orEmpty().split(",").map { it.trim() }.filter { it in keep }.joinToString(", ")
        // Для общей пары у преподавателя отмечаем только группы, которые добавились или выбыли.
        val beforeGroups = was.flatMap { groups(it) }.toSet()
        val afterGroups = now.flatMap { groups(it) }.toSet()

        // Прежние занятия, которым ещё не найдено соответствие.
        val unmatched = was.toMutableList()
        // Прежняя пара осталась в новом листе как была (не замена).
        fun keptAsIs(old: LessonDto) = now.any {
            it.replaces == null && it.subject == old.subject && it.teachers == old.teachers && it.room == old.room
        }

        // Замену по пометке «вместо: X» показываем одной строкой, чтобы в свёрнутом уведомлении она не выглядела лишней парой.
        val replaced = mutableSetOf<LessonDto>()
        for (lesson in now) {
            val instead = lesson.replaces ?: continue
            if (lesson.isCancelled || was.any { it.subject == lesson.subject }) continue
            // Из двух пар с этим названием заменили ту, у которой в новом листе нет точной копии.
            var index = unmatched.indexOfFirst { it.subject == instead && !keptAsIs(it) }
            if (index < 0) index = unmatched.indexOfFirst { it.subject == instead }
            if (index < 0) index = unmatched.indexOfFirst { sameSubject(it.subject, instead) }
            if (index < 0) continue
            val old = unmatched.removeAt(index)
            replaced += lesson
            // Стрелкой, а не «вместо»: названия предметов не склоняются сами.
            say("замена $number пары${whose(lesson)}: ${named(old)} → ${lesson.subject}")
        }

        for (lesson in now) {
            if (lesson in replaced) continue
            // При совпадении предмета сначала ищем тот же набор групп, затем частичное пересечение.
            // При нескольких совпадениях учитываем преподавателя и кабинет.
            // Так объединение или разделение групп не приведёт к ложному сообщению об отмене.
            var index = unmatched.withIndex()
                .filter { (_, it) -> it.subject == lesson.subject && groups(it) == groups(lesson) }
                .minWithOrNull(
                    compareBy({ it.value.teachers != lesson.teachers }, { it.value.room != lesson.room }, { it.index }),
                )?.index ?: -1
            if (index < 0) index = unmatched.indexOfFirst {
                it.subject == lesson.subject && overlap(it, lesson)
            }
            // У преподавателя один предмет у разных групп может означать разные занятия.
            if (index < 0 && !fresh.isTeacher) index = unmatched.indexOfFirst { it.subject == lesson.subject }
            // Та же пара под чуть другим названием — у тех же групп (у
            // преподавателя — пересекающихся) и с тем же преподавателем.
            if (index < 0) index = unmatched.indexOfFirst {
                sameSubject(it.subject, lesson.subject) && overlap(it, lesson) && it.teachers == lesson.teachers
            }
            if (index < 0) {
                // Если общую запись разделили, сообщаем только об отмене или восстановлении занятия.
                val source = was.firstOrNull { it.subject == lesson.subject && overlap(it, lesson) }
                    ?: was.firstOrNull { it.subject == lesson.subject }?.takeIf { !fresh.isTeacher }
                when {
                    source != null && !source.isCancelled && lesson.isCancelled ->
                        say("отменили $number пару${whose(lesson)}: ${lesson.subject}")
                    source != null && source.isCancelled && !lesson.isCancelled ->
                        say("вернули $number пару${whose(lesson)}: ${lesson.subject}")
                    source != null -> Unit
                    // Пришла сразу отменённой под другим названием — отмена, а не «добавилась».
                    lesson.isCancelled ->
                        say("отменили $number пару${whose(lesson)}: ${lesson.subject}")
                    else -> say("добавилась $number пара${whose(lesson)}: ${lesson.subject}")
                }
                continue
            }
            val previous = unmatched.removeAt(index)
            // При замене преподавателя подгруппе проще узнать свою пару по прежней подписи.
            val tag = label(previous)
            if (fresh.isTeacher) {
                val added = groups(lesson).filterNot { covered(it, beforeGroups) }.toSet()
                if (added.isNotEmpty()) say("добавилась $number пара (${listed(lesson, added)}): ${lesson.subject}")
                val left = groups(previous).filterNot { covered(it, afterGroups) }.toSet()
                if (left.isNotEmpty()) say("убрали $number пару (${listed(previous, left)}): ${previous.subject}")
            }
            when {
                !previous.isCancelled && lesson.isCancelled ->
                    say("отменили $number пару${whose(lesson)}: ${named(previous)}")

                previous.isCancelled && !lesson.isCancelled ->
                    say("вернули $number пару${whose(lesson)}: ${named(previous)}")

                // Онлайн — состояние пары, а не наличие ссылки: её часто дописывают позже.
                !previous.isOnline && lesson.isOnline -> say("$number пара$tag стала онлайн")

                previous.isOnline && !lesson.isOnline -> say("$number пара$tag снова очная")

                // Замена преподавателя при том же предмете; пустой новый список — не замена:
                // преподавателей вписывают позже.
                lesson.teachers.isNotEmpty() && previous.teachers != lesson.teachers ->
                    say("у $number пары$tag другой преподаватель: ${lesson.teachers.joinToString(", ")}")
            }
            // Смену кабинета проверяем отдельно, чтобы сообщить о ней и при смене преподавателя.
            if (!lesson.isCancelled && lesson.room != null && previous.room != lesson.room) {
                when {
                    lesson.isOnline -> say("у $number пары$tag онлайн-комната ${lesson.room}")
                    else -> {
                        // «в каб. 355», а не «в 355»: голое число читается как номер пары.
                        val place = ru.whensclass.widget.roomLabel(lesson.room) ?: lesson.room
                        say(if (place.startsWith("каб.")) "$number пара$tag переехала в $place"
                            else "$number пара$tag переехала: $place")
                    }
                }
            }
            // Ссылка — тоже своей проверкой: по ней идут на занятие.
            val url = lesson.url
            when {
                url == previous.url -> Unit
                url == null -> say("у $number пары$tag убрали ссылку")
                !isKnownWebinar(url) ->
                    say("у $number пары$tag ${if (previous.url == null) "появилась" else "сменилась"} " +
                        "ссылка — чужой адрес: ${urlHost(url)}")
                previous.url == null -> say("у $number пары$tag появилась ссылка")
                else -> say("у $number пары$tag сменилась ссылка")
            }
        }

        unmatched.forEach { gone ->
            if (fresh.isTeacher && gone.groups != null) {
                // Если группы остались на том же предмете, их записи просто объединились.
                val kept = now.filter { sameSubject(it.subject, gone.subject) }.flatMap { groups(it) }.toSet()
                val left = groups(gone).filterNot { covered(it, kept) }.toSet()
                if (left.isNotEmpty()) say("убрали $number пару (${listed(gone, left)}): ${gone.subject}")
                return@forEach
            }
            // Объединение разных групп не меняет расписание. У совпадающих групп могла исчезнуть часть пары.
            if (now.any { it.subject == gone.subject && groups(it) != groups(gone) }) return@forEach
            say("убрали $number пару${whose(gone)}: ${named(gone)}")
        }
    }
}
