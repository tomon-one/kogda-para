package ru.whensclass.widget

import android.content.Context
import androidx.glance.GlanceId
import androidx.glance.action.ActionParameters
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.state.PreferencesGlanceStateDefinition
import kotlinx.coroutines.delay
import ru.whensclass.AppContainer
import ru.whensclass.data.RefreshResult

/** Сохраняем дату в состоянии конкретного виджета, чтобы несколько виджетов могли показывать разные дни. */
class ShiftDayAction : ActionCallback {
    override suspend fun onAction(
        context: Context,
        glanceId: GlanceId,
        parameters: ActionParameters,
    ) {
        val step = parameters[KEY_STEP] ?: return
        // Повторно проверяем границы периода на случай второго нажатия до обновления стрелок.
        val schedule = runCatching { AppContainer.store(context).currentSchedule() }.getOrNull()
        val now = collegeNow()
        updateAppWidgetState(context, PreferencesGlanceStateDefinition, glanceId) { prefs ->
            // От того же дня, что и стрелки: вечером день открытия — завтра.
            val stored = prefs[ScheduleWidget.KEY_DAY_BASE]?.let { java.time.LocalDate.ofEpochDay(it) }
            val base = dayBase(stored, schedule, now)
            val current = dayOffset(stored, prefs[ScheduleWidget.KEY_DAY_OFFSET] ?: 0, now)
            val next = (current + step).coerceIn(dayOffsets(schedule, base))
            prefs.toMutablePreferences().apply {
                this[ScheduleWidget.KEY_DAY_OFFSET] = next
                // Сбрасываем исходную дату только при совпадении с расчётом по звонкам.
                // Иначе после последней пары стрелка «Назад» могла бы оставить на экране завтрашний день.
                if (next == 0 && base == dayBase(null, schedule, now)) remove(ScheduleWidget.KEY_DAY_BASE)
                else this[ScheduleWidget.KEY_DAY_BASE] = base.toEpochDay()
            }
        }
        ScheduleWidget().update(context, glanceId)
    }

    companion object {
        val KEY_STEP = ActionParameters.Key<Int>("step")
    }
}

/** Ограничиваем показ индикатора временем [BUSY_LIMIT_MS] на случай завершения процесса во время обновления. */
@androidx.compose.runtime.Composable
internal fun refreshing(): Boolean {
    val busy = androidx.glance.currentState(ScheduleWidget.KEY_BUSY) == true
    val at = androidx.glance.currentState(ScheduleWidget.KEY_BUSY_AT) ?: 0L
    return busy && System.currentTimeMillis() - at < BUSY_LIMIT_MS
}

private const val BUSY_LIMIT_MS = 90_000L

/** Обновление по нажатию запускаем сразу, так как WorkManager может отложить запрос на несколько минут. */
class RefreshAction : ActionCallback {
    override suspend fun onAction(
        context: Context,
        glanceId: GlanceId,
        parameters: ActionParameters,
    ) {
        val repository = AppContainer.get(context).repository
        // Если обновление уже идёт, оставляем его индикаторы и не запускаем второй запрос.
        if (repository.refreshing) return
        mark(context, glanceId, busy = true, done = false, failed = false)
        val result = repository.refresh(force = true)
        // Кратко показываем результат запроса, даже если расписание не изменилось.
        val failed = result is RefreshResult.Failed
        mark(context, glanceId, busy = false, done = !failed, failed = failed)
        delay(DONE_MS)
        mark(context, glanceId, busy = false, done = false, failed = false)
    }

    /** Отметка состояния и сразу перерисовка: запрос идёт заметные секунды. */
    private suspend fun mark(
        context: Context,
        glanceId: GlanceId,
        busy: Boolean,
        done: Boolean,
        failed: Boolean,
    ) {
        updateAppWidgetState(context, PreferencesGlanceStateDefinition, glanceId) { prefs ->
            prefs.toMutablePreferences().apply {
                this[ScheduleWidget.KEY_BUSY] = busy
                // Время запуска позволяет скрыть индикатор после прерванного обновления ([refreshing]).
                if (busy) this[ScheduleWidget.KEY_BUSY_AT] = System.currentTimeMillis()
                this[ScheduleWidget.KEY_DONE] = done
                this[ScheduleWidget.KEY_FAILED] = failed
            }
        }
        // Обновляем тот экземпляр виджета, на котором нажали кнопку.
        when (glanceId) {
            in widgetIds(context, ScheduleWidgetReceiver::class.java) ->
                ScheduleWidget().update(context, glanceId)

            in widgetIds(context, WeekWidgetReceiver::class.java) ->
                WeekWidget().update(context, glanceId)

            else -> NextLessonWidget().update(context, glanceId)
        }
    }

    private companion object {
        const val DONE_MS = 2000L
    }
}
