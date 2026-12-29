package ru.whensclass.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import ru.whensclass.data.NoticeDto

class AnnouncementTest {
    private val poll = "$CHANNEL_URL/44"
    private val notice = NoticeDto("Выбираем лого\n$poll", "2027-01-05T17:00:00Z")

    private fun content(md: String? = null) = noticeContent(notice.copy(md = md), Color.Red) {}

    @Test fun oldNoticeGetsAButtonWithoutPrintingTheUrl() {
        assertEquals("Выбираем лого", content().body.text)
        assertEquals(listOf(NoticeButton("Telegram", poll)), content().buttons)
    }

    @Test fun emphasisLinksAndButtons() {
        val message = content("**Логотип** для *приложения*\n[Варианты]($CHANNEL_URL/43) уже в канале.\n" +
            "[Проголосовать]($poll)\n[Сайт](https://kogda-para-nsk.ru)")
        assertEquals("Логотип для приложения\nВарианты уже в канале.", message.body.text)
        assertTrue(message.body.spanStyles.any { it.item.fontWeight == FontWeight.Bold })
        assertTrue(message.body.spanStyles.any { it.item.fontStyle == FontStyle.Italic })
        assertEquals(1, message.body.getLinkAnnotations(0, message.body.length).size)
        assertEquals(listOf("Проголосовать", "Сайт"), message.buttons.map { it.label })
        assertEquals(poll, message.buttons.first().url)
    }

    @Test fun noActionForUnrelatedOrMalformedLinks() {
        for (url in listOf("intent://x", "http://t.me/kogda_para_news", "$CHANNEL_URL.bad",
            "$poll/extra", "https://t.me@other.invalid/kogda_para_news", "$poll?redirect=x")) {
            val message = content("[Открыть]($url)")
            assertTrue(message.buttons.isEmpty())
            assertTrue(message.body.getLinkAnnotations(0, message.body.length).isEmpty())
        }
        assertEquals("**Текст", content("**Текст").body.text)
        assertEquals(content(), content(" "))
    }
}
