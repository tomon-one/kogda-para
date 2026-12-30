package ru.whensclass.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit
import kotlinx.coroutines.delay
import ru.whensclass.widget.collegeNow
import ru.whensclass.widget.nextTick

/** Сколько раз экран возвращался на передний план — растёт в ScheduleActivity.onResume. */
object ScreenClock {
    var resumes by mutableIntStateOf(0)
}

/**
 * Который сейчас час — с пересчётом на каждом звонке, в полночь и при каждом возвращении на экран.
 * Время — колледжа (COLLEGE_ZONE). Возвращение нужно отдельно: delay идёт на монотонных часах, в
 * глубоком сне они стоят, и утром экран считал бы «сегодня» вчера.
 */
@Composable
fun rememberNow(bells: Map<String, List<String>> = emptyMap()): LocalDateTime {
    val resumes = ScreenClock.resumes
    // Не пересобираем видимые дни сразу после их первого показа из-за разницы в миллисекундах.
    var now by remember(bells, resumes) { mutableStateOf(collegeNow()) }

    LaunchedEffect(bells, resumes) {
        while (true) {
            val next = nextTick(bells, now)
            delay(ChronoUnit.MILLIS.between(collegeNow(), next).coerceAtLeast(1_000L))
            now = collegeNow()
        }
    }

    return now
}
