package ru.whensclass.widget

import androidx.glance.appwidget.GlanceAppWidget

class NextLessonWidgetReceiver : OwnWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NextLessonWidget()
}
