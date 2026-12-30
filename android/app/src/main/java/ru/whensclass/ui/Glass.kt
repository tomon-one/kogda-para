package ru.whensclass.ui

import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.getValue
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlin.math.ceil

// Стекло: размытый фон под полоской дней и шапкой.

/**
 * Матовое стекло под полоской дней. Рисует его сам список поверх себя, в прямоугольнике полоски
 * ([window]): лист со светом того же места экрана (стекло не отделяется от фона и закрывает чёткие
 * строки) и свою копию, размытую. Копию, нарисованную полоской из чужого слоя, Android при листании
 * не обновлял: застывал первый кадр.
 */
internal class GlassSource(
    val blur: androidx.compose.ui.graphics.layer.GraphicsLayer,
    val dark: Boolean,
    val screen: androidx.compose.ui.geometry.Size,
    /** Низ вкладок на экране: от верха экрана до него — тоже стекло; null — только полоска. */
    val head: androidx.compose.runtime.State<Float>?,
    val amount: State<Float>,
    /** Читается при отрисовке: список перерисовывает стекло на каждом шаге листания. */
    val moved: () -> Unit,
) {
    /** Где список на экране. */
    var origin = androidx.compose.ui.geometry.Offset.Zero

    var flip = false

    /** Где полоска на экране; null — ещё не разложена. */
    var window by mutableStateOf<androidx.compose.ui.geometry.Rect?>(null)
}

internal fun Modifier.glassSource(source: GlassSource, clearTop: () -> Float): Modifier =
    onGloballyPositioned { source.origin = it.positionInRoot() }
        .drawWithContent {
            val strip = source.window?.translate(-source.origin)
            val amount = source.amount.value
            if (strip == null || amount == 0f) {
                clipRect(top = clearTop()) { this@drawWithContent.drawContent() }
                return@drawWithContent
            }
            source.moved()
            if ((source.head?.value ?: 0f) > 0f) {
                // Под неделей может быть ещё строка выбора групп. Размываем до нижней
                // границы всей закреплённой области. Чёткий список — только
                // ниже: здесь размытая копия, а сквозь неё свет за экраном; закрывать список листом
                // на всю шапку стоило рывка на каждом кадре.
                val window = androidx.compose.ui.geometry.Rect(0f, -source.origin.y, size.width, maxOf(strip.bottom, clearTop()))
                clipRect(top = window.bottom) { this@drawWithContent.drawContent() }
                // Под шапкой плашки и подписи: список там смазан сильнее и проступает слабее, иначе
                // текст поверх плохо читается.
                drawBlurred(source, window, 18.dp.toPx(), 0.45f * amount)
                return@drawWithContent
            }
            clipRect(top = clearTop()) { this@drawWithContent.drawContent() }
            val outline = androidx.compose.ui.graphics.Path().apply {
                addRoundRect(androidx.compose.ui.geometry.RoundRect(strip, androidx.compose.ui.geometry.CornerRadius(14.dp.toPx())))
            }
            clipPath(outline) {
                drawRect(glassBase(source.dark), strip.topLeft, strip.size, alpha = amount)
                drawRect(glowTopBrush(source.dark, source.screen, source.origin), strip.topLeft, strip.size, alpha = amount)
                this@drawWithContent.drawBlurred(source, strip, 10.dp.toPx(), amount)
            }
        }

/** Размытая копия списка в [window]. До Android 12 размытия нет — тогда ничего. */
private fun androidx.compose.ui.graphics.drawscope.ContentDrawScope.drawBlurred(
    source: GlassSource,
    window: androidx.compose.ui.geometry.Rect,
    radius: Float,
    alpha: Float,
) {
    if (android.os.Build.VERSION.SDK_INT < 31 || window.isEmpty) return
    // Радиус каждый раз чуть другой: иначе Android считает размытый слой прежним и при листании
    // показывает старую картинку.
    source.flip = !source.flip
    // Уменьшаем копию до небольшого радиуса размытия. На экране радиус остаётся прежним.
    // Масштаб не должен меняться вместе с высотой шапки при переходе между вкладками.
    val k = minOf(0.25f, 3.6f / radius)
    val width = ceil(window.width * k).toInt()
    val height = ceil(window.height * k).toInt()
    val r = radius * k + if (source.flip) 0.01f else 0f
    source.blur.alpha = alpha
    // Размытие растекается за края слоя: без обрезки под полоской оставалась бы мутная полоса шириной в радиус.
    source.blur.clip = true
    source.blur.renderEffect = androidx.compose.ui.graphics.BlurEffect(r, r, androidx.compose.ui.graphics.TileMode.Clamp)
    source.blur.record(size = androidx.compose.ui.unit.IntSize(width, height)) {
        scale(k, androidx.compose.ui.geometry.Offset.Zero) {
            translate(-window.left, -window.top) { this@drawBlurred.drawContent() }
        }
    }
    clipRect(window.left, window.top, window.right, window.bottom) {
        translate(window.left, window.top) {
            scale(1f / k, androidx.compose.ui.geometry.Offset.Zero) { drawLayer(source.blur) }
        }
    }
}
