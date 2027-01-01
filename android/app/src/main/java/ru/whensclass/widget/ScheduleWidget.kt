package ru.whensclass.widget

import ru.whensclass.bestEffort
import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.glance.GlanceId
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.currentState
import androidx.glance.state.PreferencesGlanceStateDefinition
import java.time.LocalDate
import java.time.LocalDateTime
import ru.whensclass.AppContainer
import ru.whensclass.data.ScheduleDto

/**
 * Дневной виджет показывает последний локальный снимок и время проверки.
 * За загрузку из сети отвечает [ru.whensclass.work.SyncWorker].
 */
class ScheduleWidget : GlanceAppWidget() {

    override val stateDefinition = PreferencesGlanceStateDefinition
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val store = AppContainer.get(context).store
        // При ошибке чтения хранилища показываем пояснение вместо пустого виджета.
        val first = runCatching { store.widgetState() }.getOrNull()

        provideContent {
            // Glance не вызывает provideGlance при каждой перерисовке. Наблюдаем за [ScheduleStore.widgetStates]
            // внутри разметки и используем сохранённый снимок уже в первом кадре.
            val state by store.widgetStates.collectAsState(initial = first)
            val schedule = state?.schedule
            // Палитра своя (WidgetColors): оболочки слишком по-разному понимают динамические цвета.
            val colors = WidgetColors.resolve(context, ThemeChoice.from(state?.theme))
            // Передаём время из корня, поскольку Compose может пропустить Content при неизменных параметрах.
            val now = moment(currentState(KEY_TICK))
            val base = currentState(KEY_DAY_BASE)?.let { LocalDate.ofEpochDay(it) }
            val offset = dayOffset(base, currentState(KEY_DAY_OFFSET) ?: 0, now)
            ScheduleWidgetContent(
                schedule, state?.groupName, state?.fetchedAt ?: 0L, colors, now,
                day = dayBase(base, schedule, now).plusDays(offset.toLong()),
                offset = offset,
                busy = refreshing(),
                done = currentState(KEY_DONE) == true,
                failed = currentState(KEY_FAILED) == true,
                serverBroken = state?.serverBroken == true,
                editing = state?.editing == true,
                gone = state?.gone == true,
                unsupported = state?.unsupported == true,
                sourceUrl = state?.sourceUrl,
                subjects = state?.subjects ?: ru.whensclass.data.SubjectNames(),
            )
        }
    }

    /** Смену суток определяем по сохранённой дате. Будильник может задержаться или сброситься при перезагрузке. */
    suspend fun newDay(context: Context): Boolean {
        val store = AppContainer.get(context).store
        val today = collegeToday().toString()
        if (store.lastWidgetDay() == today) return false
        // Даже при ошибке записи даты нужно сбросить смещение дня.
        bestEffort("Запись даты виджета") { store.setLastWidgetDay(today) }
        return true
    }

    suspend fun resetDayOffset(context: Context) {
        widgetIds(context, ScheduleWidgetReceiver::class.java).forEach { id ->
            updateAppWidgetState(context, PreferencesGlanceStateDefinition, id) { prefs ->
                prefs.toMutablePreferences().apply {
                    this[KEY_DAY_OFFSET] = 0
                    remove(KEY_DAY_BASE)
                }
            }
            update(context, id)
        }
    }

    companion object {
        val KEY_DAY_OFFSET = intPreferencesKey("day_offset")
        /** День, от которого считается [KEY_DAY_OFFSET]: день открытия в минуту первого листания. */
        val KEY_DAY_BASE = longPreferencesKey("day_base")

        /** Идёт ли сейчас обновление: нажатие должно отзываться сразу. */
        val KEY_BUSY = booleanPreferencesKey("busy")
        val KEY_BUSY_AT = longPreferencesKey("busy_at")
        val KEY_DONE = booleanPreferencesKey("done")
        val KEY_FAILED = booleanPreferencesKey("failed")

        /** Меняется при каждой перерисовке — см. [redrawWidgets]. */
        val KEY_TICK = longPreferencesKey("tick")

        /** Виджет листает неделю в обе стороны; дальше — в приложении, там две недели. */
        const val MAX_OFFSET = 6
    }
}

/** Игнорируем вчерашнее смещение, если из-за фоновых ограничений не сработал будильник смены суток. */
internal fun dayOffset(stored: LocalDate?, offset: Int, now: LocalDateTime): Int =
    if (stored != null && stored.isBefore(now.toLocalDate())) 0 else offset

internal fun dayBase(stored: LocalDate?, schedule: ScheduleDto?, now: LocalDateTime): LocalDate =
    stored?.takeIf { !it.isBefore(now.toLocalDate()) }
        ?: ru.whensclass.ui.openingDay(schedule?.bellsOn(now.toLocalDate()).orEmpty(), now)
