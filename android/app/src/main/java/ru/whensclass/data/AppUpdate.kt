package ru.whensclass.data

import ru.whensclass.bestEffort
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.FileProvider
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import ru.whensclass.AppContainer
import ru.whensclass.BuildConfig
import ru.whensclass.notify.Notifications

/**
 * Пользователь подтверждает установку в системном окне (USER_ACTION_REQUIRED).
 * Сессия установщика Android возвращает результат для показа в настройках.
 */
class AppUpdate(private val context: Context, private val api: ScheduleApi) {

    // Параллельные загрузки могут повредить один и тот же файл.
    private val downloading = Mutex()

    private companion object {
        /** Папка APK во внутренней памяти приложения. */
        const val DIR = "updates"
        const val APK = "application/vnd.android.package-archive"
        /** Лимит защищает от ошибочного размера APK в ответе сервера. */
        const val MAX_SIZE = 16L * 1024 * 1024
        /** Срок действия успешной проверки на экране ([checkForScreen]). */
        const val CHECK_EVERY_MILLIS = 30L * 60 * 1000
        /** Пауза перед повторной проверкой на экране после ошибки. */
        const val FAILED_EVERY_MILLIS = 10L * 60 * 1000
        const val BACKGROUND_EVERY_MILLIS = 5L * 60 * 1000
        /** Минимальный интервал фоновых запросов к GitHub ([announceIfNew]). */
        const val GITHUB_EVERY_MILLIS = 6L * 60 * 60 * 1000
    }

    /** При сбое проверки нельзя утверждать, что установлена последняя версия. */
    sealed interface Check {
        data class Available(val release: ReleaseDto) : Check
        data object UpToDate : Check
        data object Failed : Check
    }

    // При возврате в приложение экран и фоновое обновление могут стартовать вместе.
    internal class CheckCache(private val now: () -> Long = System::currentTimeMillis) {
        private val mutex = Mutex()
        private var last: Pair<Long, Check>? = null

        suspend fun get(force: Boolean = false, background: Boolean = false, load: suspend () -> Check): Check =
            mutex.withLock {
                val cached = last
                if (!force && cached != null) {
                    val fresh = when {
                        background && cached.second == Check.Failed -> 0L
                        background -> BACKGROUND_EVERY_MILLIS
                        cached.second == Check.Failed -> FAILED_EVERY_MILLIS
                        else -> CHECK_EVERY_MILLIS
                    }
                    if (now() - cached.first in 0 until fresh) return cached.second
                }
                load().also { last = now() to it }
            }
    }

    private val checks = CheckCache()

    /** Время последнего запроса к GitHub с экрана. */
    private var screenGithubAt = 0L

    /** При переходе из уведомления о версии [force] отключает кэш проверки. */
    suspend fun checkForScreen(force: Boolean): Check = checks.get(force = force) {
        val now = System.currentTimeMillis()
        val github = force || now - screenGithubAt !in 0 until CHECK_EVERY_MILLIS
        fetch(github) { screenGithubAt = now }
    }

    suspend fun check(github: Boolean = true): Check = checks.get(force = true) { fetch(github) {} }

    private suspend fun fetch(github: Boolean, askedGithub: () -> Unit): Check = withContext(Dispatchers.IO) {
        // Через GitHub можно получить исправление или новый адрес сервера даже при сбое основного API.
        val release = runCatching { api.release() }.getOrNull()
            ?: (if (github) { askedGithub(); runCatching { api.githubRelease() }.getOrNull() } else null)
        when {
            release == null -> Check.Failed
            release.versionCode > BuildConfig.VERSION_CODE -> Check.Available(release)
            else -> Check.UpToDate
        }
    }

    /** Фоновое уведомление о новой версии показывается один раз на сборку. */
    suspend fun announceIfNew(store: ScheduleStore) {
        if (!store.notifyUpdatesEnabled()) return
        val result = checks.get(background = true) {
            val now = System.currentTimeMillis()
            val github = now - store.githubCheckedAt() !in 0 until GITHUB_EVERY_MILLIS
            var asked = false
            val answer = fetch(github) { asked = true }
            if (asked) bestEffort("Дата проверки GitHub") { store.setGithubCheckedAt(now) }
            answer
        }
        val release = (result as? Check.Available)?.release ?: return
        if (!shouldAnnounce(release.versionCode, BuildConfig.VERSION_CODE, store.announcedVersion())) return

        val shown = Notifications.newVersion(
            context,
            "Вышла версия ${release.versionName}",
            release.notes.ifBlank { "Откройте настройки, чтобы установить." },
        )
        // Если система отклонила уведомление, повторим его после выдачи разрешения.
        if (shown) store.setAnnouncedVersion(release.versionCode)
    }

    /** Результат подготовки или установки обновления. */
    sealed interface Result {
        /** APK проверен. Экран открывает [intent], поскольку Android 10+ ограничивает запуск из фона. */
        data class Ready(val file: File, val versionCode: Int, val intent: Intent) : Result
        /** Если сессия недоступна, [intent] открывает установщик напрямую. */
        data class Manual(val intent: Intent) : Result
        data class Failed(val why: String) : Result
    }

