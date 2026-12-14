package ru.whensclass.ui

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import androidx.compose.material3.ColorScheme
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.toArgb
import androidx.core.content.FileProvider
import java.io.File
import java.io.IOException
import java.time.LocalDate
import java.time.LocalDateTime
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import ru.whensclass.data.DayDto
import ru.whensclass.data.HttpFailure
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.SubjectNames
import ru.whensclass.widget.formatDayTitle
import ru.whensclass.data.withoutCredit

/** Своя группа первой; если своих пар нет, берём первую выбранную с парами. */
internal fun dayShareSlot(schedule: ScheduleDto, day: DayDto): Int? {
    if (schedule.isTeacher) return null
    val slots = if (schedule.groupIds.isEmpty()) 0..0 else schedule.groupIds.indices
    return slots.firstOrNull { slot ->
        (schedule.groupIds.isEmpty() || schedule.groupIds[slot] != null) && day.lessons.any {
            !it.isCancelled && (slot in it.slots || (slot == 0 && it.slots.isEmpty()))
        }
    }
}

/**
 * Отправить картинку дня в чат: системное «Поделиться» с файлом кадра и подписью дня.
 *
 * Файл лежит в кэше приложения, наружу отдаётся через FileProvider: путь другому приложению не
 * передать (res/xml/file_paths.xml).
 */
internal fun shareDayImage(context: Context, file: java.io.File, text: String? = null) {
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
    val send = Intent(Intent.ACTION_SEND)
        .setType("image/png")
        .putExtra(Intent.EXTRA_STREAM, uri)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    if (!text.isNullOrBlank()) send.putExtra(Intent.EXTRA_TEXT, text)
    context.startActivity(Intent.createChooser(send, "Картинка дня"))
}

/**
 * Подпись к картинке: первой строкой — во сколько начинаются и кончаются пары по звонкам дня,
 * дальше только пары со ссылкой. Диктор чата читает это, не разглядывая картинку.
 */
internal fun dayShareText(day: DayDto, bells: Map<String, List<String>>, slot: Int = 0): String? {
    val own = day.lessons.filter { !it.isCancelled && (slot in it.slots || (slot == 0 && it.slots.isEmpty())) }
    if (own.isEmpty()) return null
    val lines = mutableListOf<String>()
    val from = bells[own.minOf { it.number }.toString()]?.getOrNull(0)?.takeIf { it.isNotBlank() }
    val to = bells[own.maxOf { it.number }.toString()]?.getOrNull(1)?.takeIf { it.isNotBlank() }
    if (from != null && to != null) lines += "Пары с $from до $to"
    own.filter { !it.url.isNullOrBlank() }
        // Одна ссылка на один номер может повторяться у нескольких подгрупп.
        .distinctBy { it.number to it.url }
        .sortedBy { it.number }
        .forEach {
            // Название — как на картинке: короткое из словаря службы, без него полное.
            val subject = it.shortSubject?.replaceFirstChar { first -> first.uppercase() } ?: it.subject
            lines += "${it.number} Пара: $subject, ${it.url}"
        }
    return lines.takeIf { it.isNotEmpty() }?.joinToString("\n")
}

