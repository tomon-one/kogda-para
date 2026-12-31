package ru.whensclass.ui

import androidx.compose.material.icons.filled.Close
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.widget.Toast
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.foundation.text.modifiers.TextAutoSizeLayoutScope
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.Alignment
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.roundToInt


/**
 * Размеры кнопок — одни на всё приложение. Высота не зависит от надписи и крупного шрифта: надпись
 * в одну строку и мельчает ([FIT]). Кнопки в строке с текстом — одной ширины,
 * остальные во всю ширину карточки: смена надписи их не двигает.
 */
val BUTTON_HEIGHT = 44.dp


/**
 * Надпись, которой тесно, мельчает, а не рвётся на две строки. Нижний предел — 10 dp, не sp: sp
 * растут со шрифтом, и при шрифте 2,0 «Преподавателям» уходило в многоточие. Только с `maxLines =
 * 1`: с `softWrap = false` Compose не видит, что текст не влез.
 */
internal data object FIT : TextAutoSize {
    override fun TextAutoSizeLayoutScope.getFontSize(constraints: Constraints, text: AnnotatedString): TextUnit {
        // Большинство подписей помещается сразу. Для них достаточно одного замера.
        val full = performLayout(constraints, text, 14.sp)
        if (!full.hasVisualOverflow && full.lineCount == 1 && !full.isLineEllipsized(0)) return 14.sp
        val fit = TextAutoSize.StepBased(minFontSize = 10.dp.toSp(), maxFontSize = 14.sp, stepSize = 0.5.sp)
        return with(fit) { getFontSize(constraints, text) }
    }
}

/** Движение бегунка: пружина без подпрыгивания — сдвиг за ровное время читается как рывок. */
private val MOTION = spring<Float>(
    dampingRatio = Spring.DampingRatioNoBouncy,
    stiffness = Spring.StiffnessMediumLow,
)

@Composable
internal fun MinimalSwitch(checked: Boolean) {
    // Одна доля пути на всё: сдвиг и цвет считаются из неё в фазах разметки и отрисовки, без пересборки.
    val progress by animateFloatAsState(
        targetValue = if (checked) 1f else 0f,
        animationSpec = MOTION,
        label = "switch",
    )
    val trackOn = MaterialTheme.colorScheme.primary
    val trackOff = MaterialTheme.colorScheme.surfaceVariant
    // В тёмной теме и «Стекле» заливка дорожки почти совпадает с карточкой.
    val edge = MaterialTheme.colorScheme.outlineVariant
    // Кружок выключенного читается на любой карточке; включённого — цветом текста на primary.
    val thumbOn = MaterialTheme.colorScheme.onPrimary
    val thumbOff = MaterialTheme.colorScheme.onSurfaceVariant

    Box(
        modifier = Modifier
            .size(width = 42.dp, height = 24.dp)
            .drawBehind {
                // Включённый проступает поверх выключенного: у «Стекла» выключенный почти
                // прозрачный, и на полпути трек пустел.
                val corner = CornerRadius(8.dp.toPx())
                drawRoundRect(color = trackOff, cornerRadius = corner)
                drawRoundRect(color = trackOn, cornerRadius = corner, alpha = progress)
                // У включённого дорожку обводит сам primary, рамка ей не нужна.
                drawRoundRect(
                    color = edge,
                    cornerRadius = corner,
                    alpha = 1f - progress,
                    style = Stroke(width = 1.dp.toPx()),
                )
            }
            .padding(3.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        Box(
            modifier = Modifier
                .offset { IntOffset((18.dp.toPx() * progress).roundToInt(), 0) }
                .size(18.dp)
                .drawBehind {
                    drawRoundRect(
                        color = lerp(thumbOff, thumbOn, progress),
                        cornerRadius = CornerRadius(6.dp.toPx()),
                    )
                },
        )
    }
}

/** Выбор одного из нескольких — вместо круглой точки Material. */
@Composable
fun MinimalCheck(selected: Boolean, modifier: Modifier = Modifier) {
    val progress by animateFloatAsState(
        targetValue = if (selected) 1f else 0f,
        animationSpec = MOTION,
        label = "check",
    )
    val on = MaterialTheme.colorScheme.primary
    val off = MaterialTheme.colorScheme.onSurfaceVariant

    Box(
        modifier = modifier
            .size(20.dp)
            .drawBehind {
                val color = lerp(off, on, progress)
                drawRoundRect(
                    color = color,
                    cornerRadius = CornerRadius(6.dp.toPx()),
                    style = Stroke(width = 1.5.dp.toPx()),
                )
                if (progress > 0f) {
                    val side = 10.dp.toPx() * progress
                    drawRoundRect(
                        color = color,
                        topLeft = Offset((size.width - side) / 2, (size.height - side) / 2),
                        size = Size(side, side),
                        cornerRadius = CornerRadius(3.dp.toPx()),
                    )
                }
            },
    )
}

/** Выбор одного из нескольких одной строкой: столбик с галочками занимает полкарточки ради одной настройки. */
@Composable
fun <T> Segmented(
    options: List<Pair<String, T>>,
    selected: T,
    onPick: (T) -> Unit,
    modifier: Modifier = Modifier,
    separateTabs: Boolean = false,
) {
    val divider = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.4f)
    Row(
        modifier = modifier
            .fillMaxWidth()
            .height(BUTTON_HEIGHT)
            .background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(14.dp))
            .padding(3.dp)
            .selectableGroup(),
    ) {
        options.forEachIndexed { index, (label, value) ->
            val on = value == selected
            val source = remember { MutableInteractionSource() }
            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxHeight()
                    .drawBehind {
                        if (separateTabs && index > 0 && !on && options[index - 1].second != selected) {
                            val half = 8.dp.toPx()
                            val x = 0.5.dp.toPx()
                            drawLine(divider, Offset(x, center.y - half), Offset(x, center.y + half), 1.dp.toPx())
                        }
                    }
                    // Выбранное — плашкой цвета карточки с красной рамкой: на подложке с оттенком
                    // красный текст недотягивал до 4,5:1 (как на сайте).
                    .then(
                        if (on) Modifier
                            .background(MaterialTheme.colorScheme.surface, RoundedCornerShape(10.dp))
                            .border(1.dp, MaterialTheme.colorScheme.primary, RoundedCornerShape(10.dp))
                        else Modifier,
                    )
                    .tabHighlight(source, 10.dp)
                    .selectable(
                        selected = on, interactionSource = source, indication = null,
                        role = Role.RadioButton, onClick = { onPick(value) },
                    ),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    label,
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = if (on) FontWeight.SemiBold else FontWeight.Medium,
                    color = if (on) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    autoSize = FIT,
                    modifier = Modifier.padding(horizontal = 6.dp),
                )
            }
        }
    }
}

