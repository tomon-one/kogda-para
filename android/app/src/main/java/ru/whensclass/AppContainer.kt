package ru.whensclass

import android.content.Context
import ru.whensclass.data.AppUpdate
import ru.whensclass.data.ScheduleApi
import ru.whensclass.data.ScheduleRepository
import ru.whensclass.data.ScheduleStore

/**
 * Общие зависимости экранов, виджетов и фоновых задач.
 */
class AppContainer(context: Context) {
    private val app = context.applicationContext
    val store = ScheduleStore(app)
    private val api by lazy { ScheduleApi(app.cacheDir, context = app) }
    val repository by lazy { ScheduleRepository(app, api, store) }
    val updates by lazy { AppUpdate(app, api) }

    companion object {
        /** Короткий путь к хранилищу для виджетов. */
        fun store(context: Context): ScheduleStore = get(context).store

        fun get(context: Context): AppContainer =
            (context.applicationContext as WhensClassApp).container
    }
}
