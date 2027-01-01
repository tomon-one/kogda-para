package ru.whensclass.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Формат ответов описан в docs/api.md. Отсутствующие необязательные поля получают значения по умолчанию. */
@Serializable
data class ScheduleDto(
    @SerialName("g") val groupId: String,
    @SerialName("gn") val groupName: String,
    @SerialName("gen") val generatedAt: String,
    @SerialName("src") val sheet: String? = null,
    @SerialName("cov") val coverage: List<String> = emptyList(),
    @SerialName("bells") val bells: Map<String, List<String>> = emptyMap(),
    @SerialName("days") val days: List<DayDto> = emptyList(),
    /** Лист таблицы колледжа, с которого эти дни: адрес с `#gid=`. */
    @SerialName("src_url") val sourceUrl: String? = null,
    /** Колонка группы в этом листе, буквами как в Sheets: «EQ». */
    @SerialName("col") val column: String? = null,
    /** «teacher» у расписания преподавателя: там подпись группы у каждой пары. */
    @SerialName("kind") val kind: String? = null,
    /** При объединении [combineGroups] ставит основную группу первой. Номер метки на единицу больше индекса. */
    @kotlinx.serialization.Transient val groupNames: List<String> = emptyList(),
    @kotlinx.serialization.Transient val groupIds: List<String?> = emptyList(),
) {
    val isTeacher: Boolean get() = kind == "teacher"

    /** Особое расписание звонков на день целиком заменяет обычное. */
    fun bellsOf(day: DayDto?): Map<String, List<String>> = day?.ownBells?.takeIf { it.isNotEmpty() } ?: bells

    /** Звонки дня по дате: дня в расписании нет — обычные. */
    fun bellsOn(date: java.time.LocalDate): Map<String, List<String>> =
        bellsOf(date.toString().let { iso -> days.firstOrNull { it.date == iso } })

    /**
     * В снимках до 0.1.4 встречаются пары соседней подгруппы.
     * Подпись есть и у своих пар, поэтому сверяем её с названием группы. У преподавателя это правило не действует.
     */
    fun isNeighbours(lesson: LessonDto): Boolean =
        !isTeacher && lesson.groups != null && lesson.groups != groupName

    /** При выборе ближайшей пары и расчёте напоминаний пропускаем отменённые занятия и пары соседней подгруппы. */
    fun isMine(lesson: LessonDto): Boolean = !lesson.isCancelled && !isNeighbours(lesson)

    /** Для напоминания нужны и отменённые занятия своей подгруппы с тем же номером ([LessonDto.isCancelled]). */
    fun cancelledHalf(day: DayDto, number: Int): List<LessonDto> =
        day.lessons.filter { it.number == number && it.isCancelled && !isNeighbours(it) }

    /** При миграции снимков до 0.1.4 убираем чужие пары и подписи своей группы ([ScheduleStore.migrateGroups]). */
    fun ownOnly(): ScheduleDto = copy(
        days = days.map { day ->
            day.copy(
                lessons = day.lessons.filterNot(::isNeighbours)
                    .map { if (it.groups == groupName) it.copy(groups = null) else it },
            )
        },
    )
}

@Serializable
data class DayDto(
    @SerialName("d") val date: String,
    @SerialName("l") val lessons: List<LessonDto> = emptyList(),
    /** Строка листа, где стоит дата этого дня, — чтобы ссылка подвела к ней. */
    @SerialName("row") val row: Int? = null,
    /** Колонка группы в этот день, если день прочитан по повторному заголовку с другой раскладкой. */
    @SerialName("col") val column: String? = null,
    /** Свои звонки дня: номер пары → начало и конец. Пусто — обычные ([ScheduleDto.bellsOf]). */
    @SerialName("bl") val ownBells: Map<String, List<String>> = emptyMap(),
    /** Выходной, добавленный в [ru.whensclass.ui.daysWithGaps]. В ответе сервера этого дня нет. */
    @kotlinx.serialization.Transient val absent: Boolean = false,
    /** Сервер не прочитал этот день в таблице: «kept» или «missing» ([unread]). */
    @SerialName("un") val unreadMark: String? = null,
    /** У преподавателя здесь перечислены группы с непрочитанным расписанием за день. */
    @SerialName("ug") val unreadGroups: List<String> = emptyList(),
    /** У преподавателя при «missing» — группы, чьи пары этого дня прежние. */
    @SerialName("uk") val unreadKept: List<String> = emptyList(),
    /** Только для экрана. Дополнительные группы с непрочитанным расписанием за день ([combineGroups]). */
    @kotlinx.serialization.Transient val unreadOthers: List<UnreadOther> = emptyList(),
    /** Календарный график колледжа: «session», «holidays» или «practice» ([DayState]). */
    @SerialName("st") val stateMark: String? = null,
) {
    val unread: UnreadDay?
        get() = when (unreadMark) {
            "kept" -> UnreadDay.KEPT
            "missing" -> UnreadDay.MISSING
            else -> null
        }

    val state: DayState?
        get() = when (stateMark) {
            "session" -> DayState.SESSION
            "holidays" -> DayState.HOLIDAYS
            "practice" -> DayState.PRACTICE
            else -> null
        }
}