/**
 * Дно длинного списка: говорит, что дальше ничего нет, и сколько было. Под отфильтрованным списком
 * не показывать — там это середина.
 */
@Composable
fun ListEnd(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        textAlign = TextAlign.Center,
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 18.dp, bottom = 8.dp),
    )
}

/**
 * Пометка «нажатие уводит из приложения» (например, к разрешению на точное время): без неё строка
 * выглядит тумблером, который не двигается. Рисуем сами: набор значков Material ради одной картинки
 * — лишние полтора мегабайта в APK.
 */
@Composable
fun ExternalMark(color: Color, modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .size(16.dp)
            .drawBehind {
                val w = size.width
                val h = size.height
                val line = 1.5.dp.toPx()
                val cap = StrokeCap.Round
                val left = line / 2
                val bottom = h - line / 2
                val right = w * 0.66f
                val top = h * 0.34f
                // Угол не дорисовываем: в разрыв уходит стрелка.
                val gap = w * 0.20f
                drawLine(color, Offset(left, top), Offset(left, bottom), line, cap)
                drawLine(color, Offset(left, bottom), Offset(right, bottom), line, cap)
                drawLine(color, Offset(right, bottom), Offset(right, top + gap), line, cap)
                drawLine(color, Offset(left, top), Offset(right - gap, top), line, cap)

                val tipX = w - line / 2
                val tipY = line / 2
                drawLine(color, Offset(w * 0.40f, h * 0.60f), Offset(tipX, tipY), line, cap)
                drawLine(color, Offset(tipX, tipY), Offset(tipX - w * 0.32f, tipY), line, cap)
                drawLine(color, Offset(tipX, tipY), Offset(tipX, tipY + h * 0.32f), line, cap)
            },
    )
}

/** Кнопка действия — со своей площадкой: без неё текст кнопки неотличим от подписи рядом. */
@Composable
fun ActionButton(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    /** Отступ сверху — от строки над кнопкой; в одной строке с текстом не нужен. */
    top: Dp = 6.dp,
    /** Поля слева и справа: у кнопок в ряд и в строке — уже, чтобы влезло слово. */
    side: Dp = 14.dp,
    /** Что читать чтецу экрана вместо надписи: «Убрать ИСП-924/2», а не «Убрать». */
    spoken: String? = null,
) {
    // По центру: у кнопок одной ширины текст у левого края выглядит съехавшим.
    Box(
        modifier = modifier
            .padding(top = top)
            .clip(RoundedCornerShape(10.dp))
            .background(MaterialTheme.colorScheme.surfaceVariant)
            .then(if (spoken != null) Modifier.semantics { contentDescription = spoken } else Modifier)
            .clickable(enabled = enabled, onClick = onClick)
            .height(BUTTON_HEIGHT)
            .padding(horizontal = side),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            label,
            // Надпись чтецу — не нужна, когда есть полная (spoken).
            modifier = if (spoken != null) Modifier.clearAndSetSemantics {} else Modifier,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.Medium,
            textAlign = TextAlign.Center,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            autoSize = FIT,
            color = if (enabled) {
                MaterialTheme.colorScheme.primary
            } else {
                MaterialTheme.colorScheme.onSurfaceVariant
            },
        )
    }
}

