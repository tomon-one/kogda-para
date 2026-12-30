package ru.whensclass.data

import java.time.Instant
import java.time.format.DateTimeParseException
import kotlinx.coroutines.flow.first

/**
 * Чьё расписание запрошено. Сравнивается целиком: сменилось любое поле — ответ уже не тот.
 * Отдельным типом, чтобы поле нельзя было забыть в сравнении.
 */
internal data class Subject(
    val teacher: Boolean,
    val id: String?,
    /** Остальные выбранные группы, id по порядку. */
    val extras: List<String> = emptyList(),
) {
    /**
     * Только своё: роль и выбранный — чтобы «Убрать» другую группу посреди обновления не
     * выбрасывало своё свежее. Другие пишутся по нынешнему выбору
     * ([ScheduleRepository.writeExtras]).
     */
    fun own(): Subject = copy(extras = emptyList())
}

/**
 * Записать ответ, только если он всё ещё про то, о чём спрашивали: выбор спрашиваем заново перед
 * записью, и всё, что пишет на телефон, — внутри [write]. `null` — ответ чужой, ничего не записано.
 */
internal suspend fun <T : Any> writeIfStillAsked(
    asked: Subject,
    current: suspend () -> Subject,
    write: suspend () -> T,
): T? = if (current() == asked) write() else null

/** Резерв может включиться между запросами состояния и пар. Сверяем время самого снимка. */
internal fun ScheduleDto.isRollback(previous: ScheduleDto?, meta: MetaDto?): Boolean {
    if (previous == null || generatedAt == previous.generatedAt) return false
    if (meta?.health == "ok" && meta.generatedAt == generatedAt) return false
    return try {
        Instant.parse(generatedAt).isBefore(Instant.parse(previous.generatedAt))
    } catch (_: DateTimeParseException) {
        false
    }
}

/**
 * Тихие часы по времени колледжа: с 22:00 до 7:00 об изменениях не сообщаем — копим и присылаем
 * одно утром (quiet_hours в push/service.py).
 */
internal fun quietHours(now: java.time.LocalDateTime): Boolean = now.hour >= 22 || now.hour < 7

/**
 * Строки уведомления об изменениях: непрочитанные прежние и новые, без прошедших дней и повторов,
 * не больше [MAX_CHANGE_LINES] последних.
 */
internal fun mergeChanges(
    pending: List<Pair<String, String>>,
    fresh: List<Pair<String, String>>,
    today: java.time.LocalDate,
): List<Pair<String, String>> {
    // Повтор строки встаёт на своё последнее место: иначе «вернули → отменили → вернули» кончалось бы «отменили».
    val lines = (pending + fresh).filter { it.first >= today.toString() }
    val kept = lines.filterIndexed { index, line -> lines.subList(index + 1, lines.size).none { it == line } }
    if (kept.size <= MAX_CHANGE_LINES) return kept
    // Свежая правка целиком важнее висящих строк; внутри неё — сначала сегодня, а не «последние восемь» по дням.
    val freshKept = fresh.filter { it.first >= today.toString() }.distinct()
    if (freshKept.size >= MAX_CHANGE_LINES) return freshKept.take(MAX_CHANGE_LINES)
    val older = kept.filterNot { it in freshKept }
    // Из висящих уходят сначала строки о более далёком дне, в одном дне — более старые; порядок оставшихся прежний.
    val room = MAX_CHANGE_LINES - freshKept.size
    val keep = older.indices.sortedWith(compareBy({ older[it].first }, { -it })).take(room).toSet()
    return older.filterIndexed { index, _ -> index in keep } + freshKept
}

/** Больше строк шторка всё равно не покажет развёрнутой. */
internal const val MAX_CHANGE_LINES = 8

// WorkManager может дождаться сети намного позже запуска. Тогда нужна новая проверка.
internal fun widgetCheckCovered(requested: Long, checked: Long, now: Long): Boolean =
    requested > 0 && checked >= requested && now - checked in 0L..10_000L

/** Что случилось при обновлении — приложению есть что показать, виджету нет. */
sealed interface RefreshResult {
    data object Updated : RefreshResult
    /**
     * Своё обновилось, а другие группы не все: на экране их прежние пары, галочка обещала бы
     * свежесть. [fresh] — те из [missed], чьих пар на телефоне ещё нет.
     */
    data class Partial(val missed: List<String>, val fresh: Set<String> = emptySet()) : RefreshResult
    data object AlreadyFresh : RefreshResult
    data object NoGroup : RefreshResult
    /** Группы (преподавателя) в таблице больше нет — пора выбрать заново. */
    data object Gone : RefreshResult
    data class Failed(val error: Throwable) : RefreshResult
}

/** Сколько сервер должен пролежать, прежде чем телефон скажет об этом уведомлением. */
const val STALE_NOTIFY_AFTER_MILLIS = 2L * 60 * 60 * 1000

/**
 * Сколько сервер может не отвечать при живой сети телефона, прежде чем это сбой, а не чих. Отдельно
 * от `stale`: когда сервер лежит целиком, /v2/meta о сбое не скажет.
 */
const val UNREACHABLE_BROKEN_AFTER_MILLIS = 30L * 60 * 1000

/** Состояние, которое телефон ставит сам, когда сервер не отвечает. */
const val STATUS_UNREACHABLE = "unreachable"

/** Автор сказал, что колледж правит таблицу: не сбой сервера, а ожидание (`refresh` в /v2/meta). */
const val STATUS_EDITING = "editing"

/**
 * Сервер не обслуживает эту сборку (426 или `min` в /v2/meta выше её номера): расписание не
 * обновится, пока приложение не обновят.
 */
const val STATUS_UNSUPPORTED = "unsupported"
