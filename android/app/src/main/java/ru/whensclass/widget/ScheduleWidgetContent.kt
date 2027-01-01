package ru.whensclass.widget

import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceModifier
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import android.content.Intent
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.ColorFilter
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit
import ru.whensclass.R
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.sheetLink
import ru.whensclass.ui.ScheduleActivity

/** Содержимое дневного виджета — отдельно от [ScheduleWidget], чтобы отрисовать при отладке без установки. */
@Composable
fun ScheduleWidgetContent(
    schedule: ScheduleDto?,
    groupName: String?,
    fetchedAt: Long,
    colors: Palette,
    now: LocalDateTime,
    day: LocalDate,
    offset: Int,
    busy: Boolean = false,
    done: Boolean = false,
    failed: Boolean = false,
    serverBroken: Boolean = false,
    editing: Boolean = false,
    gone: Boolean = false,
    unsupported: Boolean = false,
    sourceUrl: String? = null,
    modifier: GlanceModifier = GlanceModifier,
    /** Как показывать названия предметов: короткие или свои. */
    subjects: ru.whensclass.data.SubjectNames = ru.whensclass.data.SubjectNames(),
) {
    val context = LocalContext.current
    val size = LocalSize.current
    // Некоторые лаунчеры разрешают уменьшить виджет ниже минимума. Сначала скрываем логотип.
    // Для оценки доступной ширины учитываем масштаб шрифта, поскольку текст задан в sp, а колонки в dp.
    val scale = fontScale()
    val fit = Fit(narrow = size.width < 220.dp * scale, dense = size.height < 120.dp, scale = scale)

    Column(
        modifier = modifier
            .fillMaxSize()
            // Нажатие по свободному месту открывает приложение. В Glance обработчики вложенных кнопок имеют приоритет.
            .clickable(actionStartActivity(openDay(context, day)))
            .background(colors.background)
            .cornerRadius(20.dp)
            .padding(horizontal = if (fit.narrow) 6.dp else 10.dp)
            .padding(vertical = if (fit.dense) 4.dp else 8.dp),
    ) {
        // День виджета: пары, пометки графика и непрочитанность — из одной записи.
        val today = schedule?.days?.firstOrNull { it.date == day.toString() }
        val range = dayOffsets(schedule, day.minusDays(offset.toLong()))
        Header(
            groupName ?: "Расписание",
            day,
            offset,
            fetchedAt,
            millisOf(now),
            // Шаги листания — от дня, с которого виджет открыт (вечером это завтра).
            range.first,
            range.last,
            busy,
            done,
            failed,
            serverBroken,
            editing,
            gone,
            unsupported,
            // Пары дня прежние или неполные: сервер его не прочитал; пустой такой день говорит это строкой ниже.
            today?.let { it.unread != null && it.lessons.isNotEmpty() } == true,
            fit,
            colors,
            // В день без пар календарная отметка уже есть в основной строке.
            state = stateNote(today?.state, today?.lessons?.isNotEmpty() == true),
        )
        Spacer(GlanceModifier.height(if (fit.dense) 3.dp else 6.dp))

        when {
            // Обновлять нечего: нажатие ведёт в приложение.
            groupName == null -> MissingHint(
                NO_GROUP_HINT, colors,
                open = actionStartActivity(openDay(context, day)),
            )
            schedule == null -> MissingHint(NOT_LOADED_HINT, colors)
            today == null -> {
                val missing = missingDay(
                    schedule, day, serverBroken, checked = checkedToday(fetchedAt, now.toLocalDate()),
                    unsupported = unsupported, editing = editing,
                )
                // К своей колонке и к этому дню, а не в книгу целиком.
                val link = sheetLink(schedule, day, sourceUrl)
                MissingHint(
                    missing.text, colors, if (missing.toSource) link else null,
                    // Выходной — не повод «нажмите, чтобы обновить».
                    open = if (missing.toApp) actionStartActivity(openDay(context, day)) else null,
                )
            }
            // Сервер день не прочитал, прежних пар нет — это не «пар нет».
            today.lessons.isEmpty() && today.unread != null -> MissingHint(
                "Сервер не прочитал этот день в таблице", colors, sheetLink(schedule, day, sourceUrl),
            )
            // В свободный день открываем приложение. Подсказка об обновлении выглядела бы как ошибка загрузки.
            today.lessons.isEmpty() -> MissingHint(
                // Сессия, практика и каникулы имеют приоритет над стандартной подписью свободного дня.
                today.state?.let { ru.whensclass.ui.stateDayText(it) } ?: ru.whensclass.ui.freeDay(
                    day.toString(), schedule.isTeacher,
                    freePairStart = ru.whensclass.ui.startsFreePair(day.toString(), schedule.days, schedule.groupNames),
                    // Для утренней подписи используем то же время, что на экране. В полдень виджет обновит MidnightUpdater.
                    now = now,
                ),
                colors, open = actionStartActivity(openDay(context, day)),
            )
            else -> {
                // Сводка дня, как на экране: «2 пары · до 12:10». Пары важнее: на низком виджете её нет.
                val summaryHeight = (4 + 15 * fit.scale).dp
                val summary = if (fit.dense) null else ru.whensclass.ui.daySummary(today.lessons, schedule.groupNames, schedule.bellsOf(today))
                    ?.takeIf {
                        pairsShown(size.height, summaryHeight, fit, today.lessons.size) >=
                            minOf(today.lessons.size, maxOf(1, pairsShown(size.height, 0.dp, fit, today.lessons.size)))
                    }
                if (summary != null) {
                    Text(
                        summary,
                        maxLines = 1,
                        style = TextStyle(fontSize = 11.sp, color = colors.textDim),
                        modifier = GlanceModifier.padding(start = 4.dp, bottom = 4.dp),
                    )
                }
                Lessons(
                    today.lessons,
                    schedule.bellsOf(today),
                    day,
                    now,
                    fit,
                    colors,
                    modifier = GlanceModifier.fillMaxWidth().defaultWeight(),
                    reserved = if (summary != null) summaryHeight else 0.dp,
                    subjects = subjects,
                )
            }
        }
    }
}

