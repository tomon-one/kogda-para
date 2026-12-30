package ru.whensclass.ui

import androidx.compose.animation.core.AnimationVector4D
import androidx.compose.animation.core.TwoWayConverter
import androidx.compose.animation.core.animateValue
import androidx.compose.animation.core.Transition
import androidx.compose.animation.core.tween
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.luminance

/** Красный колледжа — из его же логотипа. */
private val BRAND = Color(0xFFD60403)
private val BRAND_LIGHT = Color(0xFFFF6B70)
private val BRAND_ON_LIGHT = Color(0xFFC20302)
internal const val APPEARANCE_MILLIS = 240
internal val LocalGlassAmount = compositionLocalOf<State<Float>?> { null }
internal val LocalTile = compositionLocalOf<Color?> { null }
internal val LocalDivider = compositionLocalOf<Color?> { null }

/** Зелёный «Открыть» у онлайн-пары: в схеме Material своего зелёного нет. */
internal val ColorScheme.online: Color
    get() = if (isDark) Color(0xFF4CC38A) else Color(0xFF086B35)

/** Плитка пары внутри карточки дня (--tile сайта). У «Стекла» — полупрозрачная, как карточка. */
internal val ColorScheme.tile: Color
    get() = when {
        background.alpha < 1f -> if (isDark) Color.White.copy(alpha = 0.06f) else Color.White.copy(alpha = 0.55f)
        isDark -> Color(0xFF1C1C1C)
        else -> Color(0xFFF4F5F7)
    }

@Composable
internal fun Transition<ColorScheme>.animatedScheme(): ColorScheme {
    val background by paletteColor { it.background }
    val surface by paletteColor { it.surface }
    val variant by paletteColor { it.surfaceVariant }
    val text by paletteColor { it.onSurface }
    val backgroundText by paletteColor { it.onBackground }
    val secondaryText by paletteColor { it.onSurfaceVariant }
    val accent by paletteColor { it.primary }
    val accentText by paletteColor { it.onPrimary }
    val outline by paletteColor { it.outlineVariant }
    val selection by paletteColor { it.secondaryContainer }
    val selectionText by paletteColor { it.onSecondaryContainer }
    val container by paletteColor { it.surfaceContainer }
    val containerLow by paletteColor { it.surfaceContainerLow }
    val containerLowest by paletteColor { it.surfaceContainerLowest }
    val containerHigh by paletteColor { it.surfaceContainerHigh }
    val containerHighest by paletteColor { it.surfaceContainerHighest }
    val error by paletteColor { it.error }
    val inverse by paletteColor { it.inverseSurface }
    val inverseText by paletteColor { it.inverseOnSurface }
    if (!isRunning && currentState === targetState) return targetState
    return targetState.copy(
        background = background, surface = surface, surfaceVariant = variant, onSurface = text,
        onBackground = backgroundText, onSurfaceVariant = secondaryText, primary = accent,
        onPrimary = accentText, outlineVariant = outline, secondaryContainer = selection,
        onSecondaryContainer = selectionText, surfaceContainer = container,
        surfaceContainerLow = containerLow, surfaceContainerLowest = containerLowest,
        surfaceContainerHigh = containerHigh, surfaceContainerHighest = containerHighest, error = error,
        inverseSurface = inverse, inverseOnSurface = inverseText,
    )
}

// Иначе белый оттенок стекла набирается раньше прозрачности и серые поверхности вспыхивают.
private val translucentColor = TwoWayConverter<Color, AnimationVector4D>(
    convertToVector = { color ->
        AnimationVector4D(color.red * color.alpha, color.green * color.alpha, color.blue * color.alpha, color.alpha)
    },
    convertFromVector = { value ->
        val alpha = value.v4.coerceIn(0f, 1f)
        if (alpha <= 0f) Color.Transparent
        else Color(
            (value.v1 / alpha).coerceIn(0f, 1f),
            (value.v2 / alpha).coerceIn(0f, 1f),
            (value.v3 / alpha).coerceIn(0f, 1f),
            alpha,
        )
    },
)

