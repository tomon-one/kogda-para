package ru.whensclass.data

import com.sun.net.httpserver.HttpServer
import java.io.File
import java.net.InetSocketAddress
import java.nio.file.Files
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import okhttp3.HttpUrl.Companion.toHttpUrl
import ru.whensclass.BuildConfig
import ru.whensclass.data.AppUpdate.Check
import org.junit.Assert.assertThrows
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/**
 * Загрузка обновления: что видит человек, когда не вышло, и чего телефон не
 * делает по одному слову сервера.
 */
class AppUpdateTest {

    private lateinit var server: HttpServer
    private lateinit var dir: File
    private lateinit var api: ScheduleApi
    private val base get() = "http://127.0.0.1:${server.address.port}"

    @Before
    fun start() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/busy") { exchange ->
            exchange.sendResponseHeaders(429, -1)
            exchange.close()
        }
        server.createContext("/endless") { exchange ->
            // Тело без длины и без конца: только предел остановит загрузку.
            exchange.sendResponseHeaders(200, 0)
            val chunk = ByteArray(64 * 1024)
            try {
                exchange.responseBody.use { out -> repeat(10_000) { out.write(chunk) } }
            } catch (_: java.io.IOException) {
                // Клиент разрывает соединение при достижении лимита.
            } finally {
                exchange.close()
            }
        }
        server.createContext("/repos/tomon-one/kogda-para/releases") { exchange ->
            val body = """[
              {"tag_name":"pr-Зерно.0.1.3","draft":true,
               "assets":[{"name":"kogda-para-4.apk","size":3,"browser_download_url":"https://github.com/x/4"}]},
              {"tag_name":"pr-Зерно.0.1.2","draft":false,
               "assets":[{"name":"kogda-para-3.apk","size":2500000,
                          "browser_download_url":"https://github.com/tomon-one/kogda-para/releases/download/t/kogda-para-3.apk"}]},
              {"tag_name":"pr-Зерно.0.1.1","assets":[{"name":"kogda-para-2.apk","size":1,"browser_download_url":"u"}]}
            ]""".toByteArray()
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        server.createContext("/apk") { exchange ->
            val body = ByteArray(1000)
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        server.start()
        dir = Files.createTempDirectory("whensclass-update").toFile()
        api = ScheduleApi(dir, base, githubApi = base)
    }

    @After
    fun stop() {
        server.stop(0)
        dir.deleteRecursively()
    }

    @Test
    fun `429 на загрузке — «сервер занят», а не сырой текст`() {
        val error = runCatching { api.downloadTo("$base/busy", File(dir, "a.part"), 1000) }.exceptionOrNull()
        assertTrue("ждали HttpFailure, пришло $error", error is HttpFailure)
        assertEquals("сервер занят, попробуйте через минуту", updateFailure(error!!))
    }

    @Test
    fun `бесконечный поток останавливается на объявленном размере`() {
        val target = File(dir, "b.part")
        try {
            api.downloadTo("$base/endless", target, 100_000)
            fail("поток без конца скачался целиком")
        } catch (error: TooLarge) {
            assertEquals("файл больше объявленного — загрузка остановлена", updateFailure(error))
        }
        assertTrue("записано ${target.length()}", target.length() <= 100_000)
    }

    @Test
    fun `файл в пределах скачивается`() {
        assertEquals(1000L, api.downloadTo("$base/apk", File(dir, "c.part"), 1000))
    }

    @Test
    fun apiAndDownloadOriginsAreSeparate() {
        val origin = "https://api.kogda-para-nsk.ru"
        val site = "https://kogda-para-nsk.ru"
        assertEquals(origin, BuildConfig.API_ORIGIN)
        if (!BuildConfig.DEBUG) assertEquals(origin, BuildConfig.BASE_URL)
        val production = ScheduleApi(dir, baseUrl = origin)
        for (apk in listOf("kogda-para-17.apk", "kogda-para-tested-1705.apk")) {
            assertTrue(production.isOurs("$site/download/$apk"))
            assertFalse(production.isOurs("$origin/download/$apk"))
            assertFalse(production.isOurs("$site:444/download/$apk"))
        }
        assertTrue(AttestationSession.accepts("$origin/v2/home/demo".toHttpUrl()))
        for (url in listOf("$site/v2/meta", "$origin:444/v2/meta", "$origin/v1/meta",
            "$origin/v2/attestation/challenge", "$origin.example/v2/meta", "http://api.kogda-para-nsk.ru/v2/meta")) {
            assertFalse(url, AttestationSession.accepts(url.toHttpUrl()))
        }
    }

    @Test
    fun allApiRequestsStayOnV2() {
        val paths = java.util.concurrent.LinkedBlockingQueue<String>()
        server.createContext("/") { exchange ->
            paths.add(exchange.requestURI.path)
            exchange.sendResponseHeaders(404, -1)
            exchange.close()
        }
        val day = java.time.LocalDate.parse("2027-01-11")
        val tested = ScheduleApi(dir, base, channel = "tested")
        val requests = listOf<() -> Any?>(
            api::meta, api::release, tested::release, api::groups, api::teachers,
            api::retakes, api::exams, { api.rooms(null) }, { api.dayImage("a", day.toString()) },
            { api.schedule("a") }, { api.teacher("b") }, { api.home("a", false, day, 7) },
            { api.home("b", true, day, 7) },
        )
        for (call in requests) try { assertNull(call()) } catch (failure: HttpFailure) { assertEquals(404, failure.code) }
        assertEquals(listOf("meta", "app", "app", "groups", "teachers", "retakes", "exams", "rooms",
            "day-image/a/$day.png", "schedule/a", "teacher/b", "home/a", "home/b").map { "/v2/$it" }, paths.toList())
    }

    @Test
    fun `качаем только со своего сервера`() {
        assertTrue(api.isOurs("$base/download/kogda-para-2.apk"))
        assertFalse(api.isOurs("https://evil.example/download/kogda-para-2.apk"))
        assertFalse(api.isOurs("http://127.0.0.1:1/download/kogda-para-2.apk"))
        assertFalse(api.isOurs("не адрес"))
        assertTrue(api.isOurs("https://github.com/tomon-one/kogda-para/releases/download/t/kogda-para-2.apk"))
        assertFalse(api.isOurs("https://github.com/someone/else/releases/download/t/kogda-para-2.apk"))
        assertFalse(api.isOurs("http://github.com/tomon-one/kogda-para/releases/download/t/kogda-para-2.apk"))
        // Только файл сборки: не любой путь на своём сервере и в выпусках.
        assertFalse(api.isOurs("$base/v2/schedule/kogda-para-2.apk"))
        assertFalse(api.isOurs("$base/download/other.apk"))
        assertTrue(api.isOurs("$base/download/kogda-para-tested-501.apk"))
        assertFalse(api.isOurs("$base/download/kogda-para-tested.apk"))
        assertFalse(api.isOurs("https://github.com/tomon-one/kogda-para/releases/download/t/x/kogda-para-2.apk"))
    }

    @Test
    fun `сборки прежнего счёта не ставятся, даже подписанные тем же ключом`() {
        for (old in listOf("0.2", "0.26", "b-Тень.0.3.1", "b-Сон.0.9.12", "pr-Зерно.0.10.0", "pr-Зерно.0.10.3", "pr-Зерно.0.10.0-t1", null)) {
            assertTrue(old.toString(), olderNumbering(old))
        }
        for (new in listOf("pr-Зерно.0.1.0", "pr-Росток.0.2.3", "pr-Плод.0.9.12", "r-Алтай.1.0.0", "r-Байкал.1.1.0", "pr-Зерно.0.1.4-t2")) {
            assertFalse(new, olderNumbering(new))
        }
    }

    @Test
    fun `tested-сборка не ищет обновлений на GitHub`() {
        // Там только основные сборки — для tested это другое приложение.
        assertNull(ScheduleApi(dir, base, githubApi = base, channel = "tested").githubRelease())
    }

    @Test
    fun `при сбое основного адреса читается расписание с резервного`() {
        server.createContext("/v2/schedule/demo") { exchange ->
            exchange.sendResponseHeaders(503, -1)
            exchange.close()
        }
        server.createContext("/reserve/v2/schedule/demo") { exchange ->
            val body = """{"g":"demo","gn":"Демо","gen":"2026-11-28T00:00:00Z"}""".toByteArray()
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        val backedUp = ScheduleApi(dir, base, fallbackBaseUrl = "$base/reserve")
        assertEquals("Демо", backedUp.schedule("demo").groupName)

        val wrong = server.createContext("/wrong/v2/schedule/demo") { exchange ->
            val body = "<html>Страница</html>".toByteArray()
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        try {
            val unavailable = ScheduleApi(dir.resolve("wrong"), base, fallbackBaseUrl = "$base/wrong")
            assertEquals(503, assertThrows(HttpFailure::class.java) { unavailable.schedule("demo") }.code)
        } finally {
            server.removeContext(wrong)
        }
    }

    @Test
    fun `экран и фон делят одну проверку и оба получают найденную сборку`() = runBlocking {
        val cache = AppUpdate.CheckCache()
        val available = Check.Available(ReleaseDto(42, "test", ""))
        var calls = 0
        val answers = listOf(false, true).map { background ->
            async {
                cache.get(background = background) {
                    calls++
                    yield()
                    available
                }
            }
        }
        for (answer in answers) assertEquals(available, answer.await())
        assertEquals(1, calls)
    }

    @Test
    fun `фон берёт успешный ответ на пять минут а ручная проверка идёт сразу`() = runBlocking {
        var now = 0L
        val cache = AppUpdate.CheckCache { now }
        cache.get { Check.UpToDate }
        now = 299_999L
        assertEquals(Check.UpToDate, cache.get(background = true) { error("Рано") })
        now++
        assertEquals(Check.Failed, cache.get(background = true) { Check.Failed })
        assertEquals(Check.Failed, cache.get { error("Экран помнит ошибку") })
        assertEquals(Check.UpToDate, cache.get(background = true) { Check.UpToDate })
        assertEquals(Check.Failed, cache.get(force = true) { Check.Failed })
        now += 600_000L
        assertEquals(Check.UpToDate, cache.get { Check.UpToDate })
        now += 1_799_999L
        assertEquals(Check.UpToDate, cache.get { error("Рано") })
        now++
        assertEquals(Check.Failed, cache.get { Check.Failed })
        now--
        assertEquals(Check.UpToDate, cache.get { Check.UpToDate })
    }

    @Test
    fun `резерв не подменяет ответ о пропавшей группе и канал обновления`() {
        val attempts = java.util.concurrent.atomic.AtomicInteger()
        server.createContext("/reserve/") { exchange ->
            attempts.incrementAndGet()
            exchange.sendResponseHeaders(500, -1)
            exchange.close()
        }
        server.createContext("/v2/app") { exchange ->
            exchange.sendResponseHeaders(503, -1)
            exchange.close()
        }
        val backedUp = ScheduleApi(dir, base, fallbackBaseUrl = "$base/reserve")
        assertEquals(404, assertThrows(HttpFailure::class.java) { backedUp.schedule("missing") }.code)
        assertEquals(503, assertThrows(HttpFailure::class.java) { backedUp.release() }.code)
        assertEquals(0, attempts.get())
    }

    @Test
    fun `сервер молчит — сборка берётся из выпусков GitHub, черновики не в счёт`() {
        val release = api.githubRelease()!!
        assertEquals(3, release.versionCode)
        assertEquals("pr-Зерно.0.1.2", release.versionName)
        assertEquals(2_500_000L, release.size)
        assertTrue(api.isOurs(release.url))
    }

    @Test
    fun `выпуск без файла сборки не в счёт`() {
        val noApk = GithubRelease("pr-Зерно.0.1.5", assets = listOf(GithubAsset("notes.txt", 10, "u")))
        val apk = GithubRelease("pr-Зерно.0.1.4", assets = listOf(GithubAsset("kogda-para-4.apk", 10, "u")))
        assertEquals(4, newestOnGithub(listOf(noApk, apk))?.versionCode)
        assertEquals(null, newestOnGithub(listOf(noApk)))
    }

    @Test
    fun `причины отказа — словами человека`() {
        assertEquals(
            "на телефоне не хватает места",
            updateFailure(java.io.IOException("write failed: ENOSPC (No space left on device)")),
        )
        assertEquals("сервер не ответил вовремя", updateFailure(java.io.InterruptedIOException("timeout")))
        assertEquals("сервер не ответил вовремя", updateFailure(java.net.SocketTimeoutException()))
        assertEquals("нет связи с сервером", updateFailure(java.net.UnknownHostException("x")))
        assertTrue(
            updateFailure(
                javax.net.ssl.SSLHandshakeException("Trust anchor for certification path not found."),
            ).startsWith("эта сеть не пускает к серверу"),
        )
        assertEquals("связь оборвалась, попробуйте ещё раз", updateFailure(java.io.IOException("unexpected end of stream")))
        assertEquals("сервер ответил 404", updateFailure(HttpFailure(404, "загрузку")))
    }

    @Test
    fun `объявленный номер с потолка не глушит настоящие сборки`() {
        // Один ответ с 2147483647 не должен навсегда выключать объявления.
        assertTrue(shouldAnnounce(release = 82, installed = 81, announced = Int.MAX_VALUE))
        assertFalse(shouldAnnounce(release = 82, installed = 81, announced = 82))
        assertFalse(shouldAnnounce(release = 81, installed = 81, announced = 0))
        // GitHub отстаёт: объявлена 10, фон дошёл только до GitHub с 9 — не объявлять 9.
        assertFalse(shouldAnnounce(release = 9, installed = 8, announced = 10))
    }

    @Test
    fun `подпись с ротацией ключа принимается, чужая — нет`() {
        // Установлена сборка со старым ключом; новая подписана новым с
        // историей [старый, новый] — Android её поставит, и приложение тоже.
        assertTrue(signedAlike(installedCurrent = setOf("старый"), archiveAll = setOf("старый", "новый")))
        assertTrue(signedAlike(setOf("старый"), setOf("старый")))
        assertFalse(signedAlike(setOf("старый"), setOf("чужой")))
        assertFalse(signedAlike(emptySet(), setOf("старый")))
    }
}
