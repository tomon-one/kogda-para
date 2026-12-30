package ru.whensclass.notify

import ru.whensclass.bestEffort
import androidx.core.net.toUri
import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import java.time.LocalDate
import ru.whensclass.ui.notificationIcon
import ru.whensclass.ui.ScheduleActivity
import ru.whensclass.widget.millisOf

/**
 * Уведомления приложения — каждый вид в своём канале: любое можно отключить в системных настройках,
 * не трогая остальные.
 */
object Notifications {

    const val CHANNEL_LESSON = "lesson_soon"
    const val CHANNEL_CHANGES = "schedule_changes"
    const val CHANNEL_UPDATE = "app_update"
    const val CHANNEL_NOTICES = "announcements"
    // Id канала пропажи — от «соседней подгруппы» сборок до 0.1.4: новый id оставил бы у людей
    // прежний канал висеть в настройках.
    const val CHANNEL_SERVER = "server_down"
    const val CHANNEL_SUBGROUP = "subgroup_gone"
    const val CHANNEL_DIGEST = "evening_digest"

    /** Названия каналов, как их показывает телефон: ими же говорят настройки и отчёт. */
    private val NAMES = mapOf(
        CHANNEL_LESSON to "Скоро пара",
        CHANNEL_CHANGES to "Изменения в расписании",
        CHANNEL_SERVER to "Сбои сервера",
        CHANNEL_SUBGROUP to "Другие группы",
        CHANNEL_UPDATE to "Новые версии",
        CHANNEL_NOTICES to "Объявления",
        CHANNEL_DIGEST to "Вечерняя сводка",
    )

    fun channelName(channel: String): String = NAMES[channel] ?: channel

    private const val ID_LESSON = 1
    private const val ID_CHANGES = 2
    private const val ID_UPDATE = 3
    // У каждого вида свой id: с общим новое уведомление затирает непрочитанное другого вида.
    private const val ID_SERVER = 4
    private const val ID_SUBGROUP = 5
    private const val ID_DIGEST = 6
    private const val ID_EXAMS = 7
    private const val ID_NOTICE = 8

    fun ensureChannels(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        fun channel(id: String, text: String, importance: Int = NotificationManager.IMPORTANCE_DEFAULT) =
            NotificationChannel(id, channelName(id), importance).apply { description = text }

        manager.createNotificationChannels(
            listOf(
                channel(CHANNEL_LESSON, "Напоминание перед началом занятия", NotificationManager.IMPORTANCE_HIGH),
                channel(CHANNEL_CHANGES, "Отмены и замены на сегодня и завтра"),
                channel(CHANNEL_SERVER, "Сервер не обновляет расписание дольше двух часов"),
                channel(CHANNEL_SUBGROUP, "Одной из выбранных групп не стало в таблице"),
                channel(CHANNEL_UPDATE, "Вышла новая сборка приложения", NotificationManager.IMPORTANCE_LOW),
                channel(CHANNEL_NOTICES, "Новые объявления в приложении", NotificationManager.IMPORTANCE_LOW),
                channel(CHANNEL_DIGEST, "Первая пара завтрашнего дня"),
            ),
        )
    }

    /**
     * Разрешено ли показывать уведомления: и разрешение Android 13+, и выключатель в настройках
     * телефона (бывает на любой версии).
     */
    fun allowed(context: Context): Boolean {
        if (!NotificationManagerCompat.from(context).areNotificationsEnabled()) return false
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
        return ContextCompat.checkSelfPermission(
            context, Manifest.permission.POST_NOTIFICATIONS,
        ) == PackageManager.PERMISSION_GRANTED
    }

    // Система может ещё не вернуть только что отправленное уведомление в activeNotifications.
    private var lastLessonKey: String? = null
    private var lastDigestDay: String? = null

