package ru.whensclass

import androidx.work.Configuration
import kotlinx.coroutines.CancellationException
import android.util.Log
import android.app.Application
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.notify.Notifications
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import ru.whensclass.work.MidnightUpdater
import ru.whensclass.work.SyncWorker

class WhensClassApp : Application(), Configuration.Provider {
    override val workManagerConfiguration: Configuration
        get() = Configuration.Builder().build()

    internal val container by lazy { AppContainer(this) }
    private val background = CoroutineScope(Dispatchers.Default)
    private var scheduledExact: Boolean? = null

    internal fun coverWidgets(covered: Boolean) {
        if (container.store.widgetUpdates.cover(covered)) {
            // Корутину экрана Android отменит при закрытии приложения.
            background.launch { container.repository.redrawWidgets() }
        }
    }

    override fun onCreate() {
        super.onCreate()
        Notifications.ensureChannels(this)
        background.launch { SyncWorker.schedule(this@WhensClassApp) }
        background.launch {
            val store = AppContainer.store(this@WhensClassApp)
            // До 0.1.4 в снимке оставались пары соседней подгруппы.
            bestEffort("Перенос групп") { store.migrateGroups() }
            bestEffort("Сброс отметки о старой версии") { store.forgetUnsupportedAfterUpdate() }
        }
        refreshAlarms()
    }

    // Первый onResume и повороты экрана не должны заново ставить те же будильники.
    internal fun refreshAlarms(): Boolean {
        val allowed = LessonAlarms.exactAllowed(this)
        if (scheduledExact != allowed) {
            scheduledExact = allowed
            LessonAlarms.reschedule(this)
            background.launch { MidnightUpdater.schedule(this@WhensClassApp) }
        }
        return allowed
    }
}

/** Сбой вспомогательного действия не отменяет основное. В журнал не выводим данные ответа. */
internal inline fun bestEffort(action: String, block: () -> Unit) {
    try {
        block()
    } catch (cancelled: CancellationException) {
        throw cancelled
    } catch (error: Exception) {
        Log.w("WhensClass", "$action — ${error.javaClass.simpleName}")
    }
}
