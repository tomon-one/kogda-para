package ru.whensclass.ui

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.updateTransition
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.graphics.Canvas
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.drawscope.CanvasDrawScope
import androidx.compose.ui.unit.roundToIntSize
import androidx.compose.ui.unit.toSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import ru.whensclass.widget.ThemeChoice
import ru.whensclass.notify.PhoneState
import androidx.compose.runtime.produceState
import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import androidx.compose.ui.platform.LocalContext
import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

// То, что приложение делает с телефоном помимо экранов: разрешение на уведомления и значки
// системной полосы.

/** Разрешение на уведомления спрашиваем сами: с Android 13 оно не выдаётся по умолчанию. */
@Composable
internal fun AskNotificationPermission(granted: Boolean) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    // Один раз, а не на каждое пересоздание экрана (поворот). Отказ ничего не ломает — в настройках
    // останется подсказка.
    var asked by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        if (asked) return@LaunchedEffect
        asked = true
        if (!granted) {
            ask.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
}

/**
 * Тема внутри приложения, а значки системной полосы снаружи: без связки светлая тема при тёмной
 * системе даёт белые значки на белом.
 */
@Composable
internal fun ApplyDarkTheme(dark: Boolean, scheme: androidx.compose.material3.ColorScheme) {
    val view = LocalView.current
    SideEffect {
        val window = (view.context as android.app.Activity).window
        WindowCompat.getInsetsController(window, view).apply {
            isAppearanceLightStatusBars = !dark
            isAppearanceLightNavigationBars = !dark
        }
        // До Android 10 полосу навигации красит enableEdgeToEdge — по теме системы, а не приложения.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            @Suppress("DEPRECATION")
            window.navigationBarColor = scheme.background.toArgb()
        }
    }
}

@Composable
internal fun rememberPhoneState(): PhoneState {
    val context = LocalContext.current
    return produceState(PhoneState(), ScreenClock.resumes) {
        value = withContext(Dispatchers.IO) { PhoneState.read(context) }
    }.value
}

@Composable
internal fun AppTheme(theme: ThemeChoice, glass: Boolean, content: @Composable () -> Unit) {
    val dark = when (theme) {
        ThemeChoice.DARK -> true
        ThemeChoice.LIGHT -> false
        ThemeChoice.SYSTEM -> isSystemInDarkTheme()
    }

    val targetScheme = when {
        glass && dark -> GlassDarkScheme
        glass -> GlassLightScheme
        dark -> DarkScheme
        else -> LightScheme
    }
    val appearance = updateTransition(targetScheme, label = "appearance")
    val scheme = appearance.animatedScheme()
    val glassAmount = appearance.animateFloat(transitionSpec = { tween(APPEARANCE_MILLIS) }) {
        if (it === GlassDarkScheme || it === GlassLightScheme) 1f else 0f
    }
    val backdrop by appearance.paletteColor {
        if (it.background == androidx.compose.ui.graphics.Color.Transparent) glassBase(it.isDark) else it.background
    }
    val tile by appearance.paletteColor { it.tile }
    val divider by appearance.paletteColor { it.divider }
    ApplyDarkTheme(dark, scheme)
    CompositionLocalProvider(LocalGlassAmount provides glassAmount, LocalTile provides tile, LocalDivider provides divider) {
        MaterialTheme(colorScheme = scheme) {
            Surface(
                modifier = Modifier.fillMaxSize().drawWithCache {
                    val level = glassAmount.value
                    if (level == 1f && backdrop == glassBase(dark) && size.minDimension >= 6f) {
                        // Свет неподвижен. Для плавных градиентов достаточно одной точки на шесть
                        // пикселей по каждой оси. Текст и карточки остаются в полном разрешении.
                        val small = (size / 6f).roundToIntSize()
                        val light = ImageBitmap(small.width, small.height, hasAlpha = false)
                        CanvasDrawScope().draw(this, layoutDirection, Canvas(light), small.toSize()) { glowBackdrop(dark) }
                        val screen = size.roundToIntSize()
                        onDrawBehind { drawImage(light, dstSize = screen) }
                    } else {
                        // При смене темы меняются и цвет подложки, и яркость света.
                        onDrawBehind {
                            drawRect(backdrop)
                            if (level > 0f) glowBackdrop(dark, level, drawBase = false)
                        }
                    }
                },
                color = androidx.compose.ui.graphics.Color.Transparent,
                contentColor = scheme.onBackground,
                content = content,
            )
        }
    }
}

@Composable
internal fun ScreenTransition(current: Screen, content: @Composable (Screen) -> Unit) {
    val screenStates = androidx.compose.runtime.saveable.rememberSaveableStateHolder()

    // Экраны сменяются со сдвигом (вглубь — справа налево, назад — наоборот): резкая
    // подмена читается как подвисание.
    AnimatedContent(
        targetState = current,
        transitionSpec = {
            val forward = targetState.ordinal > initialState.ordinal
            val shift = if (forward) 1 else -1
            (slideInHorizontally(tween(220)) { (it * shift) / 6 } + fadeIn(tween(180)))
                .togetherWith(
                    slideOutHorizontally(tween(220)) { (-it * shift) / 6 } +
                        fadeOut(tween(140))
                )
        },
        label = "screen",
    ) { target ->
        screenStates.SaveableStateProvider(target.name) { content(target) }
    }
}