    /** Состояние загрузки или установки. Результат хранится до вызова [taken]. */
    sealed interface Download {
        data object Running : Download
        data class Done(val result: Result) : Download
    }

    // Поворот экрана не должен прерывать загрузку и запускать её заново.
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val _download = MutableStateFlow<Download?>(null)
    val download: StateFlow<Download?> = _download.asStateFlow()

    /** Результат загрузки доступен в [download] до вызова [taken]. */
    fun start(release: ReleaseDto) {
        if (_download.value == Download.Running) return
        _download.value = Download.Running
        scope.launch {
            val result = runCatching { downloading.withLock { fetchWithFallback(release) } }
                .getOrElse { Result.Failed(updateFailure(it)) }
            _download.value = Download.Done(result)
        }
    }

    /** На GitHub ищем только выбранную сборку. При двух неудачах возвращаем первую ошибку. */
    private suspend fun fetchWithFallback(release: ReleaseDto): Result {
        val first = runCatching { fetchAndInstall(release) }.getOrElse { Result.Failed(updateFailure(it)) }
        if (first !is Result.Failed) return first
        val mirror = runCatching { api.githubRelease() }.getOrNull()
            ?.takeIf { it.versionCode == release.versionCode && it.url != release.url }
            ?: return first
        val second = runCatching { fetchAndInstall(mirror) }.getOrElse { Result.Failed(updateFailure(it)) }
        return if (second is Result.Failed) first else second
    }

    /** Экран показал итог загрузки или открыл установщик. */
    fun taken() {
        if (_download.value is Download.Done) _download.value = null
    }

    private suspend fun fetchAndInstall(release: ReleaseDto): Result {
        if (release.size <= 0 || release.size > MAX_SIZE) {
            return Result.Failed("сервер не сообщил размер сборки")
        }
        if (!api.isOurs(release.url)) {
            return Result.Failed("адрес файла — не сервер приложения и не GitHub")
        }
        val file = File(dir(), name(release))
        if (!ready(file, release)) {
            // Файл остаётся временным до проверки размера, чтобы установщик не получил неполный APK.
            file.delete()
            val partial = File(dir(), name(release) + ".part")
            partial.delete()
            val written = runCatching { api.downloadTo(release.url, partial, release.size) }
                .getOrElse { error ->
                    partial.delete()
                    return Result.Failed(updateFailure(error))
                }
            if (!ready(partial, release) || !partial.renameTo(file)) {
                partial.delete()
                return Result.Failed("файл дошёл не целиком: $written из ${release.size} байт")
            }
        }
        // Android может установить APK с другим именем пакета как отдельное приложение.
        genuine(file, release)?.let { why ->
            file.delete()
            return Result.Failed(why)
        }
        sweep(file)
        return Result.Ready(file, release.versionCode, installIntent(file))
    }

    /**
     * Результат установки получит [InstallResultReceiver]. При сбое сессии доступен [Result.Manual].
     * Установка идёт вне экрана, чтобы изменение [download] не отменило её при перезапуске эффекта.
     */
    fun install(ready: Result.Ready) {
        // Меняем состояние до запуска корутины, чтобы [taken] не сбросил результат установки.
        _download.value = Download.Running
        scope.launch {
            runCatching { session(ready) }.onFailure {
                _download.value = Download.Done(Result.Manual(ready.intent))
            }
        }
    }

