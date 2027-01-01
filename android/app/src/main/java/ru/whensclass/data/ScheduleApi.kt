package ru.whensclass.data

import java.io.IOException
import kotlinx.serialization.SerializationException
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.Cache
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import ru.whensclass.BuildConfig

/** Отдельная ошибка HTTP позволяет отличить отсутствие группы (404) от сбоя сети. */
class HttpFailure(val code: Int, path: String) : IOException("сервер ответил $code на $path")

/** Сервер сверяет совместимость по номеру основной сборки. У tested отбрасываем номер попытки (build.gradle.kts). */
internal fun appBuild(versionCode: Int, channel: String): Int =
    if (channel == "main") versionCode else versionCode / 100

/** Файл обновления оказался больше объявленного — загрузка остановлена. */
class TooLarge(limit: Long) : IOException("файл больше объявленных $limit байт")

internal data class HomeAnswer(val meta: MetaDto, val schedule: ScheduleDto)

@Serializable
private data class HomeContinuation(val from: String, val days: Int, val rev: String)

@Serializable
private data class HomePage(
    val meta: MetaDto,
    val schedule: JsonObject,
    val rev: String,
    val notice: NoticeDto? = null,
    val next: HomeContinuation? = null,
)

/** OkHttp сам проверяет ETag. Если расписание не менялось, сервер отвечает 304 без тела. */
class ScheduleApi(
    cacheDir: java.io.File,
    private val baseUrl: String = BuildConfig.BASE_URL,
    private val githubApi: String = GITHUB_API,
    /** «main» — основное приложение, «tested» — сборка для проверки нового (build.gradle.kts). */
    private val channel: String = BuildConfig.CHANNEL,
    private val fallbackBaseUrl: String? = null,
    context: android.content.Context? = null,
) {

    private val json = Json { ignoreUnknownKeys = true }

    private val attestation = lazy {
        context?.takeIf { !BuildConfig.DEBUG && baseUrl.trimEnd('/') == BuildConfig.API_ORIGIN }
            ?.let { AttestationSession(it) }
    }

    private val client by lazy {
        OkHttpClient.Builder()
            .followRedirects(false)
            .addNetworkInterceptor { chain ->
                val request = chain.request()
                val signed = if (request.method == "GET" && AttestationSession.accepts(request.url))
                    attestation.value?.signed(request) else null
                chain.proceed(signed ?: request)
            }
            .cache(Cache(cacheDir.resolve("http"), CACHE_BYTES))
            // Без явных сроков запрос в плохой сети висит минутами.
            .connectTimeout(java.time.Duration.ofSeconds(10))
            .readTimeout(java.time.Duration.ofSeconds(20))
            .callTimeout(java.time.Duration.ofSeconds(30))
            .build()
    }

    internal fun retryAttestationIfDue() {
        if (attestation.isInitialized()) attestation.value?.renewWhenNeeded(client, retryOnly = true)
    }

    fun meta(): MetaDto = get("/v2/meta")

    internal fun home(id: String, teacher: Boolean, from: java.time.LocalDate, days: Int): HomeAnswer? {
        val kind = if (teacher) "teacher" else "group"
        val path = "/v2/home/$id?kind=$kind"
        fun HomePage.decoded(): ScheduleDto = json.decodeFromJsonElement(
            ScheduleDto.serializer(), JsonObject(schedule + ("gen" to JsonPrimitive(meta.generatedAt))),
        )
        return try {
            val first = get<HomePage>("$path&from=$from&days=$days")
            var combined = first.decoded()
            var next = first.next
            var remaining = days
            while (next != null) {
                if (next.days !in 1 until remaining || next.rev != first.rev ||
                    !next.rev.matches(Regex("[a-f0-9]{24}")) ||
                    next.from != from.plusDays((days - next.days).toLong()).toString()
                ) return null
                val page = get<HomePage>("$path&from=${next.from}&days=${next.days}&rev=${next.rev}")
                if (page.rev != first.rev) return null
                val extra = page.decoded()
                if (extra.groupId != combined.groupId || extra.kind != combined.kind) return null
                val tail = if (combined.sourceUrl == extra.sourceUrl) extra.days
                    else extra.days.map { it.copy(row = null) }
                combined = combined.copy(days = combined.days + tail)
                remaining = next.days
                next = page.next
            }
            HomeAnswer(first.meta.copy(notice = first.notice), combined)
        } catch (error: HttpFailure) {
            // Переходим к раздельным запросам, если сервер не поддерживает /v2/home или не может вернуть весь снимок.
            if (error.code in setOf(404, 409, 413, 503)) null else throw error
        } catch (_: SerializationException) {
            null
        }
    }

    fun release(): ReleaseDto =
        get(if (channel == MAIN) "/v2/app" else "/v2/app?channel=$channel", useFallback = false)

    /** На GitHub ищем только основные сборки. У tested другое имя пакета. */
    fun githubRelease(): ReleaseDto? {
        if (channel != MAIN) return null
        val request = Request.Builder()
            .url(githubApi.trimEnd('/') + "/repos/$REPO/releases?per_page=10")
            .header("Accept", "application/vnd.github+json")
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw HttpFailure(response.code, "выпуски GitHub")
            return newestOnGithub(json.decodeFromString<List<GithubRelease>>(response.body.string()))
        }
    }

    fun groups(): GroupsDto = get("/v2/groups")

    // marks=1 — приложение знает пометку непрочитанного дня (docs/api.md).
    fun schedule(groupId: String, from: java.time.LocalDate? = null, days: Int = 7):
        ScheduleDto = get(
        "/v2/schedule/$groupId?days=$days&marks=1" + (from?.let { "&from=$it" } ?: ""),
    )

    fun teachers(): TeachersDto = get("/v2/teachers")

    fun exams(): ExamsDto = get("/v2/exams")

    fun retakes(): RetakesDto = get("/v2/retakes")

    /**
     * Картинка дня — PNG для отправки в чат (docs/api.md, «Картинка дня»).
     */
    fun dayImage(groupId: String, date: String): ByteArray {
        val path = "/v2/day-image/$groupId/$date.png"
        val request = Request.Builder().url(baseUrl.trimEnd('/') + path).build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw HttpFailure(response.code, path)
            return response.body.bytes()
        }
    }

    fun rooms(date: String?): RoomsDto =
        get("/v2/rooms" + (date?.let { "?date=$it" } ?: ""))

    fun teacher(teacherId: String, from: java.time.LocalDate? = null, days: Int = 7):
        ScheduleDto = get(
        "/v2/teacher/$teacherId?days=$days&marks=1" + (from?.let { "&from=$it" } ?: ""),
    )

    /**
     * APK загружается во внутреннюю память. Метод возвращает число записанных байт для проверки полноты.
     * Лимит [limit] защищает от переполнения хранилища при ошибке сервера.
     */
    fun downloadTo(url: String, target: java.io.File, limit: Long): Long {
        val request = Request.Builder().url(url).build()
        // Для APK отключаем кэш и увеличиваем таймауты на случай медленного соединения.
        val downloader = client.newBuilder()
            .cache(null)
            .followRedirects(true)
            .followSslRedirects(false)
            .callTimeout(java.time.Duration.ofMinutes(10))
            .readTimeout(java.time.Duration.ofMinutes(2))
            .build()
        downloader.newCall(request).execute().use { response ->
            // Сохраняем код HTTP, чтобы [updateFailure] распознал перегрузку сервера (429).
            if (!response.isSuccessful) throw HttpFailure(response.code, "загрузку")
            val body = response.body
            if (body.contentLength() > limit) throw TooLarge(limit)
            target.outputStream().use { out ->
                val input = body.byteStream()
                val buffer = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    total += read
                    if (total > limit) throw TooLarge(limit)
                    out.write(buffer, 0, read)
                }
            }
        }
        return target.length()
    }

    /**
     * API возвращает ссылку на файл основного сайта или выпуска проекта на GitHub.
     */
    fun isOurs(url: String): Boolean {
        val target = url.toHttpUrlOrNull() ?: return false
        val base = (if (baseUrl.trimEnd('/') == BuildConfig.API_ORIGIN) DOWNLOAD_SITE else baseUrl).toHttpUrlOrNull()
        // Разрешаем только прямые ссылки на APK. Путь /download/ обслуживает nginx отдельно от API.
        if (base != null && target.scheme == base.scheme && target.host == base.host && target.port == base.port) {
            return OUR_APK.matches(target.encodedPath)
        }
        return target.scheme == "https" && target.host == "github.com" && target.port == 443 &&
            GITHUB_APK.matches(target.encodedPath)
    }

    private inline fun <reified T> get(path: String, useFallback: Boolean = true): T {
        if (useFallback) attestation.value?.renewWhenNeeded(client)
        val failure = try {
            return json.decodeFromString<T>(fetch(baseUrl, path))
        } catch (error: IOException) {
            // 404 и 426 — ответы самого расписания; лимит 429 тоже не обходим.
            if (error is HttpFailure && error.code != 408 && error.code !in 500..599) throw error
            error
        } catch (error: SerializationException) {
            error
        }
        val reserve = fallbackBaseUrl?.takeIf { useFallback } ?: throw failure
        return try {
            json.decodeFromString<T>(fetch(reserve, path))
        } catch (_: IOException) {
            throw failure
        } catch (_: SerializationException) {
            throw failure
        }
    }

    private fun fetch(url: String, path: String): String {
        // По номеру сборки сервер определяет, требуется ли обновление клиента (docs/api.md).
        val request = Request.Builder().url(url.trimEnd('/') + path)
            .header("X-App-Build", appBuild(BuildConfig.VERSION_CODE, channel).toString())
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw HttpFailure(response.code, path)
            }
            return response.body.string()
        }
    }

    private companion object {
        const val CACHE_BYTES = 2L * 1024 * 1024
        const val DOWNLOAD_SITE = "https://kogda-para-nsk.ru"
        const val GITHUB_API = "https://api.github.com"
        const val REPO = "tomon-one/kogda-para"
        const val MAIN = "main"
        // Подходят имена файлов обоих каналов. Принадлежность APK нужному пакету проверяет genuine().
        val OUR_APK = Regex("""/download/kogda-para-(tested-)?\d+\.apk""")
        val GITHUB_APK = Regex("""/$REPO/releases/download/[^/]+/kogda-para-\d+\.apk""")
    }
}
