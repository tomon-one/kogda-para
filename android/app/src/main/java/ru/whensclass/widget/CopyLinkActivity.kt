package ru.whensclass.widget

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import ru.whensclass.data.isKnownWebinar
import ru.whensclass.ui.copyToClipboard

/** Временная Activity получает фокус для копирования ссылки из виджета и сразу закрывается. */
class CopyLinkActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        copy(intent?.getStringExtra(EXTRA_URL))
        finish()
        // Отключаем анимацию временного окна.
        if (android.os.Build.VERSION.SDK_INT >= 34) {
            overrideActivityTransition(OVERRIDE_TRANSITION_CLOSE, 0, 0)
        } else {
            @Suppress("DEPRECATION")
            overridePendingTransition(0, 0)
        }
    }

    private fun copy(url: String?) {
        if (url.isNullOrBlank()) return
        // Перед копированием повторно проверяем домен ссылки.
        if (!isKnownWebinar(url)) {
            Toast.makeText(this, "Ссылка на чужой адрес — откройте пару в приложении", Toast.LENGTH_LONG).show()
            return
        }
        copyToClipboard(this, "Ссылка на занятие", url, "Ссылка скопирована")
    }

    companion object {
        private const val EXTRA_URL = "url"

        fun intent(context: Context, url: String): Intent =
            Intent(context, CopyLinkActivity::class.java)
                .putExtra(EXTRA_URL, url)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}
