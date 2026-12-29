package ru.whensclass.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import ru.whensclass.data.NoticeDto

internal data class NoticeButton(val label: String, val url: String)
internal data class NoticeContent(val body: AnnotatedString, val buttons: List<NoticeButton>)

private val link = Regex("""\[([^\]\n]{1,60})]\((https://[^\s()]+)\)""")
private val inline = Regex("""\*\*[^*\n]+\*\*|\*[^*\n]+\*|_[^_\n]+_|`[^`\n]+`|~~[^~\n]+~~|${link.pattern}""")

private val channelPost = Regex("""${Regex.escape(CHANNEL_URL)}/[0-9]+""")

// Только страницы проекта. Внешние приложения открываются по действию пользователя.
private fun destination(url: String): String? = when {
    url == CHANNEL_URL || channelPost.matches(url) -> "Telegram"
    url == VK_URL -> "ВКонтакте"
    url == "https://github.com/tomon-one/kogda-para" ||
        url == "https://github.com/tomon-one/kogda-para/releases" -> "GitHub"
    url == "https://kogda-para-nsk.ru" || url == "https://kogda-para-nsk.ru/" -> "Сайт"
    else -> null
}

internal fun noticeContent(notice: NoticeDto, accent: Color, open: (String) -> Unit): NoticeContent {
    val buttons = mutableListOf<NoticeButton>()
    val md = notice.md?.takeIf { it.isNotBlank() && it.length <= 960 }
    val lines = (md ?: notice.text).lines().filterNot { line ->
        val raw = line.trim()
        val match = if (md != null) link.matchEntire(raw) else null
        val url = match?.groupValues?.get(2) ?: raw
        val target = destination(url) ?: return@filterNot false
        val label = match?.groupValues?.get(1)?.trim() ?: target
        if (buttons.size == 2 || label.length !in 1..24) return@filterNot false
        buttons.add(NoticeButton(label, url))
    }
    val text = lines.joinToString("\n").trim()
    if (md == null || text.isEmpty()) return NoticeContent(AnnotatedString(text), buttons)
    val style = TextLinkStyles(SpanStyle(color = accent, textDecoration = TextDecoration.Underline))
    val body = buildAnnotatedString {
        var offset = 0
        for (match in inline.findAll(text)) {
            append(text.substring(offset, match.range.first))
            val token = match.value
            when {
                token.startsWith('[') -> {
                    val (_, label, url) = match.groupValues
                    if (destination(url) == null) append(label)
                    else withLink(LinkAnnotation.Clickable(url, style) { open(url) }) { append(label) }
                }
                token.startsWith("**") -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) {
                    append(token.removeSurrounding("**"))
                }
                token.startsWith("~~") -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) {
                    append(token.removeSurrounding("~~"))
                }
                token.startsWith('`') -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) {
                    append(token.substring(1, token.lastIndex))
                }
                else -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(token.substring(1, token.lastIndex)) }
            }
            offset = match.range.last + 1
        }
        append(text.substring(offset))
    }
    return NoticeContent(body, buttons)
}

@Composable
internal fun Announcement(notice: NoticeDto) {
    val context = LocalContext.current
    val accent = MaterialTheme.colorScheme.primary
    val content = remember(notice, context, accent) { noticeContent(notice, accent) { openLink(context, it) } }
    CardFrame(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
        val button = content.buttons.singleOrNull()
        val spacing = Arrangement.spacedBy(8.dp)
        if (button != null && button.label.length <= 14 && content.body.length in 1..60 &&
            '\n' !in content.body && scaledWidth() >= 340f
        ) {
            Row(
                Modifier.padding(start = 14.dp, end = 8.dp, top = 6.dp, bottom = 6.dp),
                horizontalArrangement = spacing, verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(content.body, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                LinkButton(button.label, button.url, Modifier)
            }
        } else Column(
            Modifier.heightIn(max = 168.dp).verticalScroll(rememberScrollState()).padding(12.dp),
            verticalArrangement = spacing,
        ) {
            if (content.body.isNotEmpty()) Text(content.body, style = MaterialTheme.typography.bodyMedium)
            if (content.buttons.isNotEmpty()) Row(horizontalArrangement = spacing) {
                for (button in content.buttons) LinkButton(button.label, button.url, Modifier.weight(1f))
            }
        }
    }
}
