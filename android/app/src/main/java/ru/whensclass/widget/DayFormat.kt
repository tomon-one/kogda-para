package ru.whensclass.widget

import ru.whensclass.data.LessonDto
import ru.whensclass.data.STATUS_EDITING
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

private val RU = Locale.forLanguageTag("ru")
private val TIME = DateTimeFormatter.ofPattern("HH:mm", RU)
private val DAY_DATE = DateTimeFormatter.ofPattern("EEE, d MMMM", RU)
private val WEEK_DAY = DateTimeFormatter.ofPattern("EEE, d MMM", RU)
private val DATE_TIME = DateTimeFormatter.ofPattern("d MMMM, HH:mm", RU)
private val DAY_FORMAT = DateTimeFormatter.ofPattern("d MMMM, EEEE", RU)
private val SHORT_DAY = DateTimeFormatter.ofPattern("d MMMM", RU)

/**
 * Пояс колледжа. Сетка звонков и дни листа — по Новосибирску, сравнивать их надо с тамошним
 * «сейчас», а не с часами телефона (у студента онлайн-пары в другом поясе). Моменты вроде
 * «проверено в 17:00» — по часам телефона.
 */
val COLLEGE_ZONE: ZoneId = ZoneId.of("Asia/Novosibirsk")

fun collegeNow(): LocalDateTime = LocalDateTime.now(COLLEGE_ZONE)

fun collegeToday(): LocalDate = LocalDate.now(COLLEGE_ZONE)

// Пропускаем время разбора и распределяем клиентов общего Wi-Fi по разным секундам.
internal val refreshOffset = kotlin.random.Random.nextInt(15, 45)

internal fun refreshDue(
    bells: Map<String, List<String>>, now: LocalDateTime, last: Long, offset: Int,
): Boolean {
    val minute = Math.floorDiv(now.toLocalTime().toSecondOfDay() - offset, 60)
    if (minute < 6 * 60) return false
    var slot = minute - minute % 20
    for (range in bells.values) {
        val start = parseTime(range.firstOrNull())?.toSecondOfDay()?.div(60) ?: continue
        for (delta in listOf(-20, -10, -5, 0, 5, 10)) {
            if (start + delta in (slot + 1)..minute) slot = start + delta
        }
    }
    val planned = millisOf(now.toLocalDate().atStartOfDay().plusMinutes(slot.toLong()))
    // checked меняется в начале разбора, поэтому дожидаемся и возможного повтора службы.
    val due = planned + offset * 1000L
    val ms = millisOf(now)
    return last > ms || last < due || (last < due + 120_000L && ms >= due + 120_000L) ||
        ms - last >= 5 * 60_000L
}

/**
 * Ближайший момент, когда содержимое меняется само: звонок сегодня позже `now` или полночь с минутой.
 * Полночь — ближайшие 00:01, а не завтрашние: иначе будильник из первой минуты суток перешагнул бы их.
 */
fun nextTick(bells: Map<String, List<String>>, now: LocalDateTime): LocalDateTime {
    val midnight = now.toLocalDate().atTime(LocalTime.of(0, 1))
        .let { if (it.isAfter(now)) it else it.plusDays(1) }
    val bell = bells.values.flatten()
        .mapNotNull { runCatching { LocalTime.parse(it) }.getOrNull() }
        .map { now.toLocalDate().atTime(it) }
        .filter { it.isAfter(now) }
        .minOrNull()
    return listOfNotNull(bell, midnight).min()
}

/**
 * «сегодня», «завтра» или «вчера»; иначе null. Одно правило на заголовок дня, виджет и чипы
 * кабинетов: считавшие сами расходились с подсветкой в первые минуты после полуночи.
 */
fun dayPrefix(day: LocalDate, today: LocalDate = collegeToday()): String? = when (day) {
    today -> "сегодня"
    today.plusDays(1) -> "завтра"
    today.minusDays(1) -> "вчера"
    else -> null
}

/** Короткая подпись дня для виджета: «сегодня, 7 сентября», «пт, 11 сентября». */
fun formatDayTitleShort(day: LocalDate, today: LocalDate = collegeToday()): String {
    val prefix = dayPrefix(day, today)
    if (prefix != null) return "$prefix, " + day.format(SHORT_DAY)
    return formatDayDate(day)
}

/** Подпись дня в недельном виджете: «пн, 8 сент.». */
fun formatWeekDay(day: LocalDate): String =
    day.format(WEEK_DAY)

