package ru.whensclass.work

import ru.whensclass.bestEffort
import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.time.LocalDateTime
import java.util.concurrent.TimeUnit
import ru.whensclass.AppContainer
import ru.whensclass.data.RefreshResult
import ru.whensclass.data.exams
import ru.whensclass.data.notifyChangesEnabled
import ru.whensclass.widget.millisOf
import ru.whensclass.widget.refreshOffset

/** Периодическое обновление расписания в фоне. */
class SyncWorker(context: Context, params: WorkerParameters) :
    CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        val container = AppContainer.get(applicationContext)
        if (BELL in tags) {
            val at = inputData.getLong(BELL, 0)
            if (System.currentTimeMillis() - at in 0L until 300_000L) {
                container.repository.refresh(ifOlderThan = at)
            }
            return Result.success()
        }
        val due = if (runAttemptCount == 0) inputData.getLong(BELL, Long.MAX_VALUE) else Long.MAX_VALUE
        val widgetRequest = inputData.getLong(WIDGET_REQUEST, 0L).takeIf { it > 0 && runAttemptCount == 0 }
        val result = container.repository.refresh(ifOlderThan = due, widgetRequest = widgetRequest)
        if (result != RefreshResult.NoGroup && container.store.notifyChangesEnabled()) container.repository.exams()
        // Заодно смотрим, не вышла ли новая сборка.
        bestEffort("Проверка обновлений") { container.updates.announceIfNew(container.store) }
        // Повтор с паузой — только у разовой работы: у периодической retry() подменяет час
        // экспоненциальной паузой до пяти часов.
        return when {
            result is RefreshResult.Failed && ONE_SHOT_TAG in tags -> Result.retry()
            else -> Result.success()
        }
    }

    companion object {
        private const val PERIODIC = "sync"
        private const val ONE_SHOT = "sync-now"
        private const val ONE_SHOT_TAG = "sync-one-shot"
        private const val BELL = "sync-bell"
        private const val WIDGET_REQUEST = "widget-request"

        private fun request(bell: LocalDateTime?) = OneTimeWorkRequestBuilder<SyncWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .apply {
                if (bell != null) {
                    val at = millisOf(bell.plusSeconds(refreshOffset.toLong()))
                    setInputData(androidx.work.workDataOf(BELL to at))
                    setInitialDelay((at - System.currentTimeMillis()).coerceAtLeast(0), TimeUnit.MILLISECONDS)
                }
            }

        fun atBell(context: Context, slot: LocalDateTime) {
            val request = request(slot).addTag(BELL).build()
            WorkManager.getInstance(context).enqueueUniqueWork(BELL, ExistingWorkPolicy.REPLACE, request)
        }

        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<SyncWorker>(1, TimeUnit.HOURS)
                .setConstraints(
                    Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
                )
                .build()
            WorkManager.getInstance(context)
                .enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, request)
        }

        /**
         * Разовое обновление при открытии, смене группы или смене суток. Без
         * setExpedited: на Android 8–11 срочная работа требует getForegroundInfo, без него
         * WorkManager 2.11 валит её до doWork.
         */
        fun now(context: Context, bell: LocalDateTime? = null, fromWidget: Boolean = false) {
            val widget = fromWidget && bell == null
            val request = request(bell).addTag(ONE_SHOT_TAG)
                .apply {
                    // При замене APK Android запрашивает виджет прямо перед запуском экрана.
                    // Виджет сразу рисуется из кэша. Дадим экрану выполнить общую проверку расписания.
                    if (widget) {
                        setInputData(androidx.work.workDataOf(WIDGET_REQUEST to System.currentTimeMillis()))
                        setInitialDelay(2, TimeUnit.SECONDS)
                    }
                }
                // Повторяет только разовая (periodic всегда success): без своей паузы WorkManager
                // берёт 30 с с удвоением, и серия отказов за полчаса набрала бы «сервер не
                // отвечает» сама.
                .setBackoffCriteria(androidx.work.BackoffPolicy.EXPONENTIAL, 10, TimeUnit.MINUTES)
                .build()
            // Отложенный запрос виджета не должен отменять проверку при смене группы или суток.
            WorkManager.getInstance(context)
                .enqueueUniqueWork(if (widget) WIDGET_REQUEST else ONE_SHOT, ExistingWorkPolicy.REPLACE, request)
        }
    }
}
