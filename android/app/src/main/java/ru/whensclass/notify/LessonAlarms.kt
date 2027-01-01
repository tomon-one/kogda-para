package ru.whensclass.notify

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import java.time.LocalDate
import java.time.LocalDateTime
import ru.whensclass.widget.parseTime
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import ru.whensclass.AppContainer
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.isKnownWebinar
import ru.whensclass.widget.distinctSubjects
import ru.whensclass.widget.joinSubjects
import ru.whensclass.widget.kindName
import ru.whensclass.widget.roomLabel

/**
 * Напоминания «скоро пара». Будильники переставляются после каждого обновления и срабатывания,
 * поэтому держим их только на ближайшие пары.
 */
object LessonAlarms {

    /** Ограничение числа одновременно запланированных напоминаний. */
    private const val MAX_ALARMS = 8

    fun reschedule(context: Context) {
        val app = context.applicationContext
        CoroutineScope(Dispatchers.Default).launch { rescheduleNow(app) }
    }

    /** Приёмник ждёт завершения через `goAsync`, чтобы система не завершила процесс до переноса будильников. */
    suspend fun rescheduleNow(context: Context, receivedKey: String? = null) {
        val app = context.applicationContext
        val store = AppContainer.store(app)
        // Вечерняя сводка — своя настройка: переставляется и тогда, когда напоминаний нет.
        Digest.rescheduleNow(app)
        val minutes = store.notifyBeforeMinutes()
        cancelAll(app)
        if (minutes <= 0) {
            Notifications.lessonGone(app)
            return
        }

        val state = store.widgetState()
        // Для исчезнувшей группы сохранённое расписание может быть неактуальным.
        if (state.gone || state.schedule == null) {
            Notifications.lessonGone(app)
            return
        }
        val schedule = state.schedule
        val now = ru.whensclass.widget.collegeNow()
        val shown = Notifications.shownLessonKey(app)
        // Пока будильник ждал доставки, пару могли отменить, перенести или сменить кабинет.
        val due = receivedKey?.let { currentAlarm(schedule, it, minutes, state.subjects) }
            ?.takeIf { !now.isBefore(it.at) && it.end?.let { end -> now < end } != false }
        if (due != null && shown?.substringBefore('|') != due.start.toString()) {
            Notifications.lessonSoon(app, due)
        } else if (shown != null) {
            val current = due ?: currentAlarm(schedule, shown, minutes, state.subjects)
            if (current == null) Notifications.lessonGone(app)
            else Notifications.lessonSoon(app, current, previousKey = shown)
        }
        plan(schedule, minutes, now, state.subjects)
            // Две пары в одно время — одно напоминание.
            .distinctBy { it.at }
            .take(MAX_ALARMS)
            .forEachIndexed { index, alarm -> schedule(app, index, alarm) }
    }

    /**
     * Есть ли ещё не отменённая пара из ключа напоминания («2026-09-29T21:47|Физика»). У двух пар
     * одного номера предметы в ключе — через [KEY_SEPARATOR].
     */
    internal fun stillOn(schedule: ScheduleDto, key: String): Boolean = lessonsOf(schedule, key).isNotEmpty()

    /** По прежнему ключу ищем сохранившуюся часть пары, затем берём весь номер из нового снимка. */
    internal fun currentAlarm(
        schedule: ScheduleDto,
        key: String,
        minutes: Int,
        names: ru.whensclass.data.SubjectNames,
    ): Alarm? {
        if (!stillOn(schedule, key)) return null
        val start = runCatching { LocalDateTime.parse(key.substringBefore('|')) }.getOrNull() ?: return null
        return plan(schedule, minutes, now = start.minusMinutes(minutes.toLong() + 1), names = names)
            .firstOrNull { it.start == start }
    }

    /** Неотменённые пары из ключа напоминания. */
    internal fun lessonsOf(schedule: ScheduleDto, key: String): List<LessonDto> {
        val start = key.substringBefore('|')
        val subjects = key.substringAfter('|').split(KEY_SEPARATOR).toSet()
        val date = start.take(10)
        val time = start.drop(11).take(5)
        val day = schedule.days.firstOrNull { it.date == date } ?: return emptyList()
        val bells = schedule.bellsOf(day)
        return day.lessons.filter { lesson ->
            // Исправили написание («Обествознание» → «Обществознание») — та же пара, напоминание не снимается.
            schedule.isMine(lesson) && subjects.any { ru.whensclass.data.ScheduleDiff.sameSubject(it, lesson.subject) } &&
                bells[lesson.number.toString()]?.getOrNull(0) == time
        }
    }