/** Заголовок недельного виджета: «Неделя 7–12 сент.». Месяц пишем один раз, если неделя его не пересекает. */
fun formatWeekRange(from: LocalDate, to: LocalDate): String {
    val month = DateTimeFormatter.ofPattern("MMM", RU)
    // В субботу и в последний день листа виден один день: «12–12 сент.» читается как опечатка.
    if (from == to) return "Неделя, ${from.dayOfMonth} ${from.format(month)}"
    return if (from.month == to.month) {
        "Неделя ${from.dayOfMonth}–${to.dayOfMonth} ${to.format(month)}"
    } else {
        "Неделя ${from.dayOfMonth} ${from.format(month)} – ${to.dayOfMonth} ${to.format(month)}"
    }
}

/** Дни пересдачи: «16 октября, пятница», «12–23 октября», «28 октября – 3 ноября». */
fun formatDayRange(from: LocalDate, to: LocalDate): String = when {
    from == to -> from.format(DAY_FORMAT)
    from.month == to.month -> "${from.dayOfMonth}–" + to.format(SHORT_DAY)
    else -> from.format(SHORT_DAY) + " – " + to.format(SHORT_DAY)
}

fun formatDayTitle(day: LocalDate, today: LocalDate = collegeToday()): String {
    // «Вчера» помогает: прошедшие дни остаются в списке, и их надо отличать с одного взгляда.
    val prefix = dayPrefix(day, today)
    val date = day.format(DAY_FORMAT)
    return if (prefix != null) "$prefix, $date" else date
}

/**
 * «Проверено», а не «обновлено»: время ставится при каждой удачной проверке, а «обновлено» над
 * плашкой сбоя обманывало бы.
 */
fun formatFetchedAt(millis: Long): String =
    if (millis <= 0) "ещё не проверялось" else "проверено " + checkedAt(millis)

/**
 * Когда проверено: сегодня — «в 19:38», вчера — «вчера в 19:38», раньше — «5 сентября в 19:38».
 * [bare] — без «в» перед сегодняшним часом: «Последняя проверка на сервере: 19:38».
 */
private fun checkedAt(millis: Long, bare: Boolean = false): String {
    val moment = LocalDateTime.ofInstant(Instant.ofEpochMilli(millis), ZoneId.systemDefault())
    val time = moment.format(TIME)
    return when (moment.toLocalDate()) {
        LocalDate.now() -> if (bare) time else "в $time"
        LocalDate.now().minusDays(1) -> "вчера в $time"
        else -> moment.format(DateTimeFormatter.ofPattern("d MMMM в HH:mm", RU))
    }
}

/**
 * Строка о службе под названием группы: читает ли она таблицу и когда читала. null — сказать
 * нечего (сервер не отвечает телефону или сборка не та), и тогда остаётся время проверки телефона.
 * Путать их нельзя: `checked` — часы службы, `fetchedAt` — телефона.
 */
fun serviceLine(
    status: String,
    checkedIso: String?,
    sinceIso: String?,
    today: LocalDate = LocalDate.now(),
): String? = when (status) {
    "ok" -> checkedIso
        ?.let { runCatching { Instant.parse(it).toEpochMilli() }.getOrNull() }
        ?.takeIf { it > 0 }
        ?.let { "Последняя проверка на сервере: " + checkedAt(it, bare = true) }
    STATUS_EDITING -> sinceIso?.let { sinceShort(it, today) }?.let { "Колледж правит таблицу " + it }
    "stale" -> sinceIso?.let { sinceShort(it, today) }?.let { "Сервер не читает таблицу " + it }
    else -> null
}

/** «с 13:00», «со вчерашнего дня», «с 5 сентября» — начало сбоя коротко, для шапки. */
fun sinceShort(iso: String, today: LocalDate = LocalDate.now()): String? {
    val since = runCatching { Instant.parse(iso) }.getOrNull() ?: return null
    val local = LocalDateTime.ofInstant(since, ZoneId.systemDefault())
    return when (local.toLocalDate()) {
        today -> "с " + local.format(TIME)
        today.minusDays(1) -> "со вчерашнего дня"
        else -> "с " + local.format(SHORT_DAY)
    }
}

/** «вс, 27 сентября» — день без «сегодня» и «завтра»: уведомления висят и после полуночи. */
fun formatDayDate(day: LocalDate): String = day.format(DAY_DATE)

/**
 * То же время, но коротко — для шапки виджета: «19:12», «вчера 21:40», «5 сен».
 * [nowMillis] виджеты передают из корня: вложенную шапку, читающую часы сама, Compose пропускает, и время замирает.
 */