/** Что говорит календарный график колледжа про день ([DayDto.state]). */
enum class DayState {
    SESSION,
    HOLIDAYS,
    PRACTICE,
}

enum class UnreadDay {
    /** Пары дня — прежние, из последнего прочитанного снимка. */
    KEPT,

    /** Без прежнего снимка пустой день не означает, что пар нет. */
    MISSING,
}

/** Непрочитанный день другой выбранной группы — с её именем. */
data class UnreadOther(val name: String, val kind: UnreadDay)

@Serializable
data class LessonDto(
    @SerialName("n") val number: Int,
    @SerialName("s") val subject: String,
    /** Короткое имя предмета из словаря службы; есть, только когда отличается. */
    @SerialName("sn") val shortSubject: String? = null,
    @SerialName("k") val kind: String? = null,
    @SerialName("t") val teachers: List<String> = emptyList(),
    @SerialName("r") val room: String? = null,
    @SerialName("u") val url: String? = null,
    // Пара идёт не в аудитории. Признак отдельный от ссылки: в таблице часто просто «онлайн», а ссылку дают позже.
    @SerialName("o") val online: Int = 0,
    @SerialName("x") val cancelled: Int = 0,
    @SerialName("c") val note: String? = null,
    @SerialName("gr") val groups: String? = null,
    /**
     * Колонка пары в листе: у преподавателя — группы этой пары; у группы — только в днях,
     * прочитанных по повторному заголовку.
     */
    @SerialName("col") val column: String? = null,
    /** Индексы групп в [ScheduleDto.groupNames] для экрана. Ноль обозначает свою группу, пустой список — одну группу. */
    @kotlinx.serialization.Transient val slots: List<Int> = emptyList(),
) {
    val isCancelled: Boolean get() = cancelled != 0

    /** В старых снимках онлайн определяем по ссылке без аудитории. У очной пары тоже может быть ссылка. */
    val isOnline: Boolean get() = online != 0 || (url != null && room == null)

    /** Исходный предмет из примечания «вместо: X». Сервер разделяет примечания точкой с запятой. */
    val replaces: String?
        get() = note?.split(";")?.map { it.trim() }?.firstOrNull { it.startsWith(INSTEAD) }
            ?.removePrefix(INSTEAD)?.trim()?.ifEmpty { null }

    companion object {
        private const val INSTEAD = "вместо: "
    }
}

@Serializable
data class GroupsDto(
    @SerialName("gen") val generatedAt: String,
    @SerialName("groups") val groups: List<GroupDto>,
)

@Serializable
data class GroupDto(
    @SerialName("id") val id: String,
    @SerialName("name") val name: String,
)

@Serializable
data class TeachersDto(
    @SerialName("gen") val generatedAt: String,
    @SerialName("teachers") val teachers: List<GroupDto>,
)

/** Кабинеты дня (docs/api.md, /v2/rooms): что занято на каждой паре, по корпусам, накладки. */
@Serializable
data class RoomsDto(
    @SerialName("date") val date: String,
    @SerialName("days") val days: List<String> = emptyList(),
    @SerialName("bells") val bells: Map<String, List<String>> = emptyMap(),
    @SerialName("buildings") val buildings: List<BuildingDto> = emptyList(),
    /** Номер пары -> кабинет -> кто в нём. */
    @SerialName("busy") val busy: Map<String, Map<String, List<RoomUseDto>>> = emptyMap(),
    @SerialName("clashes") val clashes: List<ClashDto> = emptyList(),
    /** Группы, у которых день не прочитан: их кабинеты не учтены. */
    @SerialName("unread") val unread: List<String> = emptyList(),
    /** Число групп без опубликованного расписания на день. Их аудитории не учтены. */
    @SerialName("unpublished") val unpublished: Int = 0,
)