/** Границы листания от дня открытия, в том числе назад к прошедшим дням. */
internal fun dayOffsets(schedule: ScheduleDto?, base: LocalDate): IntRange {
    var first = 0
    var last = 0
    for (day in schedule?.days.orEmpty()) {
        val date = runCatching { LocalDate.parse(day.date) }.getOrNull() ?: continue
        val offset = ChronoUnit.DAYS.between(base, date).toInt()
        first = minOf(first, offset)
        last = maxOf(last, offset)
    }
    return first.coerceAtLeast(-ScheduleWidget.MAX_OFFSET)..last.coerceAtMost(ScheduleWidget.MAX_OFFSET)
}

@Composable
private fun Header(
    groupName: String,
    day: LocalDate,
    offset: Int,
    fetchedAt: Long,
    nowMillis: Long,
    firstDay: Int,
    lastDay: Int,
    busy: Boolean,
    done: Boolean,
    failed: Boolean,
    serverBroken: Boolean,
    editing: Boolean,
    gone: Boolean,
    unsupported: Boolean,
    unread: Boolean,
    fit: Fit,
    colors: Palette,
    /** Тихая пометка графика: «сессия», «каникулы», «практика»; null — график обычный. */
    state: String? = null,
) {
    val context = LocalContext.current
    val openApp = actionStartActivity(openDay(context, day))

    // В заголовке выделяем дату, название группы показываем ниже.
    Row(
        modifier = GlanceModifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // Для контраста на тёмном фоне используем цвет темы. На узком виджете первым скрываем логотип.
        if (!fit.narrow) {
            Image(
                provider = ImageProvider(R.drawable.logo_ngok),
                contentDescription = null,
                colorFilter = ColorFilter.tint(colors.logo),
                // По логотипу тоже открывается приложение: он выглядит как кнопка.
                modifier = GlanceModifier
                    .size(width = 26.dp, height = 14.dp)
                    .clickable(openApp),
            )
            Spacer(GlanceModifier.width(6.dp))
        }

        Column(modifier = GlanceModifier.defaultWeight()) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                // Нажатие на шапку открывает приложение: там неделя целиком и настройки.
                modifier = GlanceModifier.fillMaxWidth().clickable(openApp),
            ) {
                Text(
                    formatDayTitleShort(day).replaceFirstChar { it.uppercase() },
                    maxLines = 1,
                    style = TextStyle(
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                        color = colors.text,
                    ),
                )
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusLine(
                    groupName = groupName,
                    fetchedAt = fetchedAt,
                    nowMillis = nowMillis,
                    busy = busy,
                    done = done,
                    failed = failed,
                    serverBroken = serverBroken,
                    editing = editing,
                    gone = gone,
                    unsupported = unsupported,
                    unread = unread,
                    colors = colors,
                    openApp = openApp,
                    state = state,
                )
            }
        }
        ArrowButton("‹", step = -1, enabled = offset > firstDay, colors = colors)
        Spacer(GlanceModifier.width(4.dp))
        ArrowButton("›", step = 1, enabled = offset < lastDay, colors = colors)
    }
}

@Composable
private fun ArrowButton(label: String, step: Int, enabled: Boolean, colors: Palette) {
    TapButton(
        label = label,
        colors = colors,
        enabled = enabled,
        action = actionRunCallback<ShiftDayAction>(
            actionParametersOf(ShiftDayAction.KEY_STEP to step),
        ),
    )
}

@Composable
private fun TapButton(
    label: String,
    colors: Palette,
    action: androidx.glance.action.Action,
    enabled: Boolean = true,
) {
    val color = if (enabled) colors.text else colors.textDim
    var modifier = GlanceModifier
        .background(if (enabled) colors.button else colors.buttonDisabled)
        .cornerRadius(8.dp)
    if (enabled) modifier = modifier.clickable(action)
    Text(
        label,
        style = TextStyle(fontSize = 15.sp, color = color),
        // Отступы входят в область нажатия, чтобы кнопку можно было нажать и за пределами текста.
        modifier = modifier.padding(horizontal = 18.dp, vertical = 10.dp),
    )
}


/** Доступное место определяет набор отображаемых элементов. */
internal data class Fit(val narrow: Boolean, val dense: Boolean, val scale: Float = 1f)

/** Приложение открывается на том же дне, что показывает виджет; null — на том, что откроется само. */
internal fun openDay(context: android.content.Context, day: LocalDate?): Intent {
    val intent = Intent(context, ScheduleActivity::class.java)
        // CLEAR_TOP возвращает существующий экран, а SINGLE_TOP позволяет не пересоздавать его.
        .addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or
                Intent.FLAG_ACTIVITY_SINGLE_TOP,
        )
    if (day != null) intent.putExtra(ScheduleActivity.EXTRA_DAY, day.toString())
    return intent
}


/**
 * Высоту рассчитываем в dp с учётом масштаба текста в sp, иначе нижние строки могут обрезаться.
 * Для уменьшенного шрифта оставляем коэффициент 1, поскольку отступы не уменьшаются.
 */
@Composable
internal fun fontScale(): Float =
    LocalContext.current.resources.configuration.fontScale.coerceAtLeast(1f)
