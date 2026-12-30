package ru.whensclass.ui

import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import android.provider.Settings as SystemSettings
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.withFrameMillis
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.LineBreak
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.style.Hyphens
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import ru.whensclass.data.LessonDto
import ru.whensclass.data.hasCredit
import ru.whensclass.data.withoutCredit
import ru.whensclass.widget.kindName
import ru.whensclass.widget.onlineLabel
import ru.whensclass.widget.roomLabel
import ru.whensclass.widget.lessonTime
import ru.whensclass.widget.shortenName

internal val LocalShowAnthem = compositionLocalOf { false }

// Номера главного корпуса в расписании. Кабинеты 55 и 55/… относятся ко второму входу.
private val mainRoom = Regex("""(\d{3}|(?!55)\d{2})(/\d)?[А-Яа-яA-Za-z]?""")

internal fun possibleAnthem(lesson: LessonDto, start: String?): Boolean =
    lesson.number == 1 && start == "08:20" && !lesson.isOnline && !lesson.isCancelled &&
        mainRoom.matches(lesson.room.orEmpty().trim())

@Composable
internal fun AnthemMark(lesson: LessonDto, start: String?) {
    if (LocalShowAnthem.current && possibleAnthem(lesson, start)) {
        Text(
            "Возможен гимн",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.online,
        )
    }
}

/**
 * Ширина колонки времени: номер и начало пары; одна и со значками групп под ними: три номера в ряд
 * и «/1» влезают, длинное чужое название ужимается многоточием — название пары начинается в одном
 * месте.
 */
private val TIME_COLUMN = 72.dp

/** Уже этого (ширина экрана в dp, делённая на шрифт) — время над названием, а не сбоку. */
private const val STACK_BELOW_DP = 340

/** Уже этого (ширина экрана в dp) компактный вид включается сам, без настройки. */
private const val COMPACT_BELOW_DP = 360f

/**
 * Компактный вид: выбор человека сильнее ширины, а пока выбора нет, решает она — экран уже
 * [COMPACT_BELOW_DP] теснее всегда (как на сайте: `compactOn`).
 */
internal fun compactView(choice: Boolean?, widthDp: Float): Boolean =
    choice ?: (widthDp < COMPACT_BELOW_DP)

@Composable
internal fun scaledWidth(): Float = with(LocalDensity.current) {
    LocalWindowInfo.current.containerSize.width.toDp().value / fontScale.coerceAtLeast(1f)
}

@Composable
internal fun compactView(choice: Boolean?): Boolean = compactView(choice, scaledWidth())

/**
 * Строка пары. Колонка времени одной ширины на все строки, чтобы взгляд находил начало следующей; в
 * тесноте время уходит строкой над названием.
 */