@Composable
internal fun Transition<ColorScheme>.paletteColor(color: (ColorScheme) -> Color) =
    animateValue(translucentColor, transitionSpec = { tween(APPEARANCE_MILLIS) }) { color(it) }

/**
 * Разделитель строк внутри карточки — цветом фона, будто щель. У «Стекла» фон прозрачный, и щель
 * пропала бы: там она тёмная.
 */
internal val ColorScheme.divider: Color
    get() = when {
        background.alpha == 1f -> background
        isDark -> Color.Black.copy(alpha = 0.55f)
        else -> Color.Black.copy(alpha = 0.06f)
    }

/** Тёмная схема в тон виджету: чистый чёрный не светится на OLED. */
internal val DarkScheme = darkColorScheme(
    background = Color(0xFF000000),
    onBackground = Color(0xFFF5F5F5),
    surface = Color(0xFF141414),
    onSurface = Color(0xFFF5F5F5),
    surfaceVariant = Color(0xFF1F1F1F),
    onSurfaceVariant = Color(0xFF9AA0A6),
    primary = BRAND_LIGHT,
    onPrimary = Color(0xFF000000),
    error = BRAND_LIGHT,
    // Остальное явно: по умолчанию у Material сиреневые выбранные кнопки, окна и дорожки
    // выключателей — чужой цвет в красно-серой теме.
    secondaryContainer = Color(0xFF3D2224),
    onSecondaryContainer = Color(0xFFF5F5F5),
    surfaceContainerLowest = Color(0xFF000000),
    surfaceContainerLow = Color(0xFF0E0E0E),
    surfaceContainer = Color(0xFF141414),
    surfaceContainerHigh = Color(0xFF1C1C1C),
    surfaceContainerHighest = Color(0xFF262626),
    outline = Color(0xFF5F6368),
    outlineVariant = Color(0xFF3A3A3A),
    // Плашка-сообщение: светлее карточек, иначе читается строкой карточки под ней.
    inverseSurface = Color(0xFF3A3A3A),
    inverseOnSurface = Color(0xFFF5F5F5),
)

/**
 * Светлая схема: серый лист, белые карточки — карточка отделена от фона. Серые нейтральные, без
 * синевы: холодный серый читается как грязь.
 */
internal val LightScheme = lightColorScheme(
    background = Color(0xFFF1F2F4),
    onBackground = Color(0xFF15171A),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF15171A),
    surfaceVariant = Color(0xFFE7E8EA),
    onSurfaceVariant = Color(0xFF5E6266),
    // Чуть темнее красного логотипа: на плашках с его оттенком текст держит 4,5:1 (как на сайте).
    primary = BRAND_ON_LIGHT,
    onPrimary = Color(0xFFFFFFFF),
    error = BRAND_ON_LIGHT,
    secondaryContainer = Color(0xFFFADADB),
    onSecondaryContainer = Color(0xFF15171A),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFF7F8F9),
    surfaceContainer = Color(0xFFF1F2F4),
    surfaceContainerHigh = Color(0xFFFFFFFF),
    surfaceContainerHighest = Color(0xFFE7E8EA),
    outline = Color(0xFF8A8E93),
    outlineVariant = Color(0xFFC9CBCF),
    inverseSurface = Color(0xFF2B2D30),
    inverseOnSurface = Color(0xFFF5F5F5),
)

/**
 * «Стекло»: у схемы прозрачный фон — под ним красный свет ([glowBackdrop]), карточки
 * полупрозрачные. Окна (диалоги) остаются непрозрачными: у них свои surfaceContainer*.
 */
internal val GlassDarkScheme = DarkScheme.copy(
    background = Color.Transparent,
    surface = Color.White.copy(alpha = 0.07f),
    // Подложки сегментов и дорожки выключателя: сплошной тёмный на подсвеченной карточке выглядел дырой.
    surfaceVariant = Color.White.copy(alpha = 0.08f),
)

