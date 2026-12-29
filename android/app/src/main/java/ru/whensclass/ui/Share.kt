package ru.whensclass.ui

import android.content.Intent
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import ru.whensclass.R

private const val SITE = "https://kogda-para-nsk.ru"

@Composable
fun ShareButton(modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    if (open) ShareDialog { open = false }
    ActionButton("Поделиться", { open = true }, modifier, top = 0.dp)
}

@Composable
private fun ShareDialog(onDismiss: () -> Unit) {
    val context = LocalContext.current
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Поделиться") },
        text = {
            Column(
                modifier = Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Image(
                    painter = painterResource(R.drawable.share_qr),
                    contentDescription = "QR-код со ссылкой на сайт",
                    modifier = Modifier.size(200.dp).clip(RoundedCornerShape(12.dp)),
                )
                Text(SITE.removePrefix("https://"), style = MaterialTheme.typography.bodyMedium)
                Column(Modifier.fillMaxWidth().padding(top = 4.dp)) {
                    Button(
                        onClick = {
                            val intent = Intent(Intent.ACTION_SEND)
                                .setType("text/plain")
                                .putExtra(Intent.EXTRA_TEXT, "«Когда пара?» — расписание НГОК: $SITE")
                            try {
                                context.startActivity(Intent.createChooser(intent, null))
                                onDismiss()
                            } catch (_: android.content.ActivityNotFoundException) {
                                copyToClipboard(context, "Сайт «Когда пара?»", SITE)
                            }
                        },
                        modifier = Modifier.fillMaxWidth(),
                    ) { Text("Отправить") }
                    TextButton(
                        onClick = { copyToClipboard(context, "Сайт «Когда пара?»", SITE) },
                        modifier = Modifier.fillMaxWidth(),
                    ) { Text("Скопировать ссылку") }
                }
            }
        },
        confirmButton = {},
    )
}
