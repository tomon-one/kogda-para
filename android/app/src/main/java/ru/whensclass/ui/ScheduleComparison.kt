package ru.whensclass.ui

import ru.whensclass.data.ALL_GROUPS
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.time.LocalDate
import java.time.LocalDateTime
import ru.whensclass.data.DAYS
import ru.whensclass.data.DayDto
import ru.whensclass.data.DayState
import ru.whensclass.data.ExtraGroup
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.SubjectNames
import ru.whensclass.data.UnreadDay
import ru.whensclass.data.hasCredit
import ru.whensclass.data.withoutCredit
import ru.whensclass.data.same
import ru.whensclass.data.weekStart
import ru.whensclass.widget.currentLessonNumber
import ru.whensclass.widget.formatDayTitle
import ru.whensclass.widget.formatDayTitleShort
import ru.whensclass.widget.onlineLabel
import ru.whensclass.widget.roomLabel

private val PAIR_COLUMN = 42.dp
private val CELL_INSET = 8.dp

internal class ScheduleComparison(
    val own: ScheduleDto,
    val group: ExtraGroup,
    val other: ScheduleDto?,
    today: LocalDate,
) {
    private val from = weekStart(today).toString()
    private val to = weekStart(today).plusDays(DAYS.toLong()).toString()
    private val leftDays = daysWithGaps(own).associateBy { it.date }
    private val rightDays = other?.let(::daysWithGaps).orEmpty().associateBy { it.date }
    private val dates = (leftDays.keys + rightDays.keys)
        .filter { runCatching { LocalDate.parse(it) }.isSuccess }
        .sorted()
    val days = dates.filter { it >= from && it < to }.ifEmpty { dates }.mapNotNull { date ->
        leftDays[date]?.takeUnless { it.absent } ?: rightDays[date] ?: leftDays[date]
    }

    fun day(date: String, slot: Int): DayDto? = if (slot == 0) leftDays[date] else rightDays[date]

    fun lessons(date: String, slot: Int): List<LessonDto> {
        val schedule = if (slot == 0) own else other ?: return emptyList()
        val day = day(date, slot)?.takeUnless { it.unread == UnreadDay.MISSING }
        return day?.lessons.orEmpty().filterNot(schedule::isNeighbours)
    }

    fun status(date: String, slot: Int, now: LocalDateTime? = null): String? {
        val day = day(date, slot)
        return when {
            slot == 1 && group.gone -> "Группы нет в таблице"
            slot == 1 && other == null -> "Расписание не загружено"
            day == null && LocalDate.parse(date).dayOfWeek == java.time.DayOfWeek.SUNDAY -> "Выходной"
            day == null -> "Ещё не опубликовано"
            day.unread == UnreadDay.MISSING -> "Не прочитан"
            day.unread == UnreadDay.KEPT -> "Не прочитан, показано прежнее"
            day.state != null -> day.state?.let(::stateDayText)
            day.absent -> absentDay()
            lessons(date, slot).isEmpty() -> {
                val days = (if (slot == 0) leftDays else rightDays).values.toList()
                freeDay(date, freePairStart = startsFreePair(date, days), now = now)
            }
            else -> null
        }
    }

    fun allDay(date: String, slot: Int): Boolean {
        val day = day(date, slot) ?: return false
        return day.unread == null && (day.state == null || day.state == DayState.PRACTICE) && lessons(date, slot).isEmpty()
    }

    fun bells(date: String, slot: Int): Map<String, List<String>> =
        (if (slot == 0) own else other)?.bellsOf(day(date, slot)).orEmpty()
}

internal fun comparisonDetails(lesson: LessonDto, shared: Boolean): String =
    listOfNotNull(
        "Обе группы".takeIf { shared },
        if (lesson.isOnline) onlineLabel(lesson) else roomLabel(lesson.room),
        "Зачёт".takeIf { lesson.hasCredit },
        "Отменена".takeIf { lesson.isCancelled },
    ).joinToString(" · ")

