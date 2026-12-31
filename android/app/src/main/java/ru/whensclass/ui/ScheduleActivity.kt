package ru.whensclass.ui

import ru.whensclass.bestEffort
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import androidx.lifecycle.lifecycleScope
import ru.whensclass.AppContainer
import ru.whensclass.WhensClassApp
import ru.whensclass.data.ScreenState
import kotlinx.coroutines.Dispatchers
import ru.whensclass.notify.Notifications
import ru.whensclass.work.SyncWorker

class ScheduleActivity : ComponentActivity() {
    internal var pendingIcon by mutableStateOf<LauncherIcon?>(null)

    // Разрешения и состояние телефона меняются в его настройках, за пределами приложения, — поэтому
    // перечитываются при каждом возвращении (onResume). Точное время напоминаний.
    private val exactAlarms = mutableStateOf(false)

    // Уведомления.
    private val notifications = mutableStateOf(true)

    // Первый onResume идёт сразу за onCreate, где расписание уже запрошено: второй запрос подряд ни к чему.
    private var started = false
    /** Экран пересоздан поворотом: ближайший onStart — не открытие. */
    private var rotated = false

    /**
     * С чем открыли: день из виджета, настройки из уведомления о версии. [seq] растёт на каждое
     * нажатие по живому экрану: SINGLE_TOP — экран не пересоздаётся, а получает onNewIntent (со
     * своими вкладкой, поиском и прокруткой).
     */
    private data class Opened(val day: String?, val update: Boolean, val exams: Boolean, val seq: Int)

    private val opened = mutableStateOf(Opened(null, false, false, 0))

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        opened.value = Opened(
            intent.getStringExtra(EXTRA_DAY),
            intent.getBooleanExtra(EXTRA_UPDATE, false),
            intent.getBooleanExtra(EXTRA_EXAMS, false),
            opened.value.seq + 1,
        )
        // Нажатие поверх открытого экрана: onStart не будет, считаем здесь; из фона посчитает onStart.
        if (lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)) countOpen()
    }

    override fun onStart() {
        super.onStart()
        // Каждое появление на экране — открытие, возвращение из фона тоже; поворот — нет.
        if (rotated) rotated = false else countOpen()
    }

    private fun countOpen() {
        lifecycleScope.launch(Dispatchers.IO) {
            bestEffort("Счётчик открытий") { AppContainer.store(applicationContext).countOpen() }
        }
    }

    override fun onResume() {
        super.onResume()
        (application as WhensClassApp).coverWidgets(!isInMultiWindowMode)
        // Часы экрана пересчитываются при каждом возвращении: см. rememberNow.
        ScreenClock.resumes++
        // Расписание — при каждом открытии и при возврате из фона: Activity жива, onCreate не зовётся.
        if (started) SyncWorker.now(this)
        started = true
        notifications.value = Notifications.allowed(this)
        exactAlarms.value = (application as WhensClassApp).refreshAlarms()
    }

    override fun onPause() {
        (application as WhensClassApp).coverWidgets(false)
        super.onPause()
    }

    override fun onMultiWindowModeChanged(isInMultiWindowMode: Boolean, newConfig: android.content.res.Configuration) {
        super.onMultiWindowModeChanged(isInMultiWindowMode, newConfig)
        if (lifecycle.currentState == androidx.lifecycle.Lifecycle.State.RESUMED) {
            (application as WhensClassApp).coverWidgets(!isInMultiWindowMode)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Пока Android готовит окно, читаем расписание, роль и тему одним снимком.
        val screen = mutableStateOf<ScreenState?>(null)
        lifecycleScope.launch(Dispatchers.Default) {
            AppContainer.store(applicationContext).screen.collect { screen.value = it }
        }
        // После установки сохранённое расписание может устареть. Проверяем его, пока готовится первый кадр.
        val opening = mutableStateOf(true)
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                AppContainer.get(applicationContext).repository.refresh()
            } finally {
                opening.value = false
            }
        }
        val savedIcon = savedInstanceState?.getString(KEY_ICON)
        if (savedIcon != null) pendingIcon = LauncherIcon.entries.find { it.name == savedIcon }
        enableEdgeToEdge()
        rotated = savedInstanceState != null

        // Виджет мог попросить конкретный день, а уведомление о версии — настройки с кнопкой установки.
        opened.value = Opened(
            intent?.getStringExtra(EXTRA_DAY),
            intent?.getBooleanExtra(EXTRA_UPDATE, false) == true,
            intent?.getBooleanExtra(EXTRA_EXAMS, false) == true,
            // После поворота — прежний счёт: экран помнит исполненные нажатия, и с нуля счёл бы старое новым.
            savedInstanceState?.getInt(KEY_SEQ) ?: 0,
        )
        setContent {
            val open = opened.value
            val snapshot = screen.value
            App(
                snapshot = snapshot,
                loading = snapshot?.shownSchedule == null && opening.value,
                startDay = open.day,
                openUpdate = open.update,
                openExams = open.exams,
                openSeq = open.seq,
                exactAlarms = exactAlarms.value,
                notifications = notifications.value,
            )
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(KEY_SEQ, opened.value.seq)
        pendingIcon?.let { outState.putString(KEY_ICON, it.name) }
    }

    override fun onStop() {
        super.onStop()
        // Android закрывает окно, запущенное через отключаемый ярлык.
        if (isChangingConfigurations) return
        val icon = pendingIcon ?: return
        pendingIcon = null
        applyLauncherIcon(this, icon)
    }

    companion object {
        private const val KEY_SEQ = "seq"
        private const val KEY_ICON = "launcher_icon"
        const val EXTRA_DAY = "day"
        const val EXTRA_EXAMS = "exams"
        const val EXTRA_UPDATE = "update"
    }
}
