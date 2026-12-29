package ru.whensclass.data

import android.content.Context
import android.os.Build
import androidx.core.app.NotificationManagerCompat
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.flow.first
import ru.whensclass.BuildConfig
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.notify.Notifications
import ru.whensclass.widget.NextLessonWidgetReceiver
import ru.whensclass.widget.ScheduleWidgetReceiver
import ru.whensclass.widget.WeekWidgetReceiver
import ru.whensclass.widget.widgetIds

/**
 * Что приложение знает о себе — одним куском текста для отчёта об ошибке: какая сборка, чей сбой
 * (сервера или телефона), стоит ли виджет и что мешает напоминанию. Есть модель телефона, версия
 * Android, часовой пояс и (у преподавателя) его имя из таблицы: без них жалобу не разобрать. Нет
 * опознавателя телефона и ничего, что связало бы обращения к серверу с человеком. Текст человек
 * видит до отправки.
 */
internal suspend fun collectDiagnostics(
    context: Context,
    store: ScheduleStore,
): String {
    val zone = ZoneId.systemDefault()
    val lines = mutableListOf(
        "Когда пара? ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})",
        "Android ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT}), " +
            "${Build.MANUFACTURER} ${Build.MODEL}",
    )

    // Идентификатор рядом с именем: по нему расписание ищется на сервере.
    val state = store.screen.first()
    val schedule = state.main.schedule
    val teacher = state.teacherMode
    lines += if (teacher) {
        "Преподаватель: ${state.main.groupName ?: "не выбран"} " +
            "[${state.teacherId ?: "—"}]"
    } else {
        "Группа: ${state.main.groupName ?: "не выбрана"} " +
            "[${state.groupId ?: "—"}]"
    }
    // Только у студента: у преподавателя список от старого выбора экран прячет.
    if (!teacher) state.extraGroups.takeIf { it.isNotEmpty() }?.let { extras ->
        lines += "Ещё группы: " + extras.joinToString(", ") {
            "${it.name} [${it.id}]" + if (it.gone) " — нет в таблице" else ""
        }
    }

    if (schedule == null) {
        lines += "Расписание: не загружено"
    } else {
        // Две даты: старая проверка при свежем снимке — телефон перестал ходить за расписанием;
        // старые обе — расписание встало на сервере.
        lines += "Расписание: телефон проверял ${stamp(state.main.fetchedAt, zone)}, " +
            // gen — не обязательно правка: сервер пишет новый и после перезапуска и ночного поиска листа.
            "снимок сервера от ${stamp(schedule.generatedAt, zone)}"
        schedule.sheet?.let { lines += "Лист: $it" }
        if (schedule.coverage.size == 2) {
            // cov в ответе расписания — край группы, а не листа.
            lines += "Дни группы: ${schedule.coverage[0]} — ${schedule.coverage[1]}"
        }
        lines += "Дней на телефоне: ${schedule.days.size}"
    }
    lines += "Сервер: ${state.serverStatus}"
    store.lastInstall()?.let { lines += "Последняя установка из приложения: $it" }
    lines += widgets(context)
    lines += reminders(context, state)
    // Выключатели сообщений — первая причина «не приходят сообщения об отменах».
    fun yes(on: Boolean) = if (on) "вкл" else "выкл"
    lines += "Сообщать об изменениях: ${yes(state.notifyChanges)}, " +
        "о сбоях: ${yes(state.notifyServer)}, о версиях: ${yes(state.notifyUpdates)}, " +
        "объявления: ${yes(state.notifyNotices)}, о пропаже групп: ${yes(state.notifyGroupsGone)}"
    // То, что телефон делает с приложением сам.
    val phone = ru.whensclass.notify.PhoneState.read(context)
    val off = listOfNotNull(
        Notifications.CHANNEL_LESSON.takeIf { phone.lessonChannelOff },
        Notifications.CHANNEL_CHANGES.takeIf { phone.changesChannelOff },
        Notifications.CHANNEL_SERVER.takeIf { phone.serverChannelOff },
        Notifications.CHANNEL_SUBGROUP.takeIf { phone.subgroupChannelOff },
        Notifications.CHANNEL_DIGEST.takeIf { phone.digestChannelOff },
        Notifications.CHANNEL_UPDATE.takeIf { phone.updateChannelOff },
        Notifications.CHANNEL_NOTICES.takeIf { phone.noticeChannelOff },
    ).map { "«${Notifications.channelName(it)}»" }
    if (off.isNotEmpty()) lines += "Каналы выключены в телефоне: ${off.joinToString(", ")}"
    lines += "Фон: " + phone.backgroundLimits.joinToString("; ").ifEmpty { "ограничений не видно" } +
        // Те же слова, что в разделе «Работа в фоне».
        "; оптимизация батареи: ${if (phone.unrestricted) "выключена" else "включена"}"
    if (phone.zoneWarning != null) lines += "Пояс: выставлен вручную и не колледжа"
    lines += "Телефон: ${LocalDateTime.now().format(STAMP)}, $zone"

    return lines.joinToString("\n")
}

/** Сколько виджетов приложения стоит на экране: первый вопрос на «виджет не обновляется» — добавлен ли он вообще. */
private suspend fun widgets(context: Context): String = runCatching {
    val count = listOf(
        ScheduleWidgetReceiver::class.java,
        WeekWidgetReceiver::class.java,
        NextLessonWidgetReceiver::class.java,
    ).sumOf { widgetIds(context, it).size }
    "Виджетов на экране: $count"
}.getOrDefault("Виджетов на экране: посчитать не вышло")

/**
 * Почему могло не прийти напоминание — тремя условиями: выключены в приложении, запрещены системой,
 * нет разрешения на точное время.
 */
private fun reminders(context: Context, state: ScreenState): String {
    if (!state.notifyEnabled) return "Напоминания: выключены"
    val allowed = runCatching {
        NotificationManagerCompat.from(context).areNotificationsEnabled()
    }.getOrDefault(false)
    return "Напоминания: за ${state.notifyBefore} мин, " +
        "уведомления ${if (allowed) "разрешены" else "запрещены"}, " +
        // Те же слова, что на экране настроек.
        "точное время ${if (LessonAlarms.exactAllowed(context)) "да" else "нет"}"
}

/** Дата с часами, без года и секунд: отчёт читает человек, а не машина. */
private val STAMP = DateTimeFormatter.ofPattern("dd.MM HH:mm")

private fun stamp(millis: Long, zone: ZoneId): String =
    if (millis <= 0L) "никогда" else Instant.ofEpochMilli(millis).atZone(zone).format(STAMP)

/** Время сервера (в ответе — UTC) — в местное. */
private fun stamp(iso: String, zone: ZoneId): String =
    runCatching { Instant.parse(iso).atZone(zone).format(STAMP) }.getOrDefault(iso)