internal data class ComparisonRow(val number: Int, val left: List<LessonDto>, val right: List<LessonDto>) {
    val common: LessonDto?
        get() {
            val a = left.singleOrNull() ?: return null
            val b = right.singleOrNull() ?: return null
            return a.takeIf { same(a, b) && a.teachers == b.teachers && a.kind == b.kind && a.note == b.note }
        }
}

internal fun comparisonRows(left: List<LessonDto>, right: List<LessonDto>): List<ComparisonRow> {
    val byLeft = left.groupBy { it.number }
    val byRight = right.groupBy { it.number }
    return (byLeft.keys + byRight.keys).sorted().map { ComparisonRow(it, byLeft[it].orEmpty(), byRight[it].orEmpty()) }
}

@Composable
internal fun ComparisonPicker(main: String, groups: List<ExtraGroup>, selected: String, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val label = groups.firstOrNull { it.id == selected }?.name ?: "Общий список"
    val colors = MaterialTheme.colorScheme
    val picker: @Composable (Modifier) -> Unit = { modifier ->
        BoxWithConstraints(modifier, contentAlignment = Alignment.Center) {
            val menuModifier = if (selected == ALL_GROUPS) Modifier.width(maxWidth) else Modifier
            Row(
                Modifier.heightIn(min = 40.dp)
                    .padding(horizontal = 4.dp)
                    .clip(RoundedCornerShape(10.dp))
                    .clickable(role = Role.Button, onClickLabel = "Выбрать режим расписания") { open = true }
                    .padding(horizontal = 4.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    Modifier.background(colors.surfaceVariant, RoundedCornerShape(8.dp))
                        .padding(horizontal = 8.dp, vertical = 3.dp),
                    horizontalArrangement = Arrangement.spacedBy(3.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(label, Modifier.weight(1f, fill = false), color = colors.primary,
                        style = MaterialTheme.typography.labelMedium, textAlign = TextAlign.Center)
                    Icon(Icons.Default.KeyboardArrowDown, contentDescription = null,
                        Modifier.size(16.dp), tint = colors.primary)
                }
            }
            DropdownMenu(expanded = open, onDismissRequest = { open = false }, modifier = menuModifier) {
                (groups + ExtraGroup(ALL_GROUPS, "Общий список")).forEach { group ->
                    val active = group.id == selected
                    if (group.id == ALL_GROUPS) HorizontalDivider()
                    DropdownMenuItem(
                        modifier = Modifier.padding(horizontal = 4.dp).clip(RoundedCornerShape(10.dp))
                            .semantics { this.selected = active },
                        text = {
                            Column {
                                Text(group.name, style = MaterialTheme.typography.bodyMedium,
                                    color = if (active) colors.primary else colors.onSurface)
                                if (group.gone) Text("Нет в таблице", style = MaterialTheme.typography.bodySmall)
                            }
                        },
                        trailingIcon = if (active) {
                            { Icon(Icons.Default.Check, contentDescription = null, Modifier.size(17.dp), tint = colors.primary) }
                        } else null,
                        onClick = {
                            open = false
                            if (!active) onPick(group.id)
                        },
                    )
                }
            }
        }
    }
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) {
        if (selected == ALL_GROUPS) {
            picker(Modifier.align(Alignment.CenterHorizontally).widthIn(max = 240.dp).fillMaxWidth())
        } else {
            HorizontalDivider(color = colors.outlineVariant)
            Row(Modifier.compareRules(colors.outlineVariant), verticalAlignment = Alignment.CenterVertically) {
                ComparisonLabel("Пара", Modifier.width(PAIR_COLUMN), compact = true)
                Row(
                    Modifier.weight(1f).semantics(mergeDescendants = true) { contentDescription = "Моя группа, $main" }
                        .padding(horizontal = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(5.dp, Alignment.CenterHorizontally),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.size(5.dp).background(colors.primary, androidx.compose.foundation.shape.CircleShape))
                    Text(main, style = MaterialTheme.typography.labelMedium, textAlign = TextAlign.Center)
                }
                picker(Modifier.weight(1f))
            }
        }
    }
}

