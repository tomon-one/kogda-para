package ru.whensclass.ui

import androidx.core.net.toUri
import android.content.Intent
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

/**
 * Ссылка на онлайн-занятие: хост с хвостом адреса и две кнопки. Полный адрес не показывается — не
 * влезает и раздувает строку. «Открыть» первой: нужна чаще; «Копировать» — чтобы переслать.
 */
@Composable
internal fun OnlineLink(url: String, muted: Boolean = false, narrow: Boolean = false, compact: Boolean = false) {
    val context = LocalContext.current
    Column(modifier = Modifier.fillMaxWidth()) {
        // Куда ведёт кнопка: ссылку вписывает руками любой, кто правит таблицу. Хост не с площадки
        // вебинаров колледжа — предупреждаем прямо.
        val known = remember(url) { ru.whensclass.data.isKnownWebinar(url) }
        val color = if (known) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error
        // Адрес — только чужой, как предупреждение. Хост ужимается, хвост — нет: ради последних цифр он и показан.
        if (!known) Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = if (narrow) Arrangement.Center else Arrangement.Start,
        ) {
            Text(
                if (known) host(url) else "чужой адрес: " + host(url),
                style = MaterialTheme.typography.bodySmall,
                color = color,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false),
            )
            linkEnd(url)?.let {
                Text(
                    " · …/$it",
                    style = MaterialTheme.typography.bodySmall,
                    color = color,
                    maxLines = 1,
                    softWrap = false,
                )
            }
        }
        // Отступ от строки «Онлайн»: без него плашка места садилась на кнопку.
        val openColor = if (muted) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.online
        val copyColor = MaterialTheme.colorScheme.onSurfaceVariant
        if (narrow) {
            FlowRow(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterHorizontally),
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                LinkButton("Открыть", openColor, compact) { openLink(context, url) }
                LinkButton("Копировать", copyColor, compact) { copyLink(context, url) }
            }
        } else Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 6.dp)) {
            // Прошедшая пара: ссылка ещё работает, но не зовёт.
            LinkButton("Открыть", openColor) { openLink(context, url) }
            LinkButton("Копировать", copyColor) { copyLink(context, url) }
        }
    }
}

/**
 * «https://my.mts-link.ru/j/100000004/20000000626» -> «20000000626»: хвост к хосту, «my.mts-link.ru
 * · …/20000000626». По хвосту отличают три пары подряд в одной комнате от трёх разных, по хосту —
 * фишинговую ссылку от настоящей.
 */
private fun linkEnd(url: String): String? =
    runCatching { url.toUri().pathSegments }
        .getOrNull()
        ?.lastOrNull { it.isNotBlank() }
        ?.takeLast(16)

/** «https://my.mts-link.ru/j/144...» -> «my.mts-link.ru»: запасной вид без пути. */
private fun host(url: String): String =
    runCatching { url.toUri().host }.getOrNull()?.removePrefix("www.") ?: url

@Composable
private fun LinkButton(label: String, color: Color, compact: Boolean = false, onClick: () -> Unit) {
    TextButton(
        onClick = onClick,
        // Поля и высота меньше обычных, чтобы пара с вебинаром не распухала; область нажатия
        // Compose держит не меньше 48 dp.
        modifier = Modifier.height(if (compact) 26.dp else 28.dp),
        contentPadding = PaddingValues(horizontal = if (compact) 5.dp else 10.dp, vertical = 0.dp),
        // Залитая плашка своего цвета: кнопку видно и без рамки.
        shape = RoundedCornerShape(10.dp),
        colors = ButtonDefaults.textButtonColors(contentColor = color, containerColor = color.copy(alpha = 0.14f)),
    ) {
        // В одну строку с многоточием: кнопка остаётся своей высоты.
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold,
            maxLines = 1,
            overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
        )
    }
}

internal fun openLink(context: android.content.Context, url: String) {
    val uri = url.toUri()
    if (uri.host.isNullOrEmpty() || (!uri.scheme.equals("https", true) && !uri.scheme.equals("http", true))) return
    val intent = Intent(Intent.ACTION_VIEW, uri)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    runCatching { context.startActivity(intent) }.onFailure {
        Toast.makeText(context, "Нечем открыть ссылку", Toast.LENGTH_SHORT).show()
    }
}

private fun copyLink(context: android.content.Context, url: String) =
    copyToClipboard(context, "Ссылка на занятие", url, "Ссылка скопирована")