/** «Стекло» в светлой теме: молочные карточки на сером листе с розовым светом сверху. */
// Подписи и красное темнее обычной светлой: под светом сверху мелкий серый текст и «Пересдачи» на
// красном держат контраст 4,5:1.
internal val GlassLightScheme = LightScheme.copy(
    background = Color.Transparent,
    surface = Color.White.copy(alpha = 0.5f),
    surfaceVariant = Color.Black.copy(alpha = 0.05f),
    onSurfaceVariant = Color(0xFF4D5155),
    primary = Color(0xFFA00302),
)

/** Тёмная ли схема. По фону не понять: у «Стекла» он прозрачный. */
internal val ColorScheme.isDark: Boolean
    get() = onBackground.luminance() > 0.5f

/** Лист под светом «Стекла». */
internal fun glassBase(dark: Boolean): Color = if (dark) Color.Black else Color(0xFFF1F2F4)

private const val TOP_LIGHT_RADIUS = 1.05f

/**
 * Верхний свет «Стекла» кистью в координатах элемента с левым верхним углом в [origin] экрана
 * размером [screen]: полоса дней рисует тот же свет, что корень, и не отделяется.
 */
internal fun glowTopBrush(
    dark: Boolean,
    screen: androidx.compose.ui.geometry.Size,
    origin: androidx.compose.ui.geometry.Offset = androidx.compose.ui.geometry.Offset.Zero,
): androidx.compose.ui.graphics.Brush =
    androidx.compose.ui.graphics.Brush.radialGradient(
        if (dark) listOf(BRAND.copy(alpha = 0.42f), BRAND.copy(alpha = 0.12f), Color.Transparent)
        else listOf(BRAND.copy(alpha = 0.24f), BRAND.copy(alpha = 0.08f), Color.Transparent),
        center = androidx.compose.ui.geometry.Offset(screen.width * 0.55f - origin.x, -screen.height * 0.04f - origin.y),
        radius = maxOf(screen.width * TOP_LIGHT_RADIUS, 1f),
    )

/**
 * Свет за экраном «Стекла»: красное пятно сверху и слабое снизу слева.
 * За радиусом свет прозрачен. Не считаем оба градиента на весь экран при каждом движении вкладок.
 */
internal fun androidx.compose.ui.graphics.drawscope.DrawScope.glowBackdrop(
    dark: Boolean, alpha: Float = 1f, drawBase: Boolean = true,
) {
    if (drawBase) drawRect(glassBase(dark), alpha = alpha)
    val top = minOf(size.width * TOP_LIGHT_RADIUS, size.height)
    drawRect(glowTopBrush(dark, size), size = Size(size.width, top), alpha = alpha)
    val radius = maxOf(size.width * 0.9f, 1f)
    val height = minOf(radius, size.height)
    drawRect(
        androidx.compose.ui.graphics.Brush.radialGradient(
            // Слабый: сильнее — серые подписи на плитках внизу теряли контраст 4,5:1.
            listOf(BRAND.copy(alpha = if (dark) 0.08f else 0.10f), Color.Transparent),
            center = Offset(0f, size.height),
            radius = radius,
        ),
        topLeft = Offset(0f, size.height - height),
        size = Size(radius, height),
        alpha = alpha,
    )
}

/**
 * Включено ли энергосбережение. Система в нём сама выключает размытие окон; «Стекло» делает так же
 * — размытие пересчитывается на каждом кадре листания.
 */
@androidx.compose.runtime.Composable
internal fun rememberPowerSave(): Boolean {
    val context = androidx.compose.ui.platform.LocalContext.current
    val power = remember(context) { context.getSystemService(android.os.PowerManager::class.java) }
    var on by remember { mutableStateOf(power?.isPowerSaveMode == true) }
    androidx.compose.runtime.DisposableEffect(context) {
        val receiver = object : android.content.BroadcastReceiver() {
            override fun onReceive(c: android.content.Context, i: android.content.Intent) {
                on = power?.isPowerSaveMode == true
            }
        }
        context.registerReceiver(receiver, android.content.IntentFilter(android.os.PowerManager.ACTION_POWER_SAVE_MODE_CHANGED))
        onDispose { context.unregisterReceiver(receiver) }
    }
    return on
}