fun formatFetchedShort(millis: Long, nowMillis: Long = System.currentTimeMillis()): String {
    if (millis <= 0) return "—"
    val zone = ZoneId.systemDefault()
    val moment = LocalDateTime.ofInstant(Instant.ofEpochMilli(millis), zone)
    val today = LocalDateTime.ofInstant(Instant.ofEpochMilli(nowMillis), zone).toLocalDate()
    val time = moment.format(TIME)
    return when (moment.toLocalDate()) {
        today -> time
        today.minusDays(1) -> "вчера $time"
        else -> moment.format(DateTimeFormatter.ofPattern("d MMM", RU))
    }
}

/** Момент `now` в миллисекундах — для шапок виджетов, которые получают время колледжа. */
fun millisOf(now: LocalDateTime): Long = now.atZone(COLLEGE_ZONE).toInstant().toEpochMilli()

fun parseTime(value: String?): LocalTime? =
    value?.let { runCatching { LocalTime.parse(it) }.getOrNull() }

/**
 * Номер пары, которая идёт в момент `now`, — по сетке звонков с сервера; пока сетка неизвестна, подсвечивать нечего.
 * Момент передаётся снаружи: Compose пропускает функции без изменившихся параметров, и внутренние часы стояли бы.
 */
fun currentLessonNumber(
    bells: Map<String, List<String>>,
    day: LocalDate,
    now: LocalDateTime,
): Int? {
    if (bells.isEmpty() || day != now.toLocalDate()) return null
    val time = now.toLocalTime()
    return bells.entries.firstNotNullOfOrNull { (number, range) ->
        val start = parseTime(range.getOrNull(0))
        val end = parseTime(range.getOrNull(1))
        if (start != null && end != null && time >= start && time <= end) {
            number.toIntOrNull()
        } else {
            null
        }
    }
}

/** Только начало пары: «09:00». Для виджета, где на диапазон нет ширины. */
fun lessonStart(bells: Map<String, List<String>>, number: Int): String? =
    bells[number.toString()]?.getOrNull(0)

fun lessonTime(bells: Map<String, List<String>>, number: Int): String? {
    val range = bells[number.toString()] ?: return null
    val start = range.getOrNull(0) ?: return null
    val end = range.getOrNull(1) ?: return start
    return "$start–$end"
}

/** Названия пар одного номера без повторов: у преподавателя одна пара в двух залах — две записи. */
fun distinctSubjects(
    lessons: List<LessonDto>,
    names: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
): List<String> =
    lessons.map { names.text(it).trim(' ', '.') }.distinctBy { it.lowercase() }

/**
 * Тихая пометка календарного графика у дня с парами: «сессия», «каникулы», «практика».
 * У дня без пар её не надо: там график говорит сама строка дня, и метка повторила бы её.
 */
internal fun stateNote(state: ru.whensclass.data.DayState?, hasLessons: Boolean): String? =
    if (hasLessons) state?.let { ru.whensclass.ui.stateWord(it) } else null

/**
 * Названия пар одного номера в одну строку: общая часть один раз —
 * «Иностранный язык: немецкий / английский» (_join_subjects в push/changes.py).
 */
fun joinSubjects(names: List<String>): String {
    val head = names.firstOrNull()?.substringBefore(", ", "").orEmpty()
    val shared = names.size > 1 && head.isNotEmpty() && names.all { it.startsWith("$head, ") }
    return if (shared) head + ": " + names.joinToString(" / ") { it.removePrefix("$head, ") }
    else names.joinToString(" / ")
}

/** Расшифровка сокращений типа занятия из таблицы. Незнакомое оставляем как есть: колледж может завести новое. */
fun kindName(kind: String?): String? = when (kind?.trim()?.lowercase()) {
    null, "" -> null
    "лек" -> "Лекция"
    "пр" -> "Практика"
    "лаб" -> "Лабораторная"
    "сем" -> "Семинар"
    "конс" -> "Консультация"
    "экз" -> "Экзамен"
    "зач" -> "Зачёт"
    "диф.зач" -> "Диф. зачёт"
    "курс.р." -> "Курсовая"
    else -> kind
}

/** «онлайн» или «онлайн · 12»: колледж раздаёт нумерованные онлайн-комнаты. Это не кабинет, «каб.» не приписывается. */
fun onlineLabel(lesson: LessonDto): String =
    lesson.room?.trim()?.takeIf { it.isNotEmpty() }?.let { "онлайн · $it" } ?: "онлайн"