@Serializable
data class BuildingDto(
    @SerialName("name") val name: String,
    @SerialName("rooms") val rooms: List<RoomDto> = emptyList(),
)

@Serializable
data class RoomDto(
    @SerialName("room") val room: String,
    @SerialName("floor") val floor: String = "",
)

@Serializable
data class RoomUseDto(
    @SerialName("g") val group: String,
    @SerialName("s") val subject: String,
    @SerialName("t") val teachers: List<String> = emptyList(),
)

@Serializable
data class ClashDto(
    @SerialName("n") val number: Int,
    @SerialName("room") val room: String,
    @SerialName("lessons") val lessons: List<RoomUseDto> = emptyList(),
)

@Serializable
data class ExamsDto(val rows: List<ExamDayDto>)

@Serializable
data class ExamDayDto(val date: String, val group: String, val events: List<ExamEventDto>)

@Serializable
data class ExamEventDto(val title: String, val details: List<String>, val time: String, val place: String,
                        val links: List<String> = emptyList(), val audience: List<String> = emptyList()) {
    fun caption(line: String): String = links.fold(line) { text, url -> text.replace(url, "") }.trim()
}

/** Лист пересдач колледжа (docs/api.md, /v2/retakes): по преподавателям, без групп. */
@Serializable
data class RetakesDto(
    @SerialName("title") val title: String? = null,
    @SerialName("rows") val rows: List<RetakeDto> = emptyList(),
    @SerialName("redirects") val redirects: List<RetakeRedirectDto> = emptyList(),
)

@Serializable
data class RetakeDto(
    @SerialName("teacher") val teacher: String,
    @SerialName("dates") val dates: String = "",
    @SerialName("time") val time: String = "",
    @SerialName("room") val room: String = "",
    @SerialName("slots") val slots: List<RetakeSlotDto> = emptyList(),
    @SerialName("teacher_id") val teacherId: String? = null,
    @SerialName("subjects") val subjects: List<String> = emptyList(),
)

@Serializable
data class RetakeSlotDto(
    @SerialName("from") val from: String,
    @SerialName("to") val to: String,
    @SerialName("time") val time: String = "",
)

@Serializable
data class RetakeRedirectDto(
    @SerialName("to") val to: String,
    @SerialName("teachers") val teachers: List<String> = emptyList(),
    /** Идентификатор принимающего преподавателя. null, если указан кабинет или преподаватель не найден. */
    @SerialName("to_id") val toId: String? = null,
    /** Идентификаторы преподавателей в порядке их перечисления в [teachers]. */
    @SerialName("teacher_ids") val teacherIds: List<String?> = emptyList(),
)

@Serializable
data class NoticeDto(
    val text: String,
    val until: String,
    val id: String? = null,
    val md: String? = null,
) {
    val expiresAt: Long? get() = runCatching { java.time.Instant.parse(until).toEpochMilli() }.getOrNull()
    val key: String get() = id?.takeIf(String::isNotBlank)?.let { "id:$it" } ?: "text:$text"
}

@Serializable
data class MetaDto(
    @SerialName("gen") val generatedAt: String,
    @SerialName("status") val status: String = "ok",
    /** Ссылка на таблицу колледжа на случай сбоя обновления. */
    @SerialName("src_url") val sourceUrl: String? = null,
    /** С какого момента сервер не обновляется — только при `status` не `ok`. */
    @SerialName("since") val since: String? = null,
    /** Когда служба последний раз читала таблицу (UTC); null — ещё ни разу. */
    @SerialName("checked") val checked: String? = null,
    @SerialName("calendar") val calendar: String? = null,
    /**
     * Состояние обновления без непрочитанных дней одной-двух групп. Прежним версиям сервер отдаёт
     * такие дни общим `stale`.
     */
    @SerialName("refresh") val refresh: String? = null,
    /** Самая старая сборка, которой сервер ещё отвечает; нет — отвечает всем. */
    @SerialName("min") val minBuild: Int? = null,
    val notice: NoticeDto? = null,
    // Для пользователя приложение формулирует ошибку само. Поле `err` содержит техническое описание.
) {
    /** Обновляется ли сервер: непрочитанные дни — не общий сбой. */
    val health: String get() = refresh ?: status
}