    /** Заголовок, текст, ссылка и ключ меняются вместе, в том числе при замене половины пары. */
    @Synchronized
    fun lessonSoon(context: Context, alarm: LessonAlarms.Alarm, previousKey: String? = null) {
        val key = alarm.key
        if (previousKey == null && lastLessonKey == key) return
        if (channelOff(context, CHANNEL_LESSON)) return
        val title = LessonAlarms.title(alarm.subject, alarm.start)
        val text = LessonAlarms.text(alarm)
        val join = LessonAlarms.joinUrl(alarm.lessons)
        val until = alarm.end?.let(::millisOf)
        if (until != null && until <= System.currentTimeMillis()) {
            if (previousKey != null) lessonGone(context)
            return
        }
        if (previousKey != null) {
            val old = active(context, ID_LESSON)?.extras ?: return
            if (old.getString(EXTRA_LESSON_KEY) != previousKey) return
            if (previousKey == key && old.getString(EXTRA_LESSON_URL) == join &&
                old.getLong(EXTRA_LESSON_UNTIL) == (until ?: 0L) &&
                old.getCharSequence(Notification.EXTRA_TITLE)?.toString() == title &&
                old.getCharSequence(Notification.EXTRA_TEXT)?.toString() == text
            ) return
        }
        val extras = android.os.Bundle().apply {
            putString(EXTRA_LESSON_KEY, key)
            join?.let { putString(EXTRA_LESSON_URL, it) }
            until?.let { putLong(EXTRA_LESSON_UNTIL, it) }
        }
        val sent = show(
            context, CHANNEL_LESSON, ID_LESSON, title, text, alarm.day,
            until = until, extras = extras, join = join, silentUpdate = previousKey != null,
        )
        if (sent) lastLessonKey = key
    }

    private const val JOIN = "Войти"
    private const val EXTRA_LESSON_URL = "ru.whensclass.lesson.url"
    private const val EXTRA_LESSON_UNTIL = "ru.whensclass.lesson.until"

