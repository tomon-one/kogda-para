package ru.whensclass.work

import ru.whensclass.bestEffort
import ru.whensclass.notify.scheduleWhileIdle
import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import java.time.LocalDateTime
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import ru.whensclass.AppContainer
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.setLastInstall
import ru.whensclass.data.takeInstalling
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.widget.ScheduleWidget
import ru.whensclass.widget.collegeNow
import ru.whensclass.widget.parseTime

// Сетка одна у всего колледжа, но в фоне интересуют только свои занятия.
internal fun ScheduleDto.lessonChecks(now: LocalDateTime): List<LocalDateTime> {
    val date = now.toLocalDate()
    val day = days.firstOrNull { it.date == date.toString() } ?: return emptyList()
    val grid = bellsOf(day)
    return day.lessons.filter(::isMine).mapNotNull {
        parseTime(grid[it.number.toString()]?.firstOrNull())?.atDate(date)
    }.flatMap { listOf(it.minusMinutes(20), it) }.distinct().filter { it.hour >= 6 }
}

/**
 * Будильник обновляет дату, подсветку текущей пары и подпись свободного дня в полдень.
 * WorkManager может задержать смену даты или подсветки. Перед парой также проверяем расписание.
 */
object MidnightUpdater {

    /** Ставит следующий будильник и возвращает недавно наступивший срок проверки. */
    suspend fun schedule(context: Context): LocalDateTime? {
        val manager = context.getSystemService(AlarmManager::class.java) ?: return null
        val state = runCatching { AppContainer.get(context).store.widgetState() }.getOrNull()
        val now = collegeNow()
        val schedule = state?.schedule
        val bells = schedule?.bellsOn(now.toLocalDate()).orEmpty()
        val checks = schedule?.lessonChecks(now).orEmpty()
        val tick = ru.whensclass.widget.nextTick(bells, now)
        // И полдень: фраза свободного дня до полудня своя, как на экране.
        val noon = now.toLocalDate().atTime(12, 0)
        val next = (checks + noon + tick).filter { it > now }.min()
        val at = ru.whensclass.widget.millisOf(next)
        // Точное время, если разрешено: подсветка должна меняться со звонком.
        manager.scheduleWhileIdle(AlarmManager.RTC, at, pendingIntent(context))
        return checks.filter { it <= now && it > now.minusMinutes(5) }.maxOrNull()
    }

    private fun pendingIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(
        context,
        0,
        Intent(context, MidnightReceiver::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )
}

/** После перезагрузки Android сбрасывает будильники. Восстанавливаем их и обновляем виджеты. */
class MidnightReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        // Перерисовка — работа с диском: через goAsync, onReceive живёт секунды.
        val finish = goAsync()
        val app = context.applicationContext
        CoroutineScope(Dispatchers.Default).launch {
            try {
                // Сбрасываем выбранный день только при смене даты. Во время звонка пользователь мог смотреть другой день.
                // Сверяем дату, поскольку будильник может сработать позже полуночи.
                val night = ScheduleWidget().newDay(app)
                // Ошибка сохранения даты не должна отменять звонки и напоминания.
                if (night) bestEffort("Сброс дня виджета") { ScheduleWidget().resetDayOffset(app) }
                // Все три виджета — через репозиторий, общим путём.
                // Сбой перерисовки не должен отменить следующий звонок.
                bestEffort("Отрисовка виджетов") { AppContainer.get(app).repository.redrawWidgets() }
                val bell = MidnightUpdater.schedule(app)?.takeIf { intent?.action == null }
                // После замены APK уведомляем об успехе, только если пользователь начал установку из приложения.
                if (intent?.action == Intent.ACTION_MY_PACKAGE_REPLACED) bestEffort("Уведомление об установке") {
                    val store = AppContainer.get(app).store
                    if (store.takeInstalling(ru.whensclass.BuildConfig.VERSION_CODE)) {
                        store.setLastInstall("сборка ${ru.whensclass.BuildConfig.VERSION_CODE}: установлена")
                        ru.whensclass.notify.Notifications.newVersion(
                            app,
                            "Приложение обновлено",
                            "Установлена версия ${ru.whensclass.BuildConfig.VERSION_NAME}.",
                        )
                    }
                }
                // Напоминания живут в абсолютном времени: после перевода часов или смены пояса
                // (TIME_SET, TIMEZONE_CHANGED) их надо переставить; на своём звонке — незачем.
                if (night || intent?.action != null) LessonAlarms.reschedule(app)
                // Первый звонок после установки тоже может оказаться первой проверкой суток.
                if (night) SyncWorker.now(app, bell)
                else if (bell != null) SyncWorker.atBell(app, bell)
            } finally {
                finish.finish()
            }
        }
    }
}
