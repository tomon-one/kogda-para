package ru.whensclass.data

import java.time.Instant
import java.time.format.DateTimeParseException
import kotlinx.coroutines.flow.first

/** Все поля выбора участвуют в сравнении, чтобы устаревший ответ не перезаписал расписание. */
internal data class Subject(
    val teacher: Boolean,
    val id: String?,
    /** Остальные выбранные группы, id по порядку. */
    val extras: List<String> = emptyList(),
) {
    /**
     * Смена дополнительных групп не должна отменять обновление основной.
     * Их расписания записывает [ScheduleRepository.writeExtras] с учётом текущего выбора.
     */
    fun own(): Subject = copy(extras = emptyList())
}

/** Повторно сверяем выбор перед записью. Если он изменился, возвращаем null без вызова [write]. */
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

/** С 22:00 до 07:00 по времени колледжа копим изменения для утреннего уведомления (quiet_hours в push/quiet.py). */
internal fun quietHours(now: java.time.LocalDateTime): Boolean = now.hour >= 22 || now.hour < 7

/** Объединяем новые и непрочитанные изменения без повторов и прошедших дней. Лимит — [MAX_CHANGE_LINES] строк. */
internal fun mergeChanges(
    pending: List<Pair<String, String>>,
    fresh: List<Pair<String, String>>,
    today: java.time.LocalDate,
): List<Pair<String, String>> {
    // Повтор строки встаёт на своё последнее место: иначе «вернули → отменили → вернули» кончалось бы «отменили».
    val lines = (pending + fresh).filter { it.first >= today.toString() }
    val kept = lines.filterIndexed { index, line -> lines.subList(index + 1, lines.size).none { it == line } }
    if (kept.size <= MAX_CHANGE_LINES) return kept
    // Сначала оставляем свежие изменения в исходном порядке, начиная с сегодняшних.
    val freshKept = fresh.filter { it.first >= today.toString() }.distinct()
    if (freshKept.size >= MAX_CHANGE_LINES) return freshKept.take(MAX_CHANGE_LINES)
    val older = kept.filterNot { it in freshKept }
    // Среди прежних строк приоритет у ближайших дней, внутри дня — у последних изменений. Порядок показа сохраняется.
    val room = MAX_CHANGE_LINES - freshKept.size
    val keep = older.indices.sortedWith(compareBy({ older[it].first }, { -it })).take(room).toSet()
    return older.filterIndexed { index, _ -> index in keep } + freshKept
}

/** Ограничение числа строк в развёрнутом уведомлении. */
internal const val MAX_CHANGE_LINES = 8

// WorkManager может дождаться сети намного позже запуска. Тогда нужна новая проверка.
internal fun widgetCheckCovered(requested: Long, checked: Long, now: Long): Boolean =
    requested > 0 && checked >= requested && now - checked in 0L..10_000L

/** Результат обновления для экрана приложения. */
sealed interface RefreshResult {
    data object Updated : RefreshResult
    /** Для групп из [missed] не удалось обновить расписание. У групп из [fresh] нет и прежнего снимка. */
    data class Partial(val missed: List<String>, val fresh: Set<String> = emptySet()) : RefreshResult
    data object AlreadyFresh : RefreshResult
    data object NoGroup : RefreshResult
    /** Группы (преподавателя) в таблице больше нет — пора выбрать заново. */
    data object Gone : RefreshResult
    data class Failed(val error: Throwable) : RefreshResult
}

/** Задержка перед уведомлением о сбое сервера. */
const val STALE_NOTIFY_AFTER_MILLIS = 2L * 60 * 60 * 1000

/**
 * Порог недоступности сервера при работающем интернете. В отличие от `stale`, это состояние
 * телефон определяет сам, поскольку /v2/meta тоже недоступен.
 */
const val UNREACHABLE_BROKEN_AFTER_MILLIS = 30L * 60 * 1000

/** Состояние, которое телефон ставит сам, когда сервер не отвечает. */
const val STATUS_UNREACHABLE = "unreachable"

/** Во время правки таблицы (`refresh` в /v2/meta) уведомление о сбое не требуется. */
const val STATUS_EDITING = "editing"

/** Для продолжения обновлений нужна новая сборка (HTTP 426 или `min` в /v2/meta выше текущего номера). */
const val STATUS_UNSUPPORTED = "unsupported"