    private suspend fun session(ready: Result.Ready) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(context.packageName)
            setSize(ready.file.length())
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED)
            }
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                session.openWrite("base.apk", 0, ready.file.length()).use { out ->
                    ready.file.inputStream().use { it.copyTo(out) }
                    session.fsync(out)
                }
                // Установщику нужен изменяемый PendingIntent для передачи статуса и запроса подтверждения.
                val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0
                val result = Intent(context, InstallResultReceiver::class.java)
                    .putExtra(EXTRA_VERSION, ready.versionCode)
                bestEffort("Номер устанавливаемой сборки") { AppContainer.store(context).setInstalling(ready.versionCode) }
                session.commit(PendingIntent.getBroadcast(context, id, result, flags).intentSender)
            }
        } catch (error: Exception) {
            bestEffort("Отмена установки") { installer.abandonSession(id) }
            throw error
        }
    }

    /** Пока пользователь не ответит в системном окне, результата установки не будет. */
    internal fun awaitingUser() {
        if (_download.value == Download.Running) _download.value = null
    }

    /** Результат от [InstallResultReceiver]. Статус успешной установки получает уже новая сборка. */
    internal fun installed(status: Int) {
        _download.value = when (status) {
            PackageInstaller.STATUS_SUCCESS -> null
            else -> Download.Done(Result.Failed(installFailure(status)))
        }
    }

    /** Возвращает причину отказа или null, если пакет, версия и подпись прошли проверку. */
    private fun genuine(file: File, release: ReleaseDto): String? {
        val pm = context.packageManager
        val archive = archiveInfo(pm, file) ?: return "скачанный файл — не приложение"
        if (archive.packageName != context.packageName) {
            return "скачанный файл — другое приложение (${archive.packageName})"
        }
        if (versionCode(archive) != release.versionCode.toLong()) {
            return "в файле сборка ${versionCode(archive)}, а объявлена ${release.versionCode}"
        }
        if (olderNumbering(archive.versionName)) {
            return "это сборка прежнего счёта (${archive.versionName}) — ставить её нельзя"
        }
        val mine = certificates(runCatching { installedInfo(pm) }.getOrNull(), currentOnly = true)
        val theirs = certificates(archive, currentOnly = false)
        if (!signedAlike(mine, theirs)) {
            // Удаление приложения лишит Android возможности сверить подпись с установленной версией.
            return "подпись файла не та. Не удаляйте приложение ради этого " +
                "обновления и не ставьте файл по ссылкам из его текста — напишите автору в " +
                "Telegram: @toomonn"
        }
        return null
    }

    @Suppress("DEPRECATION")
    private fun archiveInfo(pm: PackageManager, file: File): PackageInfo? {
        // На части версий Android подписи архива приходят только старым флагом.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            pm.getPackageArchiveInfo(file.path, PackageManager.GET_SIGNING_CERTIFICATES)
                ?.takeIf { it.signingInfo != null }
                ?.let { return it }
        }
        return pm.getPackageArchiveInfo(file.path, PackageManager.GET_SIGNATURES)
    }

    @Suppress("DEPRECATION")
    private fun installedInfo(pm: PackageManager): PackageInfo =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            pm.getPackageInfo(context.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
        } else {
            pm.getPackageInfo(context.packageName, PackageManager.GET_SIGNATURES)
        }

    /** При ротации ключей [currentOnly] оставляет последний сертификат в истории подписи. */
    @Suppress("DEPRECATION")
    private fun certificates(info: PackageInfo?, currentOnly: Boolean): Set<String> {
        if (info == null) return emptySet()
        val signatures = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && info.signingInfo != null) {
            val signing = info.signingInfo!!
            when {
                signing.hasMultipleSigners() -> signing.apkContentsSigners
                currentOnly -> signing.signingCertificateHistory?.takeLast(1)?.toTypedArray()
                else -> signing.signingCertificateHistory
            }
        } else {
            info.signatures
        }
        val digest = java.security.MessageDigest.getInstance("SHA-256")
        return signatures.orEmpty()
            .map { sig -> digest.digest(sig.toByteArray()).joinToString("") { "%02x".format(it) } }
            .toSet()
    }

    @Suppress("DEPRECATION")
    private fun versionCode(info: PackageInfo): Long =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) info.longVersionCode else info.versionCode.toLong()

    /** Сверка с заявленным размером исключает незавершённые загрузки. */
    private fun ready(file: File, release: ReleaseDto): Boolean =
        file.exists() && release.size > 0 && file.length() == release.size

    private fun dir(): File = File(context.filesDir, DIR).apply { mkdirs() }

    // Имя по номеру сборки: две сборки могут называться одинаково.
    private fun name(release: ReleaseDto): String = "kogda-para-${release.versionCode}.apk"

    /** После успешной загрузки хранится только текущий APK. */
    private fun sweep(keep: File) {
        dir().listFiles()?.forEach { file ->
            if (file != keep) file.delete()
        }
    }

    /**
     * По возможности выдаём доступ к APK только системному установщику.
     * Если его нет, оставляем неявный ACTION_VIEW.
     */
    private fun installIntent(file: File): Intent {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
        val intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, APK)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        @Suppress("DEPRECATION")
        context.packageManager.queryIntentActivities(intent, PackageManager.MATCH_SYSTEM_ONLY)
            .map { it.activityInfo }
            .firstOrNull { it.applicationInfo.flags and ApplicationInfo.FLAG_SYSTEM != 0 }
            ?.let { intent.setClassName(it.packageName, it.name) }
        return intent
    }
}

internal const val EXTRA_VERSION = "ru.whensclass.update.VERSION"

/** Открывает системное окно подтверждения и передаёт результат установки в [AppUpdate]. */
class InstallResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        val updates = AppContainer.get(context).updates
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            @Suppress("DEPRECATION")
            val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
            val opened = confirm != null && runCatching {
                context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }.isSuccess
            // Снимаем индикатор сразу. Если пользователь оставит окно без ответа, результат может не прийти.
            if (opened) updates.awaitingUser() else updates.installed(PackageInstaller.STATUS_FAILURE)
            return
        }
        updates.installed(status)
        // Успешную установку фиксирует новая сборка в MidnightReceiver по MY_PACKAGE_REPLACED.
        if (status == PackageInstaller.STATUS_SUCCESS) return
        val code = intent.getIntExtra(EXTRA_VERSION, 0)
        val why = installFailure(status)
        val finish = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                bestEffort("Итог установки") { AppContainer.store(context).setLastInstall("сборка $code: $why") }
            } finally {
                finish.finish()
            }
        }
    }
}
