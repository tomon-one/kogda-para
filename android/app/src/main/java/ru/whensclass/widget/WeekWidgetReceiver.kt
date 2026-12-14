package ru.whensclass.widget

import androidx.glance.appwidget.GlanceAppWidget

class WeekWidgetReceiver : OwnWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = WeekWidget()
}
