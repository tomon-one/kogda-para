package ru.whensclass.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp

/** Ссылка на диагностику доступна и на экранах выбора, пока пользователь ещё не может открыть настройки. */
@Composable
fun ReportLink(
    load: suspend () -> String,
    modifier: Modifier = Modifier,
    asButton: Boolean = false,
) {
    var open by remember { mutableStateOf(false) }
    if (open) ReportDialog(load) { open = false }

    if (asButton) {
        ActionButton("Сведения для отчёта", { open = true }, modifier, top = 0.dp)
        return
    }
    Text(
        "Сведения для отчёта",
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = modifier
            .clickable { open = true }
            .padding(vertical = 8.dp),
    )
}

/** Отчёт [collectDiagnostics] дополняет снимок экрана номером сборки и сведениями о последнем ответе сервера. */
@Composable
private fun ReportDialog(load: suspend () -> String, onDismiss: () -> Unit) {
    val context = LocalContext.current
    var report by remember { mutableStateOf<String?>(null) }
    // Ошибку сбора диагностики обрабатываем отдельно, чтобы отчёт оставался доступным.
    LaunchedEffect(Unit) {
        report = runCatching { load() }
            // Показываем сообщение ошибки, поскольку R8 может переименовать класс исключения.
            .getOrElse { "Собрать не вышло: " + (it.message ?: "без объяснения") }
    }
    val text = report

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Сведения для отчёта") },
        text = {
            // На маленьком экране с заголовком и кнопками список упирается в край.
            Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                val link = MaterialTheme.colorScheme.primary
                Text(
                    // До отправки показываем весь текст, включая модель телефона, часовой пояс и имя выбранного преподавателя.
                    buildAnnotatedString {
                        append("Пришлите это автору в Telegram: ")
                        withLink(
                            LinkAnnotation.Url(
                                "https://t.me/toomonn",
                                TextLinkStyles(SpanStyle(color = link, fontWeight = FontWeight.SemiBold)),
                            ),
                        ) { append("@toomonn") }
                        append(" — вместе с жалобой. Всё, что уйдёт, — ниже: посмотрите перед отправкой.")
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.surfaceVariant,
                    modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
                ) {
                    Text(
                        text ?: "Сбор сведений…",
                        style = MaterialTheme.typography.bodySmall,
                        // Моноширинный шрифт отделяет текст отчёта от пояснений.
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.padding(10.dp),
                    )
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = {
                    text?.let { copyToClipboard(context, "Отчёт «Когда пара?»", it) }
                    onDismiss()
                },
                enabled = text != null,
            ) { Text("Скопировать") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Закрыть") } },
    )
}
