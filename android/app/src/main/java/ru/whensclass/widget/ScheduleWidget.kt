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
 * Дневной виджет. Рисуется только из локального хранилища, в сеть не ходит (обновляет
 * [ru.whensclass.work.SyncWorker]). Без сети показывает последнее известное и говорит, когда это
 * было.
 */
class ScheduleWidget : GlanceAppWidget() {

    override val stateDefinition = PreferencesGlanceStateDefinition
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val store = AppContainer.get(context).store
        // Хранилище не открылось (бывает при обновлении приложения) — виджет должен сказать об
        // этом, а не остаться пустым.
        val first = runCatching { store.widgetState() }.getOrNull()

        provideContent {
            // Следим за хранилищем из самой разметки: provideGlance на перерисовку заново не
            // зовётся ([ScheduleStore.widgetStates]). Первое значение — прочитанное: иначе первый
            // кадр моргнул бы «ещё не загружено».
            val state by store.widgetStates.collectAsState(initial = first)
            val schedule = state?.schedule
            // Палитра своя (WidgetColors): оболочки слишком по-разному понимают динамические цвета.
            val colors = WidgetColors.resolve(context, ThemeChoice.from(state?.theme))
            // Часы — только здесь и дальше параметром: корень перекомпонуется на каждую
            // перерисовку, а Content с теми же входами Compose пропускает, и «сегодня» внутри
            // замирало бы.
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

    /**
     * Сменились ли сутки с прошлой проверки — чтобы утром виджет показывал сегодня, а не вчерашнее
     * «завтра». По дате в хранилище, а не по часу будильника: он неточный и не переживает
     * перезагрузку.
     */
    suspend fun newDay(context: Context): Boolean {
        val store = AppContainer.get(context).store
        val today = collegeToday().toString()
        if (store.lastWidgetDay() == today) return false
        // Не записалось (память забита) — сутки всё равно сменились.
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

/**
 * Сдвиг листания: листали в прошлые сутки — не в счёт. Сброс на смене суток делает будильник, но
 * где фон ограничен, он не приходит, и вчерашний сдвиг лёг бы на новый день.
 */
internal fun dayOffset(stored: LocalDate?, offset: Int, now: LocalDateTime): Int =
    if (stored != null && stored.isBefore(now.toLocalDate())) 0 else offset

internal fun dayBase(stored: LocalDate?, schedule: ScheduleDto?, now: LocalDateTime): LocalDate =
    stored?.takeIf { !it.isBefore(now.toLocalDate()) }
        ?: ru.whensclass.ui.openingDay(schedule?.bellsOn(now.toLocalDate()).orEmpty(), now)