/** Кадр сравнения строится из того же снимка, который открыт на экране. */
internal suspend fun saveComparisonImage(
    context: Context,
    data: ScheduleComparison,
    day: DayDto,
    now: LocalDateTime,
    subjects: SubjectNames,
    colors: ColorScheme,
): File = withContext(Dispatchers.IO) {
    val width = 900
    val pair = 100
    val half = (width - pair) / 2
    val base = colors.background.compositeOver(glassBase(colors.isDark))
    val paper = colors.surface.compositeOver(base).toArgb()
    val labels = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = colors.onSurface.toArgb(); textSize = 31f }
    val muted = TextPaint(labels).apply { color = colors.onSurfaceVariant.toArgb(); textSize = 25f }
    val heading = TextPaint(labels).apply { typeface = Typeface.DEFAULT_BOLD; textSize = 38f }
    val line = Paint().apply { color = colors.outlineVariant.toArgb(); strokeWidth = 2f }

    fun text(value: String, paint: TextPaint, span: Int): StaticLayout =
        StaticLayout.Builder.obtain(value, 0, value.length, paint, span - 24)
            .setAlignment(Layout.Alignment.ALIGN_CENTER).setIncludePad(false).build()

    fun Canvas.cell(layout: StaticLayout, x: Int, y: Int, w: Int, h: Int) {
        save()
        translate((x + 12).toFloat(), y + (h - layout.height) / 2f)
        layout.draw(this)
        restore()
    }

    val date = day.date
    val title = text(formatDayTitle(LocalDate.parse(date), now.toLocalDate()).replaceFirstChar { it.uppercase() }, heading, width)
    val header = listOf(text("Пара", muted, pair), text(data.own.groupName, labels, half), text(data.group.name, labels, half))
    val rows = comparisonRows(data.lessons(date, 0), data.lessons(date, 1))
    val statuses = (0..1).map { data.status(date, it, now) }
    val allDay = (0..1).map { rows.isNotEmpty() && data.allDay(date, it) }
    val notes = statuses.mapIndexed { slot, status -> status.takeUnless { allDay[slot] } }
    val headerHeight = header.maxOf { it.height } + 32
    val titleHeight = title.height + 38
    val noteHeight = if (notes.all { it == null }) 0 else notes.maxOf { text(it.orEmpty(), muted, half).height } + 24
    val leftBells = data.bells(date, 0)
    val rightBells = data.bells(date, 1)

    val pictures = rows.map { row ->
        val number = row.number.toString()
        val a = leftBells[number]
        val b = rightBells[number]
        val split = row.left.isNotEmpty() && row.right.isNotEmpty() && a != b
        val at = (if (row.left.isNotEmpty()) a else b)?.firstOrNull()
        val time = text(if (split || at == null) number else "$number\n$at", muted, pair)
        fun lessonText(entries: List<LessonDto>, bells: List<String>?, shared: Boolean = false): String {
            return (listOfNotNull(bells?.joinToString("–")) + entries.map { lesson ->
                listOf(withoutCredit(subjects.text(lesson)), comparisonDetails(lesson, shared))
                    .filter { it.isNotBlank() }.joinToString("\n")
            }).joinToString("\n")
        }
        val common = row.common.takeUnless { split }
        val cells = if (common != null) listOf(text(lessonText(listOf(common), null, shared = true), labels, 2 * half))
        else listOf(
            text(lessonText(row.left, a.takeIf { split }).ifEmpty { if (statuses[0] == null) "—" else "" }, labels, half),
            text(lessonText(row.right, b.takeIf { split }).ifEmpty { if (statuses[1] == null) "—" else "" }, labels, half),
        )
        (listOf(time) + cells)
    }
    val rowHeights = pictures.map { row -> row.maxOf { it.height } + 30 }
    val totalRows = rowHeights.sum()
    val bitmap = Bitmap.createBitmap(width, titleHeight + headerHeight + noteHeight + totalRows + 12, Bitmap.Config.ARGB_8888)
    try {
        val canvas = Canvas(bitmap)
        canvas.drawColor(paper)
        canvas.cell(title, 0, 0, width, titleHeight)
        fun horizontal(y: Int, start: Int = 0, end: Int = width) =
            canvas.drawLine(start.toFloat(), y.toFloat(), end.toFloat(), y.toFloat(), line)
        fun vertical(x: Int, top: Int, height: Int) =
            canvas.drawLine(x.toFloat(), top.toFloat(), x.toFloat(), (top + height).toFloat(), line)
        horizontal(titleHeight)
        header.forEachIndexed { index, layout ->
            canvas.cell(layout, if (index == 0) 0 else pair + (index - 1) * half,
                titleHeight, if (index == 0) pair else half, headerHeight)
        }
        vertical(pair, titleHeight, headerHeight)
        vertical(pair + half, titleHeight, headerHeight)
        var top = titleHeight + headerHeight
        if (noteHeight > 0) {
            horizontal(top)
            notes.forEachIndexed { slot, note ->
                canvas.cell(text(note.orEmpty(), muted, half), pair + slot * half, top, half, noteHeight)
            }
            top += noteHeight
        }
        horizontal(top)
        allDay.forEachIndexed { slot, active ->
            if (active) canvas.cell(text(statuses[slot].orEmpty(), muted, half), pair + slot * half, top, half, totalRows)
        }
        pictures.forEachIndexed { index, row ->
            val h = rowHeights[index]
            canvas.cell(row[0], 0, top, pair, h)
            canvas.cell(row[1], pair, top, if (row.size == 2) 2 * half else half, h)
            if (row.size == 3) {
                canvas.cell(row[2], pair + half, top, half, h)
                vertical(pair + half, top, h)
            }
            vertical(pair, top, h)
            top += h
            horizontal(top, 0, pair)
            allDay.forEachIndexed { slot, active ->
                if (!active) horizontal(top, pair + slot * half, pair + (slot + 1) * half)
            }
        }
        horizontal(top)
        val dir = File(context.cacheDir, "day-image").apply { mkdirs() }
        File.createTempFile("comparison-$date-", ".png", dir).apply {
            outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        }
    } finally {
        bitmap.recycle()
    }
}

/** Почему картинка не пришла — словами, а не кодом ответа. */
internal fun dayImageError(error: Throwable): String = when {
    error is HttpFailure && error.code == 404 -> "Картинка за этот день недоступна"
    error is HttpFailure -> "Сервер не смог собрать картинку. Попробуйте позже"
    error is IOException -> "Картинка не пришла: проверьте связь"
    else -> "Картинка не собралась. Попробуйте ещё раз"
}
