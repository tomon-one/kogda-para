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
 * Список сам рисует размытую копию в области [window] поверх фона с тем же освещением.
 * Если передать слой полоске дней, Android может не обновлять его при прокрутке.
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
            val amount = source.amount.value
            val top = clearTop()
            clipRect(top = top) { this@drawWithContent.drawContent() }
            if (amount == 0f) return@drawWithContent
            source.moved()
            if (source.head != null) {
                // Размываем всю закреплённую область, включая строку выбора групп под неделей.
                // При смене вкладки шапка и список сдвигаются вместе, поэтому границу задаём в координатах списка.
                // Чёткие строки рисуем только ниже шапки, чтобы не перекрывать их дополнительным слоем.
                val window = androidx.compose.ui.geometry.Rect(0f, 0f, size.width, top)
                // Усиливаем размытие и уменьшаем непрозрачность списка для читаемости подписей в шапке.
                drawBlurred(source, window, 18.dp.toPx(), 0.45f * amount)
                return@drawWithContent
            }
            val strip = source.window?.translate(-source.origin) ?: return@drawWithContent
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
    // Небольшое изменение радиуса заставляет Android обновлять размытый слой при прокрутке.
    source.flip = !source.flip
    // Уменьшаем копию до небольшого радиуса размытия. На экране радиус остаётся прежним.
    // Масштаб не должен меняться вместе с высотой шапки при переходе между вкладками.
    val k = minOf(0.25f, 3.6f / radius)
    val width = ceil(window.width * k).toInt()
    val height = ceil(window.height * k).toInt()
    val r = radius * k + if (source.flip) 0.01f else 0f
    source.blur.alpha = alpha
    // Обрезаем размытие по границе слоя, чтобы оно не выходило за пределы полоски.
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