    /** Кнопка «Войти» открывает ссылку сразу, поэтому допускаем только известные сервисы вебинаров. */
    internal fun joinUrl(lessons: List<LessonDto>): String? =
        lessons.firstNotNullOfOrNull { lesson -> lesson.url?.trim()?.takeIf { isKnownWebinar(it) } }

    /** Расчёт напоминаний без обращения к системному планировщику. */
    fun plan(
        schedule: ScheduleDto,
        minutes: Int,
        now: LocalDateTime = ru.whensclass.widget.collegeNow(),
        names: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
    ): List<Alarm> {
        val out = mutableListOf<Alarm>()
        for (day in schedule.days) {
            val date = runCatching { LocalDate.parse(day.date) }.getOrNull() ?: continue
            if (date < now.toLocalDate()) continue
            // Отменённая пара не занимает время и не должна мешать следующему напоминанию.
            var busyUntil: LocalDateTime? = null
            // У студента учитываем только свою подгруппу, у преподавателя — все занятия.
            val own = day.lessons.filter(schedule::isMine)
            // Если у подгрупп разные занятия под одним номером, в напоминании указываем оба.
            for ((_, same) in own.groupBy { it.number }.toSortedMap()) {
                val lesson = same.first()
                val bells = schedule.bellsOf(day)[lesson.number.toString()]
                val start = parseTime(bells?.getOrNull(0)) ?: continue
                val fireAt = LocalDateTime.of(date, start).minusMinutes(minutes.toLong())

                // Пропускаем напоминание, если оно пришлось бы на предыдущую пару или звонок в её конце.
                val duringPrevious = busyUntil?.let { !fireAt.isAfter(it) } == true
                busyUntil = parseTime(bells?.getOrNull(1))
                    ?.let { LocalDateTime.of(date, it) }

                if (duringPrevious) continue
                if (fireAt.isBefore(now)) continue
                out.add(
                    Alarm(
                        fireAt, lesson, minutes, date.toString(), busyUntil,
                        ownGroup = schedule.groupName.takeUnless { schedule.isTeacher },
                        also = same.drop(1),
                        // Явно показываем отмену, чтобы студенты не перепутали одновременные занятия подгрупп.
                        off = schedule.cancelledHalf(day, lesson.number),
                        names = names,
                    ),
                )
            }
        }
        return out.sortedBy { it.at }
    }

    data class Alarm(
        val at: LocalDateTime,
        val lesson: LessonDto,
        val minutes: Int,
        val day: String,
        /** В конце пары уведомление исчезает автоматически. */
        val end: LocalDateTime? = null,
        /** Своя группа студента: её имя в напоминании не пишется. */
        val ownGroup: String? = null,
        /** Другие пары того же номера: подгруппы в разных кабинетах или у преподавателя одна пара в двух залах. */
        val also: List<LessonDto> = emptyList(),
        /** Отменённые занятия других подгрупп с тем же номером пары. */
        val off: List<LessonDto> = emptyList(),
        /** Как показывать названия предметов: короткие или свои. */
        val names: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
    ) {
        /** Начало пары наступает через [minutes] минут после срабатывания будильника. */
        val start: LocalDateTime get() = at.plusMinutes(minutes.toLong())

        val lessons: List<LessonDto> get() = listOf(lesson) + also
        val key: String get() = "$start|" + lessons.joinToString(KEY_SEPARATOR) { it.subject }

        /** Для заголовка: «Немецкий / Английский»; одинаковые — один раз. */
        val subject: String get() = joinSubjects(distinctSubjects(lessons, names))
    }