@Composable
internal fun ComparisonDay(day: DayDto, data: ScheduleComparison, now: LocalDateTime, subjects: SubjectNames, onImage: ((DayDto, Int) -> Unit)?, compact: Boolean) {
    val date = LocalDate.parse(day.date)
    val today = now.toLocalDate()
    val leftBells = data.bells(day.date, 0)
    val rightBells = data.bells(day.date, 1)
    val current = if (date == today) currentLessonNumber(leftBells, today, now) else null
    val left = data.lessons(day.date, 0)
    val right = data.lessons(day.date, 1)
    val imageSlot = if (left.any { !it.isCancelled }) 0 else 1
    val rawDay = data.day(day.date, imageSlot)
    val share = if (onImage != null && rawDay != null && (if (imageSlot == 0) left else right).any { !it.isCancelled }) {
        { onImage(rawDay, imageSlot) }
    } else null
    val leftStatus = data.status(day.date, 0, now)
    val rightStatus = data.status(day.date, 1, now)
    val rows = comparisonRows(left, right)
    val leftAllDay = rows.isNotEmpty() && data.allDay(day.date, 0)
    val rightAllDay = rows.isNotEmpty() && data.allDay(day.date, 1)
    val colors = MaterialTheme.colorScheme
    val rowPadding = if (compact) 3.dp else 5.dp
    Surface(shape = RoundedCornerShape(16.dp), color = colors.surface) {
        Column(Modifier.fillMaxWidth()) {
            val title = if (compact) formatDayTitleShort(date, today) else formatDayTitle(date, today)
            DayHeader(title, date == today, date < today, onImage = share,
                imageGroup = "двух групп", compact = compact)
            val leftNote = leftStatus.takeUnless { leftAllDay }
            val rightNote = rightStatus.takeUnless { rightAllDay }
            if (leftNote != null || rightNote != null) {
                HorizontalDivider(color = colors.outlineVariant)
                if (rows.isEmpty() && leftNote == rightNote) {
                    ComparisonLabel(leftNote, Modifier.fillMaxWidth().background(colors.surfaceVariant), compact)
                } else {
                    Row(Modifier.compareRules(colors.outlineVariant)) {
                        Box(Modifier.width(PAIR_COLUMN))
                        ComparisonLabel(leftNote, Modifier.weight(1f).padding(horizontal = CELL_INSET), compact)
                        ComparisonLabel(rightNote, Modifier.weight(1f).padding(horizontal = CELL_INSET), compact)
                    }
                }
            }
            rows.forEachIndexed { index, row ->
                val key = row.number.toString()
                val leftTime = leftBells[key]
                val rightTime = rightBells[key]
                val split = row.left.isNotEmpty() && row.right.isNotEmpty() && leftTime != rightTime
                val time = if (row.left.isNotEmpty()) leftTime else rightTime
                val common = row.common.takeUnless { split }
                if (index == 0 || !leftAllDay && !rightAllDay) {
                    HorizontalDivider(color = colors.outlineVariant)
                } else {
                    Row(Modifier.fillMaxWidth()) {
                        HorizontalDivider(Modifier.width(PAIR_COLUMN), color = colors.outlineVariant)
                        if (leftAllDay) Box(Modifier.weight(1f))
                        else HorizontalDivider(Modifier.weight(1f), color = colors.outlineVariant)
                        if (rightAllDay) Box(Modifier.weight(1f))
                        else HorizontalDivider(Modifier.weight(1f), color = colors.outlineVariant)
                    }
                }
                Row(
                    Modifier.fillMaxWidth().heightIn(min = if (compact) 36.dp else 45.dp).background(
                        if (row.number == current && row.left.any { !it.isCancelled }) colors.primary.copy(alpha = 0.1f)
                        else colors.surface,
                    ).compareRules(colors.outlineVariant, splitGroups = common == null)
                        .padding(vertical = rowPadding),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(
                        Modifier.width(PAIR_COLUMN),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(key, style = MaterialTheme.typography.labelMedium,
                            modifier = Modifier.border(1.dp, colors.outlineVariant, RoundedCornerShape(5.dp))
                                .padding(horizontal = 5.dp))
                        if (!split) time?.firstOrNull()?.let { Text(it, style = MaterialTheme.typography.bodySmall,
                            color = lerp(colors.onSurfaceVariant, colors.onSurface, 0.22f)) }
                    }
                    if (common != null) {
                        ComparisonCell(listOf(common), subjects, Modifier.weight(1f), compact, date < today, time = leftTime, common = true)
                    } else {
                        ComparisonCell(row.left, subjects, Modifier.weight(1f), compact, date < today,
                            empty = leftStatus.takeIf { leftAllDay && index == 0 } ?: if (leftStatus == null) "—" else "",
                            time = leftTime, showTime = split)
                        ComparisonCell(row.right, subjects, Modifier.weight(1f), compact, date < today,
                            empty = rightStatus.takeIf { rightAllDay && index == 0 } ?: if (rightStatus == null) "—" else "",
                            time = rightTime, showTime = split)
                    }
                }
            }
        }
    }
}