/** Подпись аудитории: к голому номеру дописываем «каб.»; названия вроде «Спортзал Б.Хмельницкого 2» — как есть. */
fun roomLabel(room: String?): String? {
    val text = room?.trim().orEmpty()
    if (text.isEmpty()) return null
    val looksLikeNumber = text.length <= 8 && text.all { it.isDigit() || it in "/-.абвгАБВГ" }
    return if (looksLikeNumber) "каб. $text" else text
}

/** «Нечаев Сергей Алексеевич» -> «Нечаев»: для строки, где место на исходе. Однофамильцев в колледже нет. */
fun surnameOnly(fullName: String): String =
    fullName.trim().split(" ").firstOrNull()?.takeIf { it.isNotEmpty() } ?: fullName

/** «Нечаев Сергей Алексеевич» -> «Нечаев С. А.»: иначе не влезает в строку. */
fun shortenName(fullName: String): String {
    val parts = fullName.trim().split(" ").filter { it.isNotEmpty() }
    if (parts.size < 2) return fullName
    val initials = parts.drop(1).joinToString(" ") { "${it.first()}." }
    return "${parts.first()} $initials"
}

/** «3 ч 5 мин» — там, где место дорого: подписи кнопок и виджеты. */
fun formatDurationShort(minutes: Int): String = when {
    minutes < 60 -> "$minutes мин"
    minutes % 60 == 0 -> "${minutes / 60} ч"
    else -> "${minutes / 60} ч ${minutes % 60} мин"
}

/** «20 минут», «час», «3 часа 5 минут» — там, где место есть: уведомления. */
fun formatDurationLong(minutes: Int): String {
    val hours = minutes / 60
    val rest = minutes % 60
    val h = if (hours == 1) "час" else plural(hours, "час", "часа", "часов")
    // «Минуту» без числа звучит только само по себе («через минуту»); рядом с часами число нужно.
    val m = if (hours == 0 && rest == 1) "минуту" else plural(rest, "минуту", "минуты", "минут")
    return when {
        hours == 0 -> m
        rest == 0 -> h
        else -> "$h $m"
    }
}

/** Русский счёт: 1 минута, 2 минуты, 5 минут, 11 минут. */
fun plural(n: Int, one: String, few: String, many: String): String {
    val word = when {
        n % 100 in 11..14 -> many
        n % 10 == 1 -> one
        n % 10 in 2..4 -> few
        else -> many
    }
    return "$n $word"
}

/** «11 сентября, 11:00 — уже 2 дня»: с какого момента сервер лежит. Время приходит в UTC, показываем по телефону. */
fun formatSince(iso: String, now: Instant = Instant.now()): String {
    val since = runCatching { Instant.parse(iso) }.getOrNull() ?: return iso
    val local = LocalDateTime.ofInstant(since, ZoneId.systemDefault())
    val when_ = local.format(DATE_TIME)
    val minutes = Duration.between(since, now).toMinutes().coerceAtLeast(0)
    val ago = when {
        minutes < 60 -> plural(minutes.toInt().coerceAtLeast(1), "минуту", "минуты", "минут")
        minutes < 48 * 60 -> plural((minutes / 60).toInt(), "час", "часа", "часов")
        else -> plural((minutes / 60 / 24).toInt(), "день", "дня", "дней")
    }
    return "$when_ — уже $ago"
}

/** Начало сбоя без «уже N часов» — для уведомления: оно висит сутками. */
fun formatSinceMoment(iso: String): String {
    val since = runCatching { Instant.parse(iso) }.getOrNull() ?: return iso
    return LocalDateTime.ofInstant(since, ZoneId.systemDefault())
        .format(DATE_TIME)
}

/** Сколько пар — по номерам, не по записям: блок пополам даёт две записи одного номера. */
fun numbers(lessons: List<LessonDto>): Int = lessons.map { it.number }.distinct().size

/** «6 пар», «2 пары», «1 пара» — счёт занятий по-русски. */
fun pairsCount(count: Int): String = plural(count, "пара", "пары", "пар")

/** «ещё 2 пары» — о том, что не поместилось ниже списка, то есть впереди. */
fun morePairs(count: Int): String = "ещё " + plural(count, "пара", "пары", "пар")

/**
 * «Прошла 1 пара», «прошли 2 пары» — о том, что не поместилось выше списка; не «ещё», иначе обещало
 * бы пары впереди.
 */
fun passedPairs(count: Int): String {
    val verb = when {
        count % 100 in 11..14 -> "прошло"
        count % 10 == 1 -> "прошла"
        count % 10 in 2..4 -> "прошли"
        else -> "прошло"
    }
    return "$verb " + plural(count, "пара", "пары", "пар")
}
