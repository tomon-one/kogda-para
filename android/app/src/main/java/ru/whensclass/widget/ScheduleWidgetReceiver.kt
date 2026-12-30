package ru.whensclass.widget

import android.content.Context
import androidx.glance.appwidget.GlanceAppWidget
import ru.whensclass.work.SyncWorker

class ScheduleWidgetReceiver : OwnWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ScheduleWidget()

    override fun afterUpdate(context: Context) = SyncWorker.now(context, fromWidget = true)
}
