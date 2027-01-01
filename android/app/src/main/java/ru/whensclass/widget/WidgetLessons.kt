package ru.whensclass.widget

import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceModifier
import androidx.glance.action.clickable
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextDecoration
import androidx.glance.text.TextStyle
import java.time.LocalDate
import java.time.LocalDateTime
import ru.whensclass.data.LessonDto
import ru.whensclass.data.isKnownWebinar

@Composable
internal fun Lessons(
    lessons: List<LessonDto>,
    bells: Map<String, List<String>>,
    day: LocalDate,
    now: LocalDateTime,
    fit: Fit,
    colors: Palette,
    modifier: GlanceModifier = GlanceModifier.fillMaxWidth(),
    /** Занято над парами сверх шапки (сводка дня). */
    reserved: Dp = 0.dp,
    /** Как показывать названия предметов: короткие или свои. */
    subjects: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
) {
    if (lessons.isEmpty()) {
        // Подстраховка: без строк виджет остался бы одной шапкой.
        MissingHint("Пар нет", colors)
        return
    }
    val current = currentLessonNumber(bells, day, now)
    // Используем обычный список, поскольку ленивый может перестать отображаться после выгрузки приложения.
    // На TECNO LF7n шаг пары 44,3 dp, высота до первой пары 47,7 dp. Округляем вверх, чтобы избежать обрезки.
    // Как в WeekFit.kt, масштабируем только текст. При масштабе 2,0 размеры составляют примерно 76 и 85 dp.
    val scale = fontScale()
    val rowHeight = rowHeight(fit, scale)
    // Место под шапкой; строки «прошло/ещё N» вычитаются ниже, отдельно.
    val free = freeHeight(LocalSize.current.height, reserved, fit, scale)
    // Сначала оцениваем число видимых пар, затем уточняем его с учётом строк «прошло» и «ещё».
    val lineHeight = 17.dp * fontScale()

    // Показываем целые строки и оставляем хотя бы одну пару даже в низком виджете.
    fun room(reserved: Dp): Int {
        val left = free - reserved
        return (left / rowHeight).toInt().coerceAtLeast(1).coerceAtMost(lessons.size)
    }

    // В контейнере Glance помещается не более десяти элементов, включая подписи.
    var fits = room(0.dp).coerceAtMost(MAX_CHILDREN)
    var start = windowStart(lessons, bells, day, fits, now)
    val labels = (if (start > 0) 1 else 0) + (if (start + fits < lessons.size) 1 else 0)
    if (labels > 0) {
        // Подписи занимают места в контейнере наравне с парами, а их всего десять.
        fits = room(lineHeight * labels).coerceAtMost(MAX_CHILDREN - labels)
        start = windowStart(lessons, bells, day, fits, now)
    }

    val window = windowRange(lessons, start, fits)
    val shown = lessons.subList(window.first, window.last + 1)
    val (passedAll, aheadAll) = hiddenNumbers(lessons, window)
    // При нехватке места оставляем пару и скрываем подписи, чтобы они не обрезались.
    val crowded = free - rowHeight * shown.size - lineHeight * labels < 0.dp
    val passed = if (crowded) 0 else passedAll
    val ahead = if (crowded) 0 else aheadAll

    Column(modifier = modifier) {
        // Число прошедших пар показываем над списком.
        if (passed > 0) HiddenLine(passedPairs(passed), day, colors)
        shown.forEach { lesson ->
            // Объединяем занятие с отступом, чтобы они занимали одно место в контейнере Glance.
            Column(modifier = GlanceModifier.fillMaxWidth()) {
                // Отменённая пара в своё время — не «идёт сейчас».
                LessonRow(lesson, day, bells, isNow = lesson.number == current && !lesson.isCancelled, fit, colors, subjects)
                Spacer(GlanceModifier.height(if (fit.dense) 3.dp else 4.dp))
            }
        }
        if (ahead > 0) HiddenLine(morePairs(ahead), day, colors)
    }
}

/** Строка о парах, которые в виджет не поместились. Нажатие открывает день. */
@Composable
private fun HiddenLine(text: String, day: LocalDate, colors: Palette) {
    val context = LocalContext.current
    Text(
        text,
        maxLines = 1,
        style = TextStyle(fontSize = 11.sp, color = colors.textDim),
        modifier = GlanceModifier
            .fillMaxWidth()
            .padding(start = 4.dp)
            .clickable(actionStartActivity(openDay(context, day))),
    )
}


