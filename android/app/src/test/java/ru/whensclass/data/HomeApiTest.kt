package ru.whensclass.data

import com.sun.net.httpserver.HttpServer
import java.io.ByteArrayOutputStream
import java.net.InetSocketAddress
import java.time.LocalDate
import java.util.concurrent.LinkedBlockingQueue
import java.util.zip.GZIPOutputStream
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class HomeApiTest {
    @get:Rule
    val temporary = TemporaryFolder()

    @Test
    fun incompleteCatalogIsNotAnEmptyCatalog() {
        val json = kotlinx.serialization.json.Json
        val partial = """{"gen":"G"}"""
        org.junit.Assert.assertThrows(kotlinx.serialization.SerializationException::class.java) {
            org.junit.Assert.fail("Принят неполный каталог: ${json.decodeFromString<GroupsDto>(partial)}")
        }
        org.junit.Assert.assertThrows(kotlinx.serialization.SerializationException::class.java) {
            org.junit.Assert.fail("Принят неполный каталог: ${json.decodeFromString<TeachersDto>(partial)}")
        }
        assertEquals(emptyList<GroupDto>(), json.decodeFromString<GroupsDto>("""{"gen":"G","groups":[]}""").groups)
    }

    @Test
    fun rejectsContinuationFromAnotherDateOrGroup() {
        val revision = "a".repeat(24)
        val from = LocalDate.parse("2027-01-12")
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        for (scenario in listOf("date", "group")) {
            server.createContext("/v2/home/$scenario") { exchange ->
                val second = "rev=" in exchange.requestURI.rawQuery
                val id = if (second && scenario == "group") "different" else scenario
                val nextDate = if (scenario == "date") from else from.plusDays(1)
                val next = if (second) "" else ""","next":{"from":"$nextDate","days":1,"rev":"$revision"}"""
                val data = """{"rev":"$revision","meta":{"gen":"G"},"schedule":{"g":"$id","gn":"Группа","days":[]}$next}""".toByteArray()
                exchange.sendResponseHeaders(200, data.size.toLong())
                exchange.responseBody.use { it.write(data) }
            }
        }
        server.start()
        try {
            val api = ScheduleApi(temporary.root, baseUrl = "http://127.0.0.1:${server.address.port}")
            assertNull(api.home("date", false, from, 2))
            assertNull(api.home("group", false, from, 2))
        } finally {
            server.stop(0)
        }
    }

    @Test
    fun readsGzipAndJoinsPagesOfTheSameRevision() {
        val revision = "a".repeat(24)
        val requests = LinkedBlockingQueue<Pair<String, String?>>()
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/v2/home/group") { exchange ->
            val query = exchange.requestURI.rawQuery
            requests.add(query to exchange.requestHeaders.getFirst("Accept-Encoding"))
            val second = "rev=" in query
            val date = if (second) "2027-01-13" else "2027-01-12"
            val next = if (second) "" else ""","next":{"from":"2027-01-13","days":1,"rev":"$revision"}"""
            val body = """
                {"v":2,"meta":{"gen":"G","refresh":"ok"},"notice":{"text":"Вход со двора","until":"2027-01-12T10:00:00Z"},
                 "rev":"$revision","schedule":{"g":"group","gn":"Группа","days":[{"d":"$date","l":[]}]}$next}
            """.trimIndent()
            val wire = ByteArrayOutputStream()
            GZIPOutputStream(wire).use { it.write(body.toByteArray()) }
            exchange.responseHeaders.set("Content-Encoding", "gzip")
            exchange.sendResponseHeaders(200, wire.size().toLong())
            exchange.responseBody.use { wire.writeTo(it) }
        }
        server.start()
        try {
            val api = ScheduleApi(temporary.root, baseUrl = "http://127.0.0.1:${server.address.port}")
            val home = requireNotNull(api.home("group", false, LocalDate.parse("2027-01-12"), 2))
            assertEquals("G", home.schedule.generatedAt)
            assertEquals(listOf("2027-01-12", "2027-01-13"), home.schedule.days.map { it.date })
            assertEquals("Вход со двора", home.meta.notice?.text)
            assertEquals("kind=group&from=2027-01-12&days=2" to "gzip", requests.remove())
            assertEquals("kind=group&from=2027-01-13&days=1&rev=$revision" to "gzip", requests.remove())
            assertNull(api.home("old-backend", false, LocalDate.parse("2027-01-12"), 2))
        } finally {
            server.stop(0)
        }
    }
}
