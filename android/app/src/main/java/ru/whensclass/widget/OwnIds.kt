package ru.whensclass.widget

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.glance.appwidget.GlanceAppWidgetReceiver

/**
 * Только свои id. Приёмники экспортированы (иначе система не доставит обновление), а
 * APPWIDGET_UPDATE не защищённая рассылка: чужое приложение может прислать id одного виджета
 * приёмнику другого.
 */
private fun GlanceAppWidgetReceiver.ownIds(
    context: Context,
    manager: AppWidgetManager,
    ids: IntArray,
): IntArray {
    val mine = runCatching { manager.getAppWidgetIds(ComponentName(context, this::class.java)) }
        .getOrNull() ?: return IntArray(0)
    return ids.filter { it in mine }.toIntArray()
}

/**
 * Приёмник виджета, слушающий только свои id — во всех входах, не только в onUpdate: чужое
 * приложение может прислать DEBUG_UPDATE (Glance подставит все id), APPWIDGET_UPDATE_OPTIONS с
 * чужим id и APPWIDGET_DELETED (сотрёт состояние).
 */
abstract class OwnWidgetReceiver : GlanceAppWidgetReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        // Отладочная рассылка Glance: ни система, ни само приложение её не шлют.
        if (intent.action == DEBUG_UPDATE) return
        super.onReceive(context, intent)
    }

    final override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray) {
        val ids = ownIds(context, appWidgetManager, appWidgetIds)
        if (ids.isEmpty()) return
        super.onUpdate(context, appWidgetManager, ids)
        afterUpdate(context)
    }

    protected open fun afterUpdate(context: Context) {}

    override fun onAppWidgetOptionsChanged(
        context: Context,
        appWidgetManager: AppWidgetManager,
        appWidgetId: Int,
        newOptions: Bundle,
    ) {
        if (ownIds(context, appWidgetManager, intArrayOf(appWidgetId)).isEmpty()) return
        super.onAppWidgetOptionsChanged(context, appWidgetManager, appWidgetId, newOptions)
    }

    override fun onDeleted(context: Context, appWidgetIds: IntArray) {
        // Настоящий удалённый виджет в списках системы не значится, а живой значится: живые id
        // (любого из трёх виджетов) не стираем.
        val manager = AppWidgetManager.getInstance(context)
        val live = RECEIVERS.flatMap { cls ->
            runCatching { manager.getAppWidgetIds(ComponentName(context, cls)).toList() }.getOrElse { return }
        }.toSet()
        val ids = appWidgetIds.filter { it !in live }.toIntArray()
        if (ids.isNotEmpty()) super.onDeleted(context, ids)
    }

    private companion object {
        const val DEBUG_UPDATE = "androidx.glance.appwidget.action.DEBUG_UPDATE"
        val RECEIVERS = listOf(
            ScheduleWidgetReceiver::class.java,
            WeekWidgetReceiver::class.java,
            NextLessonWidgetReceiver::class.java,
        )
    }
}