@Composable
private fun LessonRow(
    lesson: LessonDto,
    day: LocalDate,
    bells: Map<String, List<String>>,
    isNow: Boolean,
    fit: Fit,
    colors: Palette,
    subjects: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
) {
    Row(
        modifier = GlanceModifier
            .fillMaxWidth()
            .background(if (isNow) colors.nowSurface else colors.surface)
            .cornerRadius(14.dp)
            .padding(horizontal = 8.dp, vertical = if (fit.dense) 3.dp else 4.dp),
        verticalAlignment = Alignment.Top,
    ) {
        // Ширина — на «09:00–10:30» одной строкой; на узком виджете только начало.
        Column(modifier = GlanceModifier.width((if (fit.narrow) 48.dp else 72.dp) * fit.scale)) {
            // У текущей пары номер уступает место «идёт сейчас» в той же строке: высота не меняется.
            Text(
                when {
                    isNow && fit.narrow -> "сейчас"
                    isNow -> "идёт сейчас"
                    else -> "${lesson.number} пара"
                },
                maxLines = 1,
                style = TextStyle(
                    fontSize = 10.sp,
                    fontWeight = if (isNow) FontWeight.Medium else FontWeight.Normal,
                    color = if (isNow) colors.accent else colors.textDim,
                ),
            )
            val time = if (fit.narrow) {
                lessonStart(bells, lesson.number)
            } else {
                lessonTime(bells, lesson.number)
            }
            // Начало — жирнее и крупнее, конец мельче, как на экране; одной строкой: высота пары не меняется.
            time?.let { time ->
                val start = time.substringBefore('–')
                val end = time.substringAfter('–', "")
                Row(verticalAlignment = Alignment.Bottom) {
                    Text(
                        start,
                        maxLines = 1,
                        style = TextStyle(fontSize = 13.sp, fontWeight = FontWeight.Bold, color = if (isNow) colors.accent else colors.text),
                    )
                    if (end.isNotEmpty()) {
                        Text(
                            "–$end",
                            maxLines = 1,
                            style = TextStyle(fontSize = 10.sp, color = colors.textDim),
                        )
                    }
                }
            }
        }
        Spacer(GlanceModifier.width(6.dp))
        Column(modifier = GlanceModifier.defaultWeight()) {
            Text(
                subjects.text(lesson),
                maxLines = 1,
                style = TextStyle(
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = colors.text,
                    textDecoration = if (lesson.isCancelled) TextDecoration.LineThrough else null,
                ),
            )
            Details(lesson, day, colors)
        }
    }
}

@Composable
private fun Details(lesson: LessonDto, day: LocalDate, colors: Palette) {
    // Тип, место и преподаватель — одной строкой, чтобы в виджет помещались хотя бы две пары.
    val parts = buildList {
        if (lesson.isCancelled) add(lesson.note?.let { "отменена — $it" } ?: "отменена")
        // Замена — первым словом, как «Вместо: …» на экране; место раньше типа: строка обрезается справа.
        if (lesson.replaces != null && !lesson.isCancelled) add("замена")
        add(if (lesson.isOnline) onlineLabel(lesson) else roomLabel(lesson.room) ?: "место не указано")
        kindName(lesson.kind)?.let { add(it) }
        // В расписании преподавателя вместо его имени — группы.
        (lesson.groups ?: lesson.teachers.firstOrNull()?.let(::surnameOnly))?.let { add(it) }
    }
    if (parts.isEmpty()) return

    val line = GlanceModifier.fillMaxWidth()
    val context = LocalContext.current
    // Для незнакомого домена открываем экран пары, чтобы показать адрес перед копированием.
    val foreign = lesson.url?.let { !isKnownWebinar(it) } == true
    Text(
        // Ставим значок первым, чтобы длинная фамилия не вытеснила его за край строки.
        when {
            foreign -> "⚠ чужая ссылка · " + parts.joinToString(" · ")
            lesson.url != null -> "⧉  " + parts.joinToString(" · ")
            else -> parts.joinToString(" · ")
        },
        maxLines = 1,
        style = TextStyle(
            fontSize = 11.sp,
            fontWeight = FontWeight.Medium,
            color = when {
                lesson.isCancelled || foreign -> colors.error
                // Место пары — кабинет или «онлайн» — одним цветом, как на экране.
                else -> colors.accent
            },
        ),
        modifier = when {
            foreign -> line.clickable(actionStartActivity(openDay(context, day)))
            lesson.url != null ->
                line.clickable(actionStartActivity(CopyLinkActivity.intent(context, lesson.url)))
            else -> line
        },
    )
}

private fun rowHeight(fit: Fit, scale: Float): Dp = if (fit.dense) (13 + 28 * scale).dp else (14 + 31 * scale).dp

private fun freeHeight(height: Dp, reserved: Dp, fit: Fit, scale: Float): Dp =
    height - reserved - if (fit.dense) (12 + 30 * scale).dp else (15 + 35 * scale).dp

/** Сколько целых пар войдёт в виджет высотой [height], если над ними занято [reserved]. */
internal fun pairsRoom(height: Dp, reserved: Dp, fit: Fit): Int =
    (freeHeight(height, reserved, fit, fit.scale) / rowHeight(fit, fit.scale)).toInt()

/**
 * При подсчёте видимых пар резервируем место под строки «прошло N» и «ещё N» ([Lessons]).
 * Оставляем как минимум одну пару.
 */
internal fun pairsShown(height: Dp, reserved: Dp, fit: Fit, count: Int): Int {
    val room = pairsRoom(height, reserved, fit)
    if (count <= room) return room
    val line = 17.dp * fit.scale
    val one = pairsRoom(height, reserved + line, fit)
    val shown = if (count - one < 2) one else pairsRoom(height, reserved + line * 2, fit)
    return shown.coerceAtLeast(1)
}