private fun Modifier.compareRules(color: Color, splitGroups: Boolean = true) = drawBehind {
    val pairEdge = PAIR_COLUMN.toPx()
    val center = (size.width + pairEdge) / 2f
    drawLine(color, Offset(pairEdge, 0f), Offset(pairEdge, size.height))
    if (splitGroups) drawLine(color, Offset(center, 0f), Offset(center, size.height))
}

@Composable
private fun ComparisonLabel(
    text: String?, modifier: Modifier, compact: Boolean = false,
) {
    val colors = MaterialTheme.colorScheme
    Text(text.orEmpty(), modifier.padding(horizontal = 4.dp,
        vertical = if (compact) 1.dp else 3.dp),
        color = lerp(colors.onSurfaceVariant, colors.onSurface, 0.22f),
        style = MaterialTheme.typography.bodySmall.copy(letterSpacing = 0.sp), textAlign = TextAlign.Center)
}

@Composable
private fun ComparisonCell(
    lessons: List<LessonDto>, subjects: SubjectNames, modifier: Modifier, compact: Boolean, past: Boolean,
    time: List<String>?, showTime: Boolean = false, common: Boolean = false, empty: String = "",
) {
    val titleStyle = MaterialTheme.typography.bodyMedium.copy(letterSpacing = 0.sp)
    Column(modifier.padding(horizontal = CELL_INSET),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(if (compact) 1.dp else 3.dp)) {
        if (empty.isNotEmpty() && lessons.isEmpty()) ComparisonLabel(empty, Modifier.fillMaxWidth(), compact)
        if (showTime && !time.isNullOrEmpty()) ComparisonLabel(time.joinToString("–"), Modifier.fillMaxWidth(), compact)
        lessons.forEach { lesson ->
            Text(withoutCredit(subjects.text(lesson)), Modifier.fillMaxWidth(),
                style = titleStyle,
                fontWeight = FontWeight.Medium,
                textAlign = TextAlign.Center,
                textDecoration = if (lesson.isCancelled) TextDecoration.LineThrough else null)
            val details = comparisonDetails(lesson, common)
            if (details.isNotEmpty()) ComparisonLabel(details, Modifier.fillMaxWidth(), compact)
            AnthemMark(lesson, time?.firstOrNull())
            lesson.note?.let { ComparisonLabel(it, Modifier.fillMaxWidth(), compact) }
            lesson.url?.let { OnlineLink(it, muted = past, narrow = true, compact = compact) }
        }
    }
}