@Composable
internal fun LessonRow(
    lesson: LessonDto,
    bells: Map<String, List<String>>,
    isNow: Boolean,
    past: Boolean = false,
    /** Выбранные группы: значки под временем ([GroupMarks]); пусто — их нет. */
    groups: List<String> = emptyList(),
    /** «Пары только у …» уже сказано под датой — у пары не повторять. */
    saidAbove: Boolean = false,
    /** Название предмета как его показывать: короткое от службы или своё. */
    subject: String = lesson.subject,
    foreign: Boolean,
    compact: Boolean,
) {
    val main = if (past || foreign) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface
    // Колонка растёт со шрифтом: время в sp, колонка в dp.
    val scale = LocalDensity.current.fontScale.coerceAtLeast(1f)
    val timeColumn = TIME_COLUMN * scale
    // Тесно (крупный шрифт или масштаб) — время строкой над названием: сбоку названию остаётся
    // мало, и длинные слова рвутся.
    val stacked = scaledWidth() < STACK_BELOW_DP
    // Пара — плитка внутри карточки дня: видно, где кончается одна и начинается другая.
    val background = Modifier
        .padding(start = 6.dp, end = 6.dp, bottom = if (compact) 3.dp else 4.dp)
        .fillMaxWidth()
        // Скруглённый фон без обрезки: обрезка по форме на каждом кадре утяжеляла листание, а
        // содержимое за край плитки не выходит.
        .background(
            when {
                isNow -> MaterialTheme.colorScheme.primary.copy(alpha = 0.07f)
                // В тёмной теме — белый 7 % поверх карточки, как на сайте: surfaceVariant от неё почти не отличим.
                foreign -> if (MaterialTheme.colorScheme.isDark)
                    Color.White.copy(alpha = 0.07f).compositeOver(MaterialTheme.colorScheme.surface)
                else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f)
                else -> LocalTile.current ?: MaterialTheme.colorScheme.tile
            },
            RoundedCornerShape(14.dp),
        )
    val hasCredit = lesson.hasCredit
    val content: @Composable () -> Unit = {
        Column {
            // Чья пара — первой строкой: сначала видно, что она не своя.
            if (foreign && !saidAbove) {
                Text(
                    onlyAt(lesson.slots, groups),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Text(
                if (hasCredit) withoutCredit(subject) else subject,
                // Перенос — по слогам с дефисом и по дефису в слове, а не посреди слова без знака.
                style = MaterialTheme.typography.bodyLarge.copy(
                    // Компактно — на пункт меньше: строк в карточке помещается больше.
                    fontSize = if (compact) 15.sp else MaterialTheme.typography.bodyLarge.fontSize,
                    hyphens = Hyphens.Auto,
                    lineBreak = LineBreak.Paragraph,
                ),
                fontWeight = FontWeight.SemiBold,
                color = main,
                textDecoration = if (lesson.isCancelled) TextDecoration.LineThrough else null,
            )

            Spacer(Modifier.height(if (compact) 2.dp else 4.dp))
            // Тип занятия и аудитория — то, ради чего сюда заглядывают: сразу под названием.
            val place: @Composable (Modifier) -> Unit = { placeModifier ->
                if (lesson.isOnline) {
                    Place(onlineLabel(lesson).replaceFirstChar { it.uppercase() }, muted = past || foreign, modifier = placeModifier)
                } else {
                    // Ни кабинета, ни ссылки — так и говорим: пустая строка читается как «не загрузилось».
                    val room = roomLabel(lesson.room)
                    Place(room ?: "Не указано", muted = room == null || past || foreign, modifier = placeModifier)
                }
            }

            // Подпись группы — вместо преподавателя: в своём расписании преподавателю важно, кому читается пара.
            val who = lesson.groups?.let(::listOf) ?: lesson.teachers.map(::shortenName)
            // Тип занятия — через точку после последней подписи: рядом с длинным местом он висел бы посреди его строк.
            val kind = if (hasCredit) "Зачёт" else kindName(lesson.kind)
            val kindColor = MaterialTheme.colorScheme.error
            val line = (who.ifEmpty { if (kind == null) emptyList() else listOf("") }).mapIndexed { index, name ->
                buildAnnotatedString {
                    append(name)
                    if (kind != null && index >= who.lastIndex) {
                        if (name.isNotEmpty()) append(" · ")
                        if (hasCredit) withStyle(SpanStyle(color = kindColor, fontWeight = FontWeight.SemiBold)) { append(kind) }
                        else append(kind)
                    }
                }
            }
            if (compact) {
                // Тесно: место и подпись — одной строкой, а не столбиком; длинная переносится по словам.
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                    itemVerticalAlignment = Alignment.CenterVertically,
                ) {
                    place(Modifier)
                    if (line.isNotEmpty()) {
                        Text(
                            buildAnnotatedString {
                                line.forEachIndexed { index, label ->
                                    if (index > 0) append(", ")
                                    append(label)
                                }
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) { place(Modifier.weight(1f, fill = false)) }
                line.forEach {
                    Text(
                        it,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            AnthemMark(lesson, bells["1"]?.firstOrNull())
            lesson.url?.let { OnlineLink(it, muted = past) }

            if (lesson.isCancelled) {
                Text(
                    lesson.note?.let { "Отменена — $it" } ?: "Отменена",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                    fontWeight = FontWeight.Medium,
                )
            } else {
                // У замены — «вместо: Математика»: без неё новая пара в том же часе выглядела бы ошибкой таблицы.
                lesson.note?.let {
                    Text(
                        it.replaceFirstChar { c -> c.uppercase() },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

        }
    }
    val timing: @Composable () -> Unit = {
        Text(
            "${lesson.number} пара",
            style = if (compact) MaterialTheme.typography.labelSmall.copy(fontSize = 9.sp)
            else MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
        )
        if (stacked || compact) {
            lessonTime(bells, lesson.number)?.let {
                Text(
                    it,
                    style = if (compact) MaterialTheme.typography.labelMedium
                        .copy(fontSize = 11.sp, lineHeight = 14.sp)
                    else MaterialTheme.typography.labelLarge,
                    fontWeight = if (isNow) FontWeight.Bold else FontWeight.Medium,
                    color = if (isNow) MaterialTheme.colorScheme.primary else main,
                    maxLines = 1,
                )
            }
        } else {
            val times = bells[lesson.number.toString()]
            // Начало крупно, конец под ним.
            times?.getOrNull(0)?.takeIf { it.isNotEmpty() }?.let { start ->
                Text(
                    start,
                    style = MaterialTheme.typography.titleMedium.copy(fontSize = 18.sp, lineHeight = 22.sp),
                    fontWeight = FontWeight.Bold,
                    color = if (isNow) MaterialTheme.colorScheme.primary else main,
                    maxLines = 1,
                )
                times.getOrNull(1)?.takeIf { it.isNotEmpty() }?.let { end ->
                    Text(
                        end,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                    )
                }
            }
        }
        if (isNow) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                NowDot()
                Spacer(Modifier.width(5.dp))
                Text(
                    "идёт",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
        }
        if (groups.isNotEmpty()) {
            val marks = if (stacked) Modifier else Modifier.padding(top = if (compact) 4.dp else 6.dp)
            GroupMarks(lesson.slots, groups, marks)
        }
    }
    if (stacked) {
        Column(modifier = background.padding(horizontal = if (compact) 8.dp else 16.dp, vertical = if (compact) 6.dp else 12.dp)) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(if (compact) 8.dp else 10.dp),
                verticalArrangement = Arrangement.spacedBy(if (compact) 2.dp else 4.dp),
                itemVerticalAlignment = Alignment.CenterVertically,
            ) {
                timing()
            }
            Spacer(Modifier.height(if (compact) 4.dp else 6.dp))
            content()
        }
    } else {
        Row(
            modifier = background
                .padding(horizontal = if (compact) 8.dp else 12.dp, vertical = if (compact) 6.dp else 10.dp),
            verticalAlignment = Alignment.Top,
        ) {
            Column(modifier = Modifier.width(timeColumn)) {
                timing()
            }

            Spacer(Modifier.width(if (compact) 8.dp else 10.dp))

            Box(modifier = Modifier.weight(1f)) { content() }
        }
    }
}

/** Место занятия — единственная выделенная пометка в строке. */
@Composable
private fun Place(text: String, modifier: Modifier = Modifier, muted: Boolean = false) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall,
        // Отсутствие места — не то, что нужно подсвечивать цветом.
        color = if (muted) MaterialTheme.colorScheme.onSurfaceVariant
        else MaterialTheme.colorScheme.primary,
        fontWeight = FontWeight.SemiBold,
        // Три строки: аудитория бывает и текстом — «Спортзал Б.Хмельницкого 2», «выездная, с
        // 15.00». Многоточие — чтобы обрыв не читался самостоятельным названием.
        maxLines = 3,
        overflow = TextOverflow.Ellipsis,
        modifier = modifier,
    )
}



/** Вдох и выдох точки «идёт сейчас», как на сайте (motion.css, pulse). */
private const val BREATH_MILLIS = 2400L

@Composable
private fun NowDot() {
    val context = LocalContext.current
    val still = remember {
        SystemSettings.Global.getFloat(context.contentResolver, SystemSettings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
    }
    val color = MaterialTheme.colorScheme.primary
    if (still || !LocalTabActive.current.value) {
        Box(Modifier.size(6.dp).background(color, CircleShape))
        return
    }
    // Около 15 кадров в секунду, а не 60: для дыхания хватает и бережёт батарею. Ждём кадра:
    // приложение свёрнуто — точка стоит.
    val breath = remember { mutableFloatStateOf(1f) }
    LaunchedEffect(Unit) {
        val start = withFrameMillis { it }
        while (true) {
            val t = withFrameMillis { it } - start
            breath.floatValue = ((kotlin.math.cos(t % BREATH_MILLIS / BREATH_MILLIS.toDouble() * 2 * Math.PI) + 1) / 2).toFloat()
            kotlinx.coroutines.delay(66)
        }
    }
    Box(
        Modifier
            .size(6.dp)
            // Значение читается при отрисовке слоя: дыхание не пересобирает строку.
            .graphicsLayer { alpha = 0.35f + 0.65f * breath.floatValue }
            .background(color, CircleShape),
    )
}
