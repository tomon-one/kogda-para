package ru.whensclass.data

import android.content.pm.PackageInstaller
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Правила обновления без Android: какая сборка новее, объявлять ли её, тексты отказов.
// Их проверяет AppUpdateTest.

/** Метаданные APK для прямой установки. */
@Serializable
data class ReleaseDto(
    @SerialName("versionCode") val versionCode: Int,
    @SerialName("versionName") val versionName: String,
    @SerialName("url") val url: String,
    @SerialName("size") val size: Long = 0,
    @SerialName("notes") val notes: String = "",
)

/** Выпуск на GitHub — запасной источник, когда сервер приложения не отвечает. */
@Serializable
internal data class GithubRelease(
    @SerialName("tag_name") val tag: String,
    @SerialName("draft") val draft: Boolean = false,
    @SerialName("assets") val assets: List<GithubAsset> = emptyList(),
)

@Serializable
internal data class GithubAsset(
    @SerialName("name") val name: String,
    @SerialName("size") val size: Long = 0,
    @SerialName("browser_download_url") val url: String,
)

private val APK_NAME = Regex("""kogda-para-(\d+)\.apk""")

/** Из выпусков GitHub с APK выбираем наибольший номер сборки по имени файла (`kogda-para-2.apk`). Версию берём из тега. */
internal fun newestOnGithub(releases: List<GithubRelease>): ReleaseDto? = releases
    .filterNot { it.draft }
    .mapNotNull { release ->
        release.assets.firstNotNullOfOrNull { asset ->
            APK_NAME.matchEntire(asset.name)?.groupValues?.get(1)?.toIntOrNull()?.let { code ->
                ReleaseDto(versionCode = code, versionName = release.tag, url = asset.url, size = asset.size)
            }
        }
    }
    .maxByOrNull { it.versionCode }

// «-t2» — tested-сборка (build.gradle.kts): счёт тот же, прежним он не считается.
private val VERSION_NAME = Regex("""(b|pr|r)-\p{L}+\.(\d+)\.(\d+)\.(\d+)(?:-t\d+)?""")

/**
 * Старые APK подписаны тем же ключом и могут иметь больший номер сборки из-за смены нумерации.
 * Различаем их по имени версии в подписанном файле, чтобы не заблокировать последующие обновления.
 */
internal fun olderNumbering(versionName: String?): Boolean {
    val match = VERSION_NAME.matchEntire(versionName ?: return true) ?: return true
    val (prefix, major, minor) = match.destructured
    return major.toInt() == 0 && (prefix == "b" || minor.toInt() >= 10)
}

/**
 * О каждой новой сборке сообщаем один раз. Ограничиваем влияние ошибочно завышенного номера
 * с сервера, чтобы не пропустить все последующие выпуски.
 */
internal fun shouldAnnounce(release: Int, installed: Int, announced: Int): Boolean =
    release > installed && release != announced &&
        // Если GitHub отстаёт от сервера, повторное уведомление о более старой сборке не нужно.
        announced !in (release + 1)..(installed + PLAUSIBLE_JUMP)

/** На сколько сборок вперёд номер с сервера ещё правдоподобен. */
private const val PLAUSIBLE_JUMP = 100

/** При ротации ключа действующий сертификат приложения должен встречаться в истории подписи APK. */
internal fun signedAlike(installedCurrent: Set<String>, archiveAll: Set<String>): Boolean =
    installedCurrent.isNotEmpty() && archiveAll.containsAll(installedCurrent)

/** Пользовательские сообщения об ошибках загрузки вместо технического текста исключений. */
internal fun updateFailure(error: Throwable): String {
    val chain = generateSequence(error) { it.cause }.take(8).toList()
    return when {
        // Лимит загрузок nginx для одного IP могут исчерпать несколько пользователей общей сети.
        error is HttpFailure && (error.code == 429 || error.code == 503) ->
            "сервер занят, попробуйте через минуту"
        error is HttpFailure -> "сервер ответил ${error.code}"
        error is TooLarge -> "файл больше объявленного — загрузка остановлена"
        chain.any { it.message.orEmpty().let { m -> "ENOSPC" in m || "No space left" in m } } ->
            "на телефоне не хватает места"
        error is java.net.UnknownHostException -> "нет связи с сервером"
        // При превышении общего таймаута OkHttp выбрасывает InterruptedIOException("timeout").
        error is java.io.InterruptedIOException -> "сервер не ответил вовремя"
        chain.any { it is javax.net.ssl.SSLException || it is java.security.cert.CertificateException } ->
            // В сообщении объясняем последствия ошибки сертификата.
            "эта сеть не пускает к серверу — возможно, Wi-Fi ждёт входа на своей странице. " +
                "Попробуйте через мобильную сеть"
        error is java.io.IOException -> "связь оборвалась, попробуйте ещё раз"
        // Показывается как «Не удалось: …» — не «не удалось скачать» второй раз.
        else -> "причина неизвестна"
    }
}

/** Сообщения для кодов ошибок установщика Android ([PackageInstaller.STATUS_FAILURE] и других). */
internal fun installFailure(status: Int): String = when (status) {
    PackageInstaller.STATUS_FAILURE_ABORTED -> "установку отменили"
    PackageInstaller.STATUS_FAILURE_BLOCKED -> "телефон не дал поставить — проверьте защиту от неизвестных приложений"
    PackageInstaller.STATUS_FAILURE_CONFLICT -> "файл не встаёт поверх установленного: другая подпись или сборка старее"
    PackageInstaller.STATUS_FAILURE_INCOMPATIBLE -> "сборка не подходит этому телефону"
    PackageInstaller.STATUS_FAILURE_INVALID -> "файл повреждён — попробуйте ещё раз"
    PackageInstaller.STATUS_FAILURE_STORAGE -> "на телефоне не хватает места"
    else -> "установщик Android отказал"
}
