package ru.whensclass.widget

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import androidx.glance.GlanceId
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.state.PreferencesGlanceStateDefinition
import java.time.LocalDateTime
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filterNotNull
import ru.whensclass.AppContainer

/** Glance строит RemoteViews в потоке экрана. Пока рабочий стол закрыт, достаточно последнего снимка. */
internal class WidgetUpdates {
    private val covered = MutableStateFlow(false)
    private var pending = false

    @Synchronized
    fun deferRedraw(): Boolean {
        if (!covered.value) return false
        pending = true
        return true
    }

    /** Проверяем отложенный тик под той же блокировкой, что и запрос из фоновой задачи. */
    @Synchronized
    fun cover(value: Boolean): Boolean {
        covered.value = value
        if (value || !pending) return false
        pending = false
        return true
    }

    fun <T : Any> visible(states: Flow<T>): Flow<T> =
        states.combine(covered) { state, hidden -> state.takeUnless { hidden } }
            .filterNotNull().distinctUntilChanged()
}

/**
 * Перерисовать все виджеты так, чтобы корень перекомпоновался и в живой сессии. updateAll при живой
 * сессии (~45 с после отрисовки, в глубоком сне дольше) не перекомпонует корень, если не изменились
 * ни Preferences, ни WidgetState — звонок без сети был бы холостым. Поэтому в состояние каждого
 * виджета пишется новый [ScheduleWidget.KEY_TICK], а корень читает его через [moment].
 */
suspend fun redrawWidgets(context: Context) {
    if (AppContainer.store(context).widgetUpdates.deferRedraw()) return
    val tick = System.currentTimeMillis()
    listOf(
        ScheduleWidget() to ScheduleWidgetReceiver::class.java,
        WeekWidget() to WeekWidgetReceiver::class.java,
        NextLessonWidget() to NextLessonWidgetReceiver::class.java,
    ).forEach { (widget, receiver) ->
        widgetIds(context, receiver).forEach { id ->
            updateAppWidgetState(context, PreferencesGlanceStateDefinition, id) { prefs ->
                prefs.toMutablePreferences().apply { this[ScheduleWidget.KEY_TICK] = tick }
            }
            widget.update(context, id)
        }
    }
}

/**
 * Виджеты приёмника на экране — по списку системы, а не Glance: Glance узнаёт о виджете из onUpdate
 * и забывает вместе с данными приложения, и такой виджет без периодического обновления не
 * перерисовался бы никогда и стоял бы с заглушкой загрузки.
 */
internal fun widgetIds(context: Context, receiver: Class<*>): List<GlanceId> {
    val ids = runCatching {
        AppWidgetManager.getInstance(context).getAppWidgetIds(ComponentName(context, receiver))
    }.getOrNull() ?: return emptyList()
    val manager = GlanceAppWidgetManager(context)
    // Виджет могли снять после списка: один снятый не должен обрывать весь заход.
    return ids.toList().mapNotNull { id -> runCatching { manager.getGlanceIdBy(id) }.getOrNull() }
}

/**
 * Сейчас — с явной зависимостью от [ScheduleWidget.KEY_TICK]: корень, прочитавший его через
 * currentState, перекомпонуется на каждую перерисовку.
 */
@Suppress("UNUSED_PARAMETER")
internal fun moment(tick: Long?): LocalDateTime = collegeNow()