    private fun schedule(context: Context, index: Int, alarm: Alarm) {
        val manager = context.getSystemService(AlarmManager::class.java) ?: return
        val intent = Intent(context, LessonAlarmReceiver::class.java)
            // Содержимое напоминания берётся при срабатывании из актуального расписания.
            .putExtra(EXTRA_SUBJECT, alarm.subject)
            .putExtra(EXTRA_KEY, alarm.lessons.joinToString(KEY_SEPARATOR) { it.subject })
            .putExtra(EXTRA_START, alarm.start.toString())
        val pending = PendingIntent.getBroadcast(
            context,
            index,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        // Время срабатывания рассчитываем в часовом поясе колледжа.
        val millis = ru.whensclass.widget.millisOf(alarm.at)
        manager.scheduleWhileIdle(AlarmManager.RTC_WAKEUP, millis, pending)
    }

    /**
     * До Android 12 для точных будильников не требовалось отдельного разрешения.
     * В Android 12 его выдаёт пользователь, с Android 13 действует USE_EXACT_ALARM.
     */
    fun exactAllowed(context: Context): Boolean =
        context.getSystemService(AlarmManager::class.java)?.exactAllowed() == true

    private fun cancelAll(context: Context) {
        val manager = context.getSystemService(AlarmManager::class.java) ?: return
        repeat(MAX_ALARMS) { index ->
            val pending = PendingIntent.getBroadcast(
                context,
                index,
                Intent(context, LessonAlarmReceiver::class.java),
                PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE,
            )
            pending?.let { manager.cancel(it) }
        }
    }

    /**
     * Время начала остаётся актуальным даже при задержке уведомления.
     * Проверяем, началась ли пара, непосредственно перед показом.
     */
    fun title(
        subject: String,
        start: LocalDateTime,
        now: LocalDateTime = ru.whensclass.widget.collegeNow(),
    ): String = if (now.isAfter(start)) {
        "Пара уже идёт — $subject"
    } else {
        start.format(java.time.format.DateTimeFormatter.ofPattern("HH:mm")) + " — $subject"
    }

    /** Место занятия ставим первым, чтобы сразу было видно, куда идти. */
    fun text(alarm: Alarm): String {
        if (alarm.also.isNotEmpty() || alarm.off.isNotEmpty()) {
            // Номер — первой строкой, дальше строка на пару, место — первым; предмет — только если
            // они разные (время и предмет в заголовке).
            val lessons = alarm.lessons
            val kinds = lessons.map { kindName(it.kind) }.distinct()
            val number = "${alarm.lesson.number} пара" +
                (kinds.singleOrNull()?.let { ", ${it.lowercase()}" } ?: "")
            val withSubject = distinctSubjects(lessons + alarm.off, alarm.names).size > 1
            return (listOf(number) + lessons.map { lesson ->
                sentences(
                    listOfNotNull(
                        listOfNotNull(place(lesson), alarm.names.text(lesson).takeIf { withSubject })
                            .joinToString(" — ").takeIf { it.isNotEmpty() },
                        lesson.teachers.firstOrNull(),
                        groupsOf(lesson, alarm.ownGroup),
                    ),
                )
            } + alarm.off.map { lesson ->
                sentences(
                    listOfNotNull(
                        "Отменена" + (if (withSubject) " — ${alarm.names.text(lesson)}" else ""),
                        lesson.teachers.firstOrNull(),
                        groupsOf(lesson, alarm.ownGroup),
                    ),
                )
            }).joinToString("\n")
        }
        val lesson = alarm.lesson
        return sentences(
            listOfNotNull(
                place(lesson),
                "${lesson.number} пара" + (kindName(lesson.kind)?.let { ", ${it.lowercase()}" } ?: ""),
                lesson.teachers.firstOrNull(),
                groupsOf(lesson, alarm.ownGroup),
            ),
        )
    }

    private fun place(lesson: LessonDto): String? = if (lesson.isOnline) {
        "Онлайн" + (lesson.room?.trim()?.takeIf { it.isNotEmpty() }?.let { ", комната $it" } ?: "")
    } else {
        roomLabel(lesson.room)?.replaceFirstChar { it.uppercase() }
    }

    // Преподавателю показываем группы, студенту не повторяем название его группы.
    private fun groupsOf(lesson: LessonDto, ownGroup: String?): String? =
        lesson.groups?.trim()?.takeIf { it.isNotEmpty() && it != ownGroup }

    // «Нечаев С. А.» уже кончается точкой — вторую не ставить.
    private fun sentences(parts: List<String>): String =
        parts.fold("") { acc, part ->
            if (acc.isEmpty()) part else acc + (if (acc.endsWith(".")) " " else ". ") + part
        }

    const val EXTRA_SUBJECT = "subject"
    const val EXTRA_KEY = "key"
    private const val KEY_SEPARATOR = "\u001f"
    const val EXTRA_START = "start"
}

/** Показывает напоминание и заодно переставляет будильники на следующие пары. */
class LessonAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val start = intent?.getStringExtra(LessonAlarms.EXTRA_START) ?: return
        val subjects = intent.getStringExtra(LessonAlarms.EXTRA_KEY)
            ?: intent.getStringExtra(LessonAlarms.EXTRA_SUBJECT) ?: return
        val pending = goAsync()
        CoroutineScope(Dispatchers.Default).launch {
            try {
                LessonAlarms.rescheduleNow(context, "$start|$subjects")
            } finally {
                pending.finish()
            }
        }
    }
}

private fun AlarmManager.exactAllowed(): Boolean =
    Build.VERSION.SDK_INT < Build.VERSION_CODES.S || canScheduleExactAlarms()

internal fun AlarmManager.scheduleWhileIdle(type: Int, at: Long, action: PendingIntent) {
    try {
        if (exactAllowed()) {
            setExactAndAllowWhileIdle(type, at, action)
            return
        }
    } catch (_: SecurityException) {
        // Разрешение могли отозвать между проверкой и постановкой будильника.
    }
    setAndAllowWhileIdle(type, at, action)
}
