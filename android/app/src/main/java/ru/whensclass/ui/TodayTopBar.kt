package ru.whensclass.ui

import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TodayTopBar(
    groupName: String,
    status: String,
    refreshing: Boolean,
    brokenWhy: String?,
    hasUpdate: Boolean,
    onRefresh: () -> Unit,
    onSettings: () -> Unit,
    onTally: () -> Unit,
    scrollBehavior: androidx.compose.material3.TopAppBarScrollBehavior?,
) {
    TopAppBar(
        title = {
            Column {
                Text(
                    groupName,
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                    // У преподавателя здесь ФИО целиком: без ограничения оно расползается на три строки.
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    // Долгое нажатие по названию группы — счёт ответов,
                    // нарочно без подсказки.
                    modifier = Modifier.pointerInput(Unit) {
                        detectTapGestures(onLongPress = { onTally() })
                    },
                )
                Text(
                    status,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        },
        actions = {
            RefreshButton(
                refreshing = refreshing,
                brokenWhy = brokenWhy,
                onRefresh = onRefresh,
            )
            IconButton(onClick = onSettings) {
                // Значок над шестерёнкой: вышла новая сборка. Нажатие открывает настройки
                // на разделе обновления.
                Box(contentAlignment = Alignment.TopEnd) {
                    Icon(Icons.Default.Settings, contentDescription = "Настройки")
                    if (hasUpdate) {
                        // Кружок со стрелкой вниз: обычная точка не говорит, что случилось.
                        Surface(
                            shape = CircleShape,
                            color = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(14.dp).offset(x = 5.dp, y = (-4).dp),
                        ) {
                            Icon(
                                Icons.Default.KeyboardArrowDown,
                                contentDescription = "Есть обновление",
                                tint = MaterialTheme.colorScheme.onPrimary,
                                modifier = Modifier.size(14.dp),
                            )
                        }
                    }
                }
            }
        },
        colors = TopAppBarDefaults.topAppBarColors(
            containerColor = MaterialTheme.colorScheme.background,
            scrolledContainerColor = MaterialTheme.colorScheme.background,
        ),
        scrollBehavior = scrollBehavior,
    )
}

/**
 * Кнопка обновления. Крутится, пока идёт запрос, и доводит оборот до конца: замерший на полпути
 * значок выглядит зависшим. Закончив, показывает галочку, иначе «готово» не видно, когда расписание
 * не изменилось.
 */
@Composable
private fun RefreshButton(refreshing: Boolean, brokenWhy: String?, onRefresh: () -> Unit) {
    val angle = remember { Animatable(0f) }
    var done by remember { mutableStateOf(false) }
    var spinning by remember { mutableStateOf(false) }
    val busy by rememberUpdatedState(refreshing)

    LaunchedEffect(refreshing) {
        if (refreshing) spinning = true
    }

    // Ключ — «крутимся», а не «идёт запрос»: иначе окончание запроса отменяло бы корутину, и значок замирал бы.
    LaunchedEffect(spinning) {
        if (!spinning) return@LaunchedEffect
        done = false
        do {
            angle.animateTo(angle.value + 360f, tween(450, easing = LinearEasing))
        } while (busy)
        angle.snapTo(0f)
        done = true
        spinning = false
    }
    LaunchedEffect(done) {
        if (!done) return@LaunchedEffect
        delay(900)
        done = false
    }

    IconButton(onClick = onRefresh, enabled = !refreshing) {
        // Без Crossfade: он держит в дереве оба значка и заводит вторую анимацию — на непрогретом коде рывки.
        if (done && brokenWhy != null) {
            // Запрос прошёл, но расписание прежнее: галочка обещала бы свежесть. Подробности — на плашке.
            Icon(Icons.Default.Close, contentDescription = brokenWhy)
        } else if (done) {
            Icon(Icons.Default.Check, contentDescription = "Расписание обновлено")
        } else {
            Icon(
                Icons.Default.Refresh,
                contentDescription = "Обновить расписание",
                // Поворот в фазе отрисовки: Modifier.rotate(angle.value) читает значение при сборке
                // и пересобирает экран каждый кадр.
                modifier = Modifier.graphicsLayer { rotationZ = angle.value },
            )
        }
    }
}
