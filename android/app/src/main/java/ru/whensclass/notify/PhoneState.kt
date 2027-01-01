package ru.whensclass.notify

import android.app.NotificationManager
import android.app.ActivityManager
import android.content.Context
import android.net.ConnectivityManager
import android.os.Build
import android.provider.Settings
import java.time.Instant
import java.time.ZoneId
import ru.whensclass.widget.COLLEGE_ZONE

/**
 * При открытии настроек и возврате в них проверяем системные ограничения,
 * которые могут помешать фоновому обновлению и доставке уведомлений.
 */
data class PhoneState(
    /** Канал «Скоро пара» выключен в настройках телефона. */
    val lessonChannelOff: Boolean = false,
    /** Канал «Изменения в расписании» выключен. */
    val changesChannelOff: Boolean = false,
    /** Канал «Сбои сервера» выключен. */
    val serverChannelOff: Boolean = false,
    /** Канал «Другие группы» выключен. */
    val subgroupChannelOff: Boolean = false,
    /** Канал «Новые версии» выключен. */
    val updateChannelOff: Boolean = false,
    val noticeChannelOff: Boolean = false,
    /** Канал «Вечерняя сводка» выключен. */
    val digestChannelOff: Boolean = false,
    /** Обнаруженные ограничения фоновой работы для показа в настройках. */
    val backgroundLimits: List<String> = emptyList(),
    /** Пояс телефона не совпадает с поясом колледжа при выключенном автоопределении. */
    val zoneWarning: String? = null,
    /** Разрешена ли установка обновлений из приложения. */
    val canInstall: Boolean = true,
    /** Исключено ли приложение из оптимизации расхода батареи. */
    val unrestricted: Boolean = true,
) {
    companion object {
        fun read(context: Context): PhoneState {
            val channels = runCatching {
                context.getSystemService(NotificationManager::class.java)?.notificationChannels
            }.getOrNull().orEmpty()
            fun off(id: String) = channels.any { it.id == id && it.importance == NotificationManager.IMPORTANCE_NONE }
            return PhoneState(
                lessonChannelOff = off(Notifications.CHANNEL_LESSON),
                changesChannelOff = off(Notifications.CHANNEL_CHANGES),
                serverChannelOff = off(Notifications.CHANNEL_SERVER),
                subgroupChannelOff = off(Notifications.CHANNEL_SUBGROUP),
                updateChannelOff = off(Notifications.CHANNEL_UPDATE),
                noticeChannelOff = off(Notifications.CHANNEL_NOTICES),
                digestChannelOff = off(Notifications.CHANNEL_DIGEST),
                backgroundLimits = backgroundLimits(context),
                zoneWarning = zoneWarning(context),
                canInstall = runCatching { context.packageManager.canRequestPackageInstalls() }.getOrDefault(true),
                unrestricted = Background.unrestricted(context),
            )
        }

        private fun backgroundLimits(context: Context): List<String> = buildList {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                val activity = context.getSystemService(ActivityManager::class.java)
                if (runCatching { activity?.isBackgroundRestricted }.getOrNull() == true) {
                    add("фоновая работа ограничена в настройках батареи")
                }
                // Группу «редко» (appStandbyBucket) не смотрим: читается при открытом приложении, а
                // открытое всегда в «активных».
            }
            val connectivity = context.getSystemService(ConnectivityManager::class.java)
            val saver = runCatching { connectivity?.restrictBackgroundStatus }.getOrNull()
            if (saver == ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED) {
                add("включена экономия трафика: в фоне приложение сети не получает")
            }
        }

        /**
         * Ручная настройка часового пояса может привести к неверному времени напоминаний.
         * Проверить точность самих часов нельзя, поэтому только предупреждаем о расхождении поясов.
         */
        private fun zoneWarning(context: Context): String? {
            val auto = runCatching {
                Settings.Global.getInt(context.contentResolver, Settings.Global.AUTO_TIME_ZONE, 1) == 1
            }.getOrDefault(true)
            return zoneWarning(auto, ZoneId.systemDefault(), Instant.now())
        }

        internal fun zoneWarning(autoZone: Boolean, phone: ZoneId, now: Instant): String? {
            if (autoZone) return null
            if (phone.rules.getOffset(now) == COLLEGE_ZONE.rules.getOffset(now)) return null
            return "Выставлен пояс (${phone.id}). Расписание адаптировано под Новосибирск: " +
                "если часы переведены под него вручную, напоминания и отображение " +
                "текущей пары будут некорректными."
        }
    }
}
