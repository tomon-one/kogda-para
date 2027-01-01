package ru.whensclass.notify

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import ru.whensclass.AppContainer
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.SubjectNames
import ru.whensclass.widget.collegeNow
import ru.whensclass.widget.millisOf

/** Сводка о первой паре на завтра. Пропускаем субботний вечер и дни, когда завтра нет занятий. */
object Digest {

    /** День, о котором сводка: extra у будильника (см. [pending]). */
    private const val EXTRA_DIGEST_DAY = "ru.whensclass.digest.day"

    /** Минута дня по времени колледжа для вечерней сводки. */
    const val MIN = 16 * 60
    const val MAX = 23 * 60 + 59
    const val DEFAULT = 20 * 60

    fun reschedule(context: Context) {
        val app = context.applicationContext
        CoroutineScope(Dispatchers.Default).launch { rescheduleNow(app) }
    }

    /** Ставит будильник на ближайший вечер; выключено — снимает. */
    suspend fun rescheduleNow(context: Context) {
        val app = context.applicationContext
        val store = AppContainer.store(app)
        val manager = app.getSystemService(AlarmManager::class.java) ?: return
        // Прежний будильник мог устареть после изменения времени сводки.
        pending(app, PendingIntent.FLAG_NO_CREATE)?.let { manager.cancel(it) }
        val minutes = store.digestMinutes()
        if (minutes <= 0) {
            // При отключении сводки сразу снимаем активное уведомление.
            Notifications.digestGone(app)
            return
        }
        val state = store.widgetState()
        if (state.gone) {
            Notifications.digestGone(app)
            return
        }
        val now = collegeNow()
        Notifications.checkDigest(app) { day ->
            state.schedule?.let { message(it, day, state.subjects, now) }
        }
        val at = nextEvening(now, minutes)
        // Передаём дату вместе с будильником, чтобы задержка до полуночи не сдвинула сводку на сутки.
        val day = at.toLocalDate().plusDays(1).toString()
        val fresh = pending(app, PendingIntent.FLAG_UPDATE_CURRENT, day) ?: return
        // Время срабатывания рассчитываем в часовом поясе колледжа.
        val millis = millisOf(at)
        manager.scheduleWhileIdle(AlarmManager.RTC_WAKEUP, millis, fresh)
    }

    /** Ближайшее время отправки от `now`. Субботу пропускаем, поскольку на следующий день воскресенье. */
    fun nextEvening(now: LocalDateTime, minutes: Int): LocalDateTime {
        var day = now.toLocalDate()
        var at = LocalDateTime.of(day, LocalTime.of(minutes / 60, minutes % 60))
        while (!at.isAfter(now) || day.dayOfWeek == DayOfWeek.SATURDAY) {
            day = day.plusDays(1)
            at = LocalDateTime.of(day, LocalTime.of(minutes / 60, minutes % 60))
        }
        return at
    }

    /**
     * Если день отсутствует, не прочитан или нет активных пар, сводка не нужна.
     * Для предметов действуют те же сокращения, что и в расписании.
     */
    fun digestText(
        schedule: ScheduleDto,
        tomorrow: LocalDate,
        names: SubjectNames,
        /** «Завтра» или «Сегодня»: будильник мог сработать уже после полуночи. */
        word: String = "Завтра",
    ): Pair<String, String>? {
        val day = schedule.days.firstOrNull { it.date == tomorrow.toString() } ?: return null
        if (day.unread != null) return null
        val bells = schedule.bellsOf(day)
        val lessons = day.lessons.filter(schedule::isMine)

        fun start(lesson: LessonDto): String? = bells[lesson.number.toString()]?.getOrNull(0)

        // Сортируем по времени начала, при отсутствии звонка — по номеру пары.
        val first = lessons.minWithOrNull(compareBy<LessonDto>({ start(it) ?: "99:99" }, { it.number }))
            ?: return null
        // Сводка использует те же сокращения предметов, что и расписание.
        val subject = names.text(first)
        val parts = listOfNotNull(subject.trim(), start(first), place(first))
        return "$word к ${first.number}-й паре" to parts.filter { it.isNotEmpty() }.joinToString(", ")
    }

    /** «ауд. 214», «онлайн»; пусто у пары без места. */
    private fun place(lesson: LessonDto): String? = when {
        lesson.isOnline && lesson.room.isNullOrBlank() -> "онлайн"
        lesson.isOnline -> "онлайн · " + lesson.room?.trim()
        else -> lesson.room?.trim()?.takeIf { it.isNotEmpty() && it != "0" && it != "1" }
            ?.let { "ауд. $it" }
    }

    /** Фиксируем дату заранее, так как будильник может сработать после полуночи. */
    private fun pending(context: Context, flags: Int, day: String? = null): PendingIntent? {
        val intent = Intent(context, DigestReceiver::class.java)
        if (day != null) intent.putExtra(EXTRA_DIGEST_DAY, day)
        return PendingIntent.getBroadcast(context, 0, intent, flags or PendingIntent.FLAG_IMMUTABLE)
    }

    /** Какой день называет сводка, поставленная будильником. */
    internal fun dayOf(intent: Intent?): LocalDate? =
        intent?.getStringExtra(EXTRA_DIGEST_DAY)?.let { runCatching { LocalDate.parse(it) }.getOrNull() }

    /** Берём дату из будильника или следующий день от [now]. Для прошедших дней возвращаем null. */
    internal fun digestDay(asked: LocalDate?, now: LocalDateTime): LocalDate? {
        val day = asked ?: now.toLocalDate().plusDays(1)
        return day.takeIf { !it.isBefore(now.toLocalDate()) }
    }

    internal fun message(schedule: ScheduleDto, day: LocalDate, names: SubjectNames, now: LocalDateTime) =
        digestDay(day, now)?.let {
            digestText(schedule, it, names, if (it == now.toLocalDate()) "Сегодня" else "Завтра")
        }
}

/** Показывает сводку и ставит будильник на следующий вечер. */
class DigestReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val app = context.applicationContext
        val done = goAsync()
        CoroutineScope(Dispatchers.Default).launch {
            try {
                val store = AppContainer.store(app)
                val state = store.widgetState()
                val schedule = state.schedule
                val now = collegeNow()
                // Для отложенной доставки используем дату из будильника (см. digestDay).
                val tomorrow = Digest.digestDay(Digest.dayOf(intent), now)
                if (tomorrow != null && schedule != null && !state.gone && store.digestMinutes() > 0) {
                    Digest.message(schedule, tomorrow, state.subjects, now)?.let { (title, text) ->
                        Notifications.digest(app, title, text, tomorrow)
                    }
                }
            } finally {
                // Следующий будильник нужен даже при отсутствии сводки на сегодня.
                try {
                    Digest.rescheduleNow(app)
                } finally {
                    done.finish()
                }
            }
        }
    }
}
