package ru.whensclass.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Ограничение учитывает основную группу и позволяет показать все шесть подгрупп вместе. */
const val MAX_GROUPS = 6

/**
 * Общая пара иногда указана только у одной подгруппы. Дополнительные группы видны на экране,
 * а виджеты, напоминания и уведомления используют только основную.
 */
@Serializable
data class ExtraGroup(
    @SerialName("id") val id: String,
    @SerialName("name") val name: String,
    /** Повторный 404 через час подтверждает отсутствие группы. Выбор сохраняется на случай её возвращения. */
    @SerialName("gone") val gone: Boolean = false,
    /** Когда сервер впервые ответил на неё 404, мс; null — отвечает. */
    @SerialName("gone_since") val goneSince: Long? = null,
    /** Статус уведомления хранится отдельно от [gone], чтобы повторить показ после выдачи разрешения. */
    @SerialName("told") val told: Boolean = gone,
)

/**
 * Общее расписание для экрана в пределах дат основной группы. Совпадающие пары получают метки всех групп.
 * Внутри одного номера идут сначала свои пары, затем остальные в порядке выбора. Для незагруженных [extras]
 * сохраняем номер метки.
 */
fun combineGroups(main: ScheduleDto, extras: List<Pair<String, ScheduleDto?>>): ScheduleDto {
    if (extras.isEmpty() || main.isTeacher) return main
    val names = listOf(main.groupName) + extras.map { it.first }
    val ownDates = main.days.map { it.date }.filterTo(mutableSetOf()) { it.isNotEmpty() }
    val first = ownDates.minOrNull()
    val last = ownDates.maxOrNull()
    val theirs = extras.map { (_, schedule) -> schedule?.days.orEmpty().associateBy { it.date } }
    val extraDates = theirs.flatMap { it.keys }.filterTo(mutableSetOf()) {
        first != null && last != null && it in first..last && it !in ownDates
    }
    val days = (main.days + extraDates.map { date ->
        // Если своего дня нет, берём последние известные звонки других групп в порядке выбора.
        val bells = theirs.asReversed().firstNotNullOfOrNull { it[date]?.ownBells?.takeIf { b -> b.isNotEmpty() } }
        DayDto(date = date, ownBells = bells.orEmpty())
    }).sortedBy { it.date }
    return main.copy(
        groupNames = names,
        groupIds = listOf(main.groupId) + extras.map { it.second?.groupId },
        days = days.map { day ->
            val rows = day.lessons.map { it.copy(slots = listOf(0)) }.toMutableList()
            val unread = mutableListOf<UnreadOther>()
            theirs.forEachIndexed { index, byDate ->
                val slot = index + 1
                val other = byDate[day.date] ?: return@forEachIndexed
                other.unread?.let { unread += UnreadOther(names[slot], it) }
                other.lessons.forEach { lesson ->
                    val at = rows.indexOfFirst { same(it, lesson) && slot !in it.slots }
                    if (at >= 0) rows[at] = rows[at].copy(slots = rows[at].slots + slot)
                    else rows += lesson.copy(groups = null, slots = listOf(slot))
                }
            }
            // sortedBy устойчива: в один номер своя пара выше чужих.
            day.copy(lessons = rows.sortedBy { it.number }, unreadOthers = unread)
        },
    )
}

/** Остальные подгруппы своей группы: для «ИСП-924/1» — «ИСП-924/2» и дальше по номеру. Пусто, если подгрупп нет. */
fun subgroupsOf(name: String, groups: List<GroupDto>): List<GroupDto> {
    val base = SUBGROUP.matchEntire(name.trim())?.groupValues?.get(1) ?: return emptyList()
    return groups
        .mapNotNull { group ->
            val match = SUBGROUP.matchEntire(group.name.trim()) ?: return@mapNotNull null
            if (match.groupValues[1] != base || group.name.trim() == name.trim()) return@mapNotNull null
            match.groupValues[2].toIntOrNull()?.let { it to group }
        }
        .sortedBy { it.first }
        .map { it.second }
}

private val SUBGROUP = Regex("""(.+)/(\d+)""")

/** Подгруппы с одинаковым предметом в разных аудиториях должны видеть обе пары. */
internal fun same(a: LessonDto, b: LessonDto): Boolean =
    a.number == b.number &&
        a.subject.trim() == b.subject.trim() &&
        a.room?.trim() == b.room?.trim() &&
        a.url == b.url &&
        a.isOnline == b.isOnline &&
        a.isCancelled == b.isCancelled && a.hasCredit == b.hasCredit
