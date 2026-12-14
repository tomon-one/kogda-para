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

/**
 * Сервер ответил кодом, а не расписанием. Отдельный класс: 404 на группу — «группы в таблице больше
 * нет», а не отвалившаяся сеть.
 */
class HttpFailure(val code: Int, path: String) : IOException("сервер ответил $code на $path")

/**
 * Номер сборки в основном счёте: у tested — номер основной, к которой она идёт (versionCode × 100 +
 * попытка, build.gradle.kts).
 */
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

/**
 * Обращения к серверу. Условные запросы делает кэш OkHttp сам (ETag, If-None-Match, 304), поэтому
 * неизменное расписание почти ничего не стоит.
 */
class ScheduleApi(
    cacheDir: java.io.File,
    private val baseUrl: String = BuildConfig.BASE_URL,
    private val githubApi: String = GITHUB_API,
    /** «main» — основное приложение, «tested» — сборка для проверки нового (build.gradle.kts). */
    private val channel: String = BuildConfig.CHANNEL,
    private val fallbackBaseUrl: String? = FALLBACK_API.takeIf { baseUrl.trimEnd('/') == PRIMARY_API },
    context: android.content.Context? = null,
) {

    private val json = Json { ignoreUnknownKeys = true }

    private val attestation = context?.takeIf { !BuildConfig.DEBUG && baseUrl.trimEnd('/') == PRIMARY_API }
        ?.let { AttestationSession(it, PRIMARY_API) }

    private val client = OkHttpClient.Builder()
        .addNetworkInterceptor { chain ->
            val request = chain.request()
            val url = request.url
            val token = if (url.isHttps && url.host == "kogda-para-nsk.ru" && url.port == 443 &&
                (url.encodedPath.startsWith("/v1/") || url.encodedPath.startsWith("/v2/home/"))
            ) attestation?.token() else null
            chain.proceed(if (token == null) request else
                request.newBuilder().header(AttestationSession.HEADER, token).build())
        }
        .cache(Cache(cacheDir.resolve("http"), CACHE_BYTES))
        // Без явных сроков запрос в плохой сети висит минутами.
        .connectTimeout(java.time.Duration.ofSeconds(10))
        .readTimeout(java.time.Duration.ofSeconds(20))
        .callTimeout(java.time.Duration.ofSeconds(30))
        .build()

    fun meta(): MetaDto = get("/v1/meta")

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
            // Старая служба и запись, которую вторая версия не может отдать целиком.
            if (error.code in setOf(404, 409, 413, 503)) null else throw error
        } catch (_: SerializationException) {
            null
        }
    }

    fun release(): ReleaseDto =
        get(if (channel == MAIN) "/v1/app" else "/v1/app?channel=$channel", useFallback = false)

    /**
     * Самая новая сборка среди выпусков на GitHub; null — ни в одном нет файла. У tested выпусков
     * нет: на GitHub только основные, их файл — другое приложение.
     */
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

    fun groups(): GroupsDto = get("/v1/groups")

    // marks=1 — приложение знает пометку непрочитанного дня (docs/api.md).
    fun schedule(groupId: String, from: java.time.LocalDate? = null, days: Int = 7):
        ScheduleDto = get(
        "/v1/schedule/$groupId?days=$days&marks=1" + (from?.let { "&from=$it" } ?: ""),
    )

    fun teachers(): TeachersDto = get("/v1/teachers")

    fun exams(): ExamsDto = get("/v1/exams")

    fun retakes(): RetakesDto = get("/v1/retakes")

    /**
     * Картинка дня — PNG для отправки в чат (docs/api.md, «Картинка дня»).
     */
    fun dayImage(groupId: String, date: String): ByteArray {
        val path = "/v1/day-image/$groupId/$date.png"
        val request = Request.Builder().url(baseUrl.trimEnd('/') + path).build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw HttpFailure(response.code, path)
            return response.body.bytes()
        }
    }

    fun rooms(date: String?): RoomsDto =
        get("/v1/rooms" + (date?.let { "?date=$it" } ?: ""))

    fun teacher(teacherId: String, from: java.time.LocalDate? = null, days: Int = 7):
        ScheduleDto = get(
        "/v1/teacher/$teacherId?days=$days&marks=1" + (from?.let { "&from=$it" } ?: ""),
    )

    /**
     * Скачивает файл обновления в [target] и возвращает число записанных байт. Сами, а не системным
     * загрузчиком: тот пишет в общую внешнюю память (на Android 8–10 туда может залезть любое
     * приложение), не умеет сказать «файл не дошёл целиком» и сообщает серверу модель телефона.
     * Больше [limit] байт не пишем: бесконечный поток тянул бы трафик и забивал память.
     */
    fun downloadTo(url: String, target: java.io.File, limit: Long): Long {
        val request = Request.Builder().url(url).build()
        // Свой клиент без кэша и с долгими сроками: сборка на слабой связи идёт дольше, чем позволено обычному запросу.
        val downloader = client.newBuilder()
            .cache(null)
            .callTimeout(java.time.Duration.ofMinutes(10))
            .readTimeout(java.time.Duration.ofMinutes(2))
            .build()
        downloader.newCall(request).execute().use { response ->
            // HttpFailure, а не голый IOException: по коду 429 [updateFailure] скажет «сервер занят».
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
     * Свой ли адрес: тот же протокол, хост и порт, что у сервера расписания, или выпуски этого
     * репозитория на GitHub. Файл обновления качаем только оттуда, не с любого хоста из ответа
     * /v1/app.
     */
    fun isOurs(url: String): Boolean {
        val target = url.toHttpUrlOrNull() ?: return false
        val base = baseUrl.toHttpUrlOrNull()
        // Только файл сборки, а не любой путь: иначе захваченная служба отдала бы APK по адресу
        // вроде /v1/что-угодно, а /download/ раздаёт nginx из каталога root.
        if (base != null && target.scheme == base.scheme && target.host == base.host && target.port == base.port) {
            return OUR_APK.matches(target.encodedPath)
        }
        return target.scheme == "https" && target.host == "github.com" && target.port == 443 &&
            GITHUB_APK.matches(target.encodedPath)
    }

    private inline fun <reified T> get(path: String, useFallback: Boolean = true): T {
        if (useFallback) attestation?.renewWhenNeeded(client)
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
        // Номер сборки — чтобы сервер мог сказать «обновите», когда эта перестанет его понимать
        // (docs/api.md, README «Что уходит на сервер»).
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
        const val PRIMARY_API = "https://kogda-para-nsk.ru"
        const val FALLBACK_API = "https://tomoncloud.ru"
        const val GITHUB_API = "https://api.github.com"
        const val REPO = "tomon-one/kogda-para"
        const val MAIN = "main"
        // tested — файлы tested-сборок; чужой пакет всё равно отсечёт genuine().
        val OUR_APK = Regex("""/download/kogda-para-(tested-)?\d+\.apk""")
        val GITHUB_APK = Regex("""/$REPO/releases/download/[^/]+/kogda-para-\d+\.apk""")
    }
}
