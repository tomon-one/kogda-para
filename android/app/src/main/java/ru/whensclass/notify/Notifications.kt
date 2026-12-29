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

    /** `until` — конец пары: к нему напоминание снимается само. */
    fun lessonSoon(
        context: Context, title: String, text: String, day: String?, until: Long? = null,
        /** Какая пара: «2026-09-29T21:47|Физика» — чтобы снять, если её отменят. */
        key: String? = null,
        /** Ссылка на вебинар — кнопка «Войти»; только известные сервисы ([LessonAlarms.joinUrl]). */
        join: String? = null,
    ) {
        val extras = android.os.Bundle().apply {
            key?.let { putString(EXTRA_LESSON_KEY, it) }
            join?.let { putString(EXTRA_LESSON_URL, it) }
            until?.let { putLong(EXTRA_LESSON_UNTIL, it) }
        }
        show(context, CHANNEL_LESSON, ID_LESSON, title, text, day, until = until, extras = extras, join = join)
    }

    /** Обе правки отправляем одним обновлением: повторный показ старого текста мог вернуть прежнюю ссылку. */
    @android.annotation.SuppressLint("MissingPermission")
    fun updateLesson(context: Context, key: String, url: String?, text: String?) {
        if (!allowed(context)) return
        bestEffort("Обновление напоминания") {
            val shown = activeLesson(context) ?: return
            val extras = shown.extras
            if (extras.getString(EXTRA_LESSON_KEY) != key) return
            val until = extras.getLong(EXTRA_LESSON_UNTIL)
            val left = until - System.currentTimeMillis()
            if (until > 0 && left <= 0) {
                lessonGone(context)
                return
            }
            val changeUrl = url != extras.getString(EXTRA_LESSON_URL)
            val changeText = text != null && text != extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()
            if (!changeUrl && !changeText) return
            val builder = Notification.Builder.recoverBuilder(context, shown).setOnlyAlertOnce(true)
            if (changeUrl) {
                builder.setActions()
                url?.let { builder.addAction(Notification.Action.Builder(null, JOIN, joinIntent(context, it)).build()) }
                builder.addExtras(android.os.Bundle().apply { putString(EXTRA_LESSON_URL, url) })
            }
            if (changeText) builder.setContentText(text).setStyle(Notification.BigTextStyle().bigText(text))
            // Android отсчитывает срок заново при каждом показе.
            if (until > 0) builder.setTimeoutAfter(left)
            NotificationManagerCompat.from(context).notify(ID_LESSON, builder.build())
        }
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
    fun digest(context: Context, title: String, text: String, day: String?): Boolean {
        val until = day?.let { runCatching { millisOf(java.time.LocalDate.parse(it).atStartOfDay()) }.getOrNull() }
        return show(context, CHANNEL_DIGEST, ID_DIGEST, title, text, day, until = until) &&
            !channelOff(context, CHANNEL_DIGEST)
    }

    private fun cancel(context: Context, id: Int) = bestEffort("Снятие уведомления") {
        NotificationManagerCompat.from(context).cancel(id)
    }

    /** Снять сводку: настройку выключили. */
    fun digestGone(context: Context) = cancel(context, ID_DIGEST)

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

    private fun activeLesson(context: Context): Notification? =
        context.getSystemService(NotificationManager::class.java)?.activeNotifications
            ?.firstOrNull { it.id == ID_LESSON }?.notification

    /** Какую пару называет висящее напоминание ([lessonSoon], `key`). */
    fun shownLessonKey(context: Context): String? = runCatching {
        activeLesson(context)?.extras?.getString(EXTRA_LESSON_KEY)
    }.getOrNull()

    /** Снять напоминание о паре: её отменили или убрали. */
    fun lessonGone(context: Context) = cancel(context, ID_LESSON)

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
        if (id == ID_NOTICE) builder.setOnlyAlertOnce(true)
        until?.let {
            val minimum = if (id == ID_NOTICE) 1L else 60_000L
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