    private fun joinIntent(context: Context, url: String): PendingIntent = PendingIntent.getActivity(
        context,
        ID_LESSON + 1000,
        Intent(Intent.ACTION_VIEW, url.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    /** `until` — когда снять само: новость о дне к его концу устаревает. */
    fun changes(context: Context, title: String, text: String, until: Long? = null) {
        show(context, CHANNEL_CHANGES, ID_CHANGES, title, text, day = null, until = until)
    }

    fun examLinks(context: Context, text: String) {
        show(context, CHANNEL_CHANGES, ID_EXAMS, "Ссылка на экзамен", text, day = null)
    }

    /** true — показано: канал включён и уведомления разрешены. */
    fun subgroupGone(context: Context, title: String, text: String): Boolean =
        show(context, CHANNEL_SUBGROUP, ID_SUBGROUP, title, text, day = null) && !channelOff(context, CHANNEL_SUBGROUP)

    /**
     * Сервер лежит дольше двух часов. true — показано: только тогда сбой засчитывается объявленным,
     * иначе после выдачи разрешения посреди сбоя уведомление не пришло бы.
     */
    fun serverDown(context: Context, title: String, text: String): Boolean =
        show(context, CHANNEL_SERVER, ID_SERVER, title, text, day = null) && !channelOff(context, CHANNEL_SERVER)

    /**
     * Вечерняя сводка: куда идти завтра. Живёт до начала описанного дня — в полночь «завтра»
     * становится «сегодня», и строка начинала бы врать.
     */
    @Synchronized
    fun digest(context: Context, title: String, text: String, day: LocalDate) {
        val date = day.toString()
        if (lastDigestDay == date || active(context, ID_DIGEST)?.extras?.getString(EXTRA_DIGEST_DAY) == date) return
        if (channelOff(context, CHANNEL_DIGEST)) return
        val extras = android.os.Bundle().apply { putString(EXTRA_DIGEST_DAY, date) }
        val sent = show(
            context, CHANNEL_DIGEST, ID_DIGEST, title, text, date,
            until = millisOf(day.atStartOfDay()), extras = extras,
        )
        if (sent) lastDigestDay = date
    }

    private const val EXTRA_DIGEST_DAY = "ru.whensclass.digest.day"

    /** Если первая пара изменилась, старая сводка не должна остаться рядом с отменой. */
    @Synchronized
    fun checkDigest(context: Context, expected: (LocalDate) -> Pair<String, String>?) {
        val old = active(context, ID_DIGEST)?.extras ?: return
        val day = old.getString(EXTRA_DIGEST_DAY)?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
        val current = day?.let(expected)
        if (current == null || old.getCharSequence(Notification.EXTRA_TITLE)?.toString() != current.first ||
            old.getCharSequence(Notification.EXTRA_TEXT)?.toString() != current.second
        ) digestGone(context)
    }

    private fun cancel(context: Context, id: Int) = bestEffort("Снятие уведомления") {
        NotificationManagerCompat.from(context).cancel(id)
    }

    fun changesGone(context: Context) {
        cancel(context, ID_CHANGES)
        cancel(context, ID_EXAMS)
    }

    fun choiceGone(context: Context) {
        changesGone(context)
        cancel(context, ID_SUBGROUP)
        digestGone(context)
        lessonGone(context)
    }

    /** Снять сводку при отключении или смене расписания. */
    @Synchronized
    fun digestGone(context: Context) {
        lastDigestDay = null
        cancel(context, ID_DIGEST)
    }

    fun noticeGone(context: Context) = cancel(context, ID_NOTICE)

    fun notice(context: Context, text: String, until: Long, edited: Boolean): Boolean {
        if (until <= System.currentTimeMillis() || channelOff(context, CHANNEL_NOTICES)) return false
        // Изменение срока или текста не возвращает смахнутое объявление.
        if (edited && !shown(context, ID_NOTICE)) return false
        return show(context, CHANNEL_NOTICES, ID_NOTICE, "Объявление", text, day = null, until = until)
    }

    /** Сервер починился — снять «не обновляется» из шторки. */
    fun serverBack(context: Context) = cancel(context, ID_SERVER)

    private const val EXTRA_LESSON_KEY = "ru.whensclass.lesson"

    private fun active(context: Context, id: Int): Notification? = runCatching {
        context.getSystemService(NotificationManager::class.java)?.activeNotifications
            ?.firstOrNull { it.id == id }?.notification
    }.getOrNull()

    /** Какую пару называет висящее напоминание. */
    fun shownLessonKey(context: Context): String? =
        active(context, ID_LESSON)?.extras?.getString(EXTRA_LESSON_KEY)

    /** Снять напоминание о паре: её отменили или убрали. */
    @Synchronized
    fun lessonGone(context: Context) {
        lastLessonKey = null
        cancel(context, ID_LESSON)
    }

    /** Висит ли непрочитанное «Расписание изменилось». */
    fun changesShown(context: Context): Boolean = shown(context, ID_CHANGES)

    private fun shown(context: Context, id: Int): Boolean = runCatching {
        context.getSystemService(NotificationManager::class.java)
            ?.activeNotifications?.any { it.id == id } == true
    }.getOrDefault(false)

    /** Канал выключен в настройках телефона: notify() туда система молча отбрасывает. */
    fun channelOff(context: Context, channel: String): Boolean = runCatching {
        context.getSystemService(NotificationManager::class.java)
            ?.getNotificationChannel(channel)?.importance == NotificationManager.IMPORTANCE_NONE
    }.getOrDefault(false)

    /**
     * Нажатие открывает настройки на кнопке установки. true — уведомление ушло в систему; false —
     * уведомления запрещены.
     */
    fun newVersion(context: Context, title: String, text: String): Boolean =
        // Канал выключен — система уведомление молча выбросит, и сборка не должна считаться объявленной, как и у сбоя.
        show(context, CHANNEL_UPDATE, ID_UPDATE, title, text, day = null, update = true) &&
            !channelOff(context, CHANNEL_UPDATE)

    // Разрешение проверяет allowed() в первой строке, а SecurityException при отзыве между
    // проверкой и показом ловит runCatching: lint видит только вызов notify.
    @android.annotation.SuppressLint("MissingPermission")
    private fun show(
        context: Context,
        channel: String,
        id: Int,
        title: String,
        text: String,
        day: String?,
        update: Boolean = false,
        until: Long? = null,
        extras: android.os.Bundle? = null,
        join: String? = null,
        silentUpdate: Boolean = false,
    ): Boolean {
        if (!allowed(context)) return false

        val intent = Intent(context, ScheduleActivity::class.java)
            // SINGLE_TOP — живой экран получает onNewIntent, а не пересоздаётся.
            .addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or
                    Intent.FLAG_ACTIVITY_SINGLE_TOP,
            )
            .putExtra(ScheduleActivity.EXTRA_DAY, day)
            .putExtra(ScheduleActivity.EXTRA_UPDATE, update)
            .putExtra(ScheduleActivity.EXTRA_EXAMS, id == ID_EXAMS)
        val pending = PendingIntent.getActivity(
            context,
            id,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val builder = NotificationCompat.Builder(context, channel)
        if (id == ID_NOTICE || silentUpdate) builder.setOnlyAlertOnce(true)
        until?.let {
            val minimum = if (id == ID_NOTICE || id == ID_LESSON) 1L else 60_000L
            builder.setTimeoutAfter((it - System.currentTimeMillis()).coerceAtLeast(minimum))
        }
        extras?.let { builder.addExtras(it) }
        join?.let { builder.addAction(0, JOIN, joinIntent(context, it)) }
        val notification = builder
            .setSmallIcon(notificationIcon(context))
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(pending)
            .setAutoCancel(true)
            .setCategory(if (id == ID_NOTICE) NotificationCompat.CATEGORY_STATUS else NotificationCompat.CATEGORY_REMINDER)
            .build()

        return runCatching { NotificationManagerCompat.from(context).notify(id, notification) }.isSuccess
    }
}