/** Положить текст в буфер обмена и сказать об этом. С Android 13 система говорит сама, тост — для более старых. */
fun copyToClipboard(
    context: Context,
    label: String,
    text: String,
    toast: String = "Скопировано",
) {
    context.getSystemService(ClipboardManager::class.java)
        ?.setPrimaryClip(ClipData.newPlainText(label, text))
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
        Toast.makeText(context, toast, Toast.LENGTH_SHORT).show()
    }
}

/** Строка настройки с тумблером — нажимается целиком: сам тумблер 42×24 dp мал для пальца. */
@Composable
fun SwitchRow(
    label: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    hint: String? = null,
    verticalPadding: Dp = 12.dp,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .clip(RoundedCornerShape(10.dp))
            .toggleable(value = checked, onValueChange = onCheckedChange, role = Role.Switch)
            .padding(vertical = verticalPadding),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        // Длинная подпись переносится, а не налезает на тумблер. Пояснение внутри строки: отступы
        // не зависят от высоты подписи.
        Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
            Text(label, style = MaterialTheme.typography.bodyLarge)
            hint?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 2.dp),
                )
            }
        }
        MinimalSwitch(checked = checked)
    }
}

/** Крестик в поле поиска: стереть набранное одним нажатием (как у поиска на сайте). */
@androidx.compose.runtime.Composable
internal fun ClearSearch(query: String, onClear: () -> Unit) {
    if (query.isEmpty()) return
    androidx.compose.material3.IconButton(onClick = onClear) {
        androidx.compose.material3.Icon(
            androidx.compose.material.icons.Icons.Default.Close,
            contentDescription = "Очистить поиск",
        )
    }
}

/** Поле поиска списков: одно на все экраны, чтобы высота и скругление не расходились. */
@androidx.compose.runtime.Composable
internal fun SearchField(
    query: String,
    onChange: (String) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    prefilled: Boolean = false,
) {
    val shape = RoundedCornerShape(14.dp)
    val field = modifier.fillMaxWidth().padding(vertical = 8.dp)
    // Первое создание редактора и подключение к клавиатуре задерживают открытие списка.
    val restored = remember { query.isNotEmpty() && !prefilled }
    var editing by remember { mutableStateOf(false) }
    if (!restored && !editing && (query.isEmpty() || prefilled)) {
        val source = remember { MutableInteractionSource() }
        Row(
            field.border(1.dp, MaterialTheme.colorScheme.outline, shape)
                .tabHighlight(source, 14.dp)
                .clickable(source, indication = null, role = Role.Button) { editing = true }
                .heightIn(min = 56.dp).padding(start = 16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (query.isEmpty()) {
                Text(label, Modifier.padding(end = 16.dp), style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            } else {
                Text(
                    query, Modifier.weight(1f).semantics { contentDescription = "$label, $query" },
                    style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                ClearSearch(query) { onChange("") }
            }
        }
        return
    }

    val focus = remember { FocusRequester() }
    androidx.compose.material3.OutlinedTextField(
        value = query,
        onValueChange = onChange,
        placeholder = { Text(label) },
        trailingIcon = { ClearSearch(query) { onChange("") } },
        singleLine = true,
        shape = shape,
        modifier = field.focusRequester(focus).semantics { contentDescription = label },
    )
    if (editing) {
        val active = LocalTabActive.current
        LaunchedEffect(focus) { if (active.value) focus.requestFocus() }
    }
}

/** При раннем входе в аттестацию показываем текст без затрат на отрисовку кругового индикатора. */
@androidx.compose.runtime.Composable
internal fun Loading(label: String? = null) = Row(Modifier.fillMaxWidth().padding(32.dp), horizontalArrangement = Arrangement.Center) {
    if (label != null) Text(label)
    else if (LocalTabActive.current.value) androidx.compose.material3.CircularProgressIndicator()
}

/**
 * Касание здесь никуда не уходит: у «Стекла» список заходит под шапку, плашки и полоску дней, и
 * промах в щель нажимал кнопку пары под размытием.
 */
internal fun Modifier.holdTouches(): Modifier =
    pointerInput(Unit) { detectTapGestures { } }
