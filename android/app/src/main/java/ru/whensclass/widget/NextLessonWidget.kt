package ru.whensclass.widget

import android.content.Context
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.currentState
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Row
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.padding
import androidx.glance.state.PreferencesGlanceStateDefinition
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextDecoration
import androidx.glance.text.TextStyle
import java.time.LocalDate
import java.time.LocalDateTime
import ru.whensclass.AppContainer
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.data.UnreadDay
import ru.whensclass.data.isKnownWebinar
import ru.whensclass.ui.stateDayText

/** Компактный виджет текущей или ближайшей следующей пары. */
class NextLessonWidget : GlanceAppWidget() {

    // Индикатор обновления и KEY_TICK хранятся в настройках экземпляра виджета.
    override val stateDefinition = PreferencesGlanceStateDefinition
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        // При ошибке чтения настроек виджет всё равно должен отобразиться.
        val store = AppContainer.store(context)
        val first = runCatching { store.widgetState() }.getOrNull()

        provideContent {
            // Потоком, а не разовым чтением: см. [ScheduleStore.widgetStates].
            val state by store.widgetStates.collectAsState(initial = first)
            val schedule = state?.schedule
            val colors = WidgetColors.resolve(context, ThemeChoice.from(state?.theme))
            // Передаём время из корня, поскольку Compose может пропустить вложенные функции с неизменными параметрами.
            val now = moment(currentState(ScheduleWidget.KEY_TICK))
            val today = now.toLocalDate()
            val next = nextLesson(schedule, now)
            val lesson = next?.lesson
            val broken = state?.serverBroken == true
            val editing = state?.editing == true
            val gone = state?.gone == true
            val unsupported = state?.unsupported == true

            Column(
                modifier = GlanceModifier
                    .fillMaxSize()
                    .background(colors.background)
                    .cornerRadius(20.dp)
                    .padding(horizontal = 10.dp, vertical = 7.dp)
                    .clickable(
                        // Приложение — сразу на том дне, о котором говорит виджет.
                        actionStartActivity(openDay(LocalContext.current, next?.day)),
                    ),
            ) {
                if (lesson == null) {
                    Text(
                        noNextLesson(
                            state?.groupName, schedule, today, broken, editing = editing,
                            checked = checkedToday(state?.fetchedAt ?: 0L, today),
                            unsupported = unsupported,
                        ),
                        style = TextStyle(fontSize = 13.sp, color = colors.textDim),
                    )
                    if (state?.groupName == null) {
                        // Группа не выбрана — обновлять нечего.
                        return@Column
                    }
                    // Отклик на ⟳ — как в шапках двух других виджетов.
                    val busy = refreshing()
                    val failed = currentState(ScheduleWidget.KEY_FAILED) == true
                    val done = currentState(ScheduleWidget.KEY_DONE) == true
                    Text(
                        when {
                            busy -> "обновление…"
                            failed -> "не обновилось ⟳"
                            gone -> "нет в таблице"
                            unsupported -> "обновите приложение"
                            broken -> if (editing) "правка ⟳" else "сбой ⟳"
                            done -> "обновлено"
                            else -> formatFetchedShort(state?.fetchedAt ?: 0L, millisOf(now)) + " ⟳"
                        },
                        style = TextStyle(
                            fontSize = 11.sp,
                            color = when {
                                // Правка таблицы — не сбой: приглушённо, как у «Дня» и экрана.
                                failed || (broken && !editing) || gone || unsupported -> colors.error
                                busy || done -> colors.accent
                                else -> colors.textDim
                            },
                        ),
                        // Для исчезнувшей группы открываем приложение, чтобы пользователь мог выбрать группу заново.
                        modifier = GlanceModifier.clickable(
                            if (gone || unsupported) {
                                actionStartActivity(openDay(LocalContext.current, today))
                            } else {
                                actionRunCallback<RefreshAction>()
                            },
                        ),
                    )
                    return@Column
                }

                val bells = schedule?.bellsOn(next.day).orEmpty()
                val ongoing = next.day == today && currentLessonNumber(bells, today, now) == lesson.number
                val time = lessonStart(bells, lesson.number) ?: "${lesson.number} пара"
                // Про завтрашнюю пару тоже говорим: «пар больше нет» читается как «пар нет вообще».
                val when_ = nextLessonWhen(next.day, now, ongoing, time)
                // В начале однострочного заголовка ошибку видно даже при обрезке текста.
                // Устаревший снимок сам по себе не означает сбой.
                val status = when {
                    gone -> "нет в таблице · "
                    unsupported -> "обновите приложение · "
                    broken -> if (editing) "правка таблицы · " else "сбой · "
                    else -> ""
                }
                // Сначала выводим время, чтобы в узком виджете обрезалась только отметка о неполных данных.
                val unread = when {
                    next.unreadOn == null -> null
                    next.unreadOn == next.day -> "не прочитан"
                    else -> formatDayTitleShort(next.unreadOn, today).substringBefore(",") + " не прочитан"
                }
                // Календарную отметку показываем и в дни с занятиями, поскольку во время сессии бывают пары.
                val mark = schedule?.days?.firstOrNull { it.date == next.day.toString() }
                    ?.let { stateNote(it.state, hasLessons = true) }
                // При нехватке высоты переносим место занятия в заголовок.
                val scale = fontScale()
                val tight = LocalSize.current.height < (TIGHT_HEIGHT_SP * scale + 14).dp
                // Длинное название — в две строки, если хватает высоты на четыре: место пары остаётся своей строкой.
                val names = state?.subjects ?: ru.whensclass.data.SubjectNames()
                val subject = joinSubjects(distinctSubjects(next.lessons, names))
                val perLine = ((LocalSize.current.width.value - 20f) / (SUBJECT_SP * CHAR_EM * scale)).toInt()
                val long = subject.length > perLine
                val roomy = LocalSize.current.height >= (ROOMY_HEIGHT_SP * scale + 14).dp
                // Группы всех пар номера: у преподавателя одна пара в двух залах.
                val groups = next.lessons.mapNotNull { it.groups }.distinct().joinToString(", ").ifEmpty { null }
                val head = status + nextLessonHead(
                    time, when_, ongoing, groups, unread = unread, state = mark,
                    // Без «⧉»: нажатие на шапку открывает приложение, а не копирует.
                    place = if (tight) places(next) else null,
                )
                val headColor = when {
                    (broken && !editing) || gone -> colors.error
                    ongoing -> colors.accent
                    else -> colors.textDim
                }
                // Если строка начинается со времени, выделяем его размером и жирностью, как в дневном виджете.
                if (head.startsWith(time)) {
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(
                            time,
                            maxLines = 1,
                            style = TextStyle(fontSize = 13.sp, fontWeight = FontWeight.Bold, color = colors.text),
                        )
                        Text(
                            head.removePrefix(time),
                            maxLines = 1,
                            style = TextStyle(fontSize = 11.sp, color = headColor),
                        )
                    }
                } else {
                    Text(head, maxLines = 1, style = TextStyle(fontSize = 11.sp, color = headColor))
                }
                Text(
                    subject,
                    maxLines = if (long && roomy) 2 else 1,
                    style = TextStyle(
                        fontSize = SUBJECT_SP.sp,
                        fontWeight = FontWeight.Bold,
                        color = colors.text,
                        textDecoration =
                        if (lesson.isCancelled) TextDecoration.LineThrough else null,
                    ),
                    modifier = GlanceModifier.fillMaxWidth(),
                )
                // Для незнакомого домена открываем экран пары, чтобы показать адрес перед копированием.
                val foreign = lesson.url?.let { !isKnownWebinar(it) } == true
                // Если на это время приходится несколько занятий, открываем весь день.
                val pair = next.also.isNotEmpty() || next.off.isNotEmpty()
                if (!tight) Text(
                    when {
                        pair -> places(next)
                        foreign -> "⚠ чужая ссылка · " + place(lesson)
                        else -> place(lesson, copyable = true)
                    },
                    maxLines = 1,
                    style = TextStyle(
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium,
                        color = when {
                            pair -> colors.text
                            foreign -> colors.error
                            // Место пары — кабинет или «онлайн» — одним цветом, как на экране.
                            else -> colors.accent
                        },
                    ),
                    // Явно сбрасываем фон, иначе лаунчер может сохранить выделение предыдущей пары.
                    modifier = GlanceModifier.fillMaxWidth().background(NO_SURFACE).cornerRadius(10.dp)
                        .padding(horizontal = 0.dp)
                        .let { base ->
                        lesson.url?.takeUnless { foreign || pair }?.let { url ->
                            base.clickable(actionStartActivity(CopyLinkActivity.intent(LocalContext.current, url)))
                        } ?: base
                    },
                )
                // Следующая за ней пара того же дня — мелко, если для строки есть место.
                val then = next.then
                if (then != null && !tight && roomy && !long) {
                    Text(
                        // Две пары номера (подгруппы с разными языками) — обе: какая своя, неизвестно.
                        thenLine(
                            lessonStart(bells, then.number) ?: "${then.number} пара",
                            listOf(then) + next.thenAlso,
                            names,
                        ),
                        maxLines = 1,
                        style = TextStyle(fontSize = 11.sp, color = colors.textDim),
                        modifier = GlanceModifier.padding(top = 2.dp),
                    )
                }
            }
        }
    }
}

/** Ближайшая пара и её дата. В [also] входят занятия других подгрупп с тем же номером. */
data class NextLesson(
    val day: LocalDate,
    val lesson: LessonDto,
    val also: List<LessonDto> = emptyList(),
    /** Отменённые занятия подгрупп с тем же номером. */
    val off: List<LessonDto> = emptyList(),
    /** Первый непрочитанный день до этой пары включительно. В нём может быть более раннее занятие. */
    val unreadOn: LocalDate? = null,
    /** Следующая своя пара того же дня. */
    val then: LessonDto? = null,
    /** Другие пары номера [then]. */
    val thenAlso: List<LessonDto> = emptyList(),
) {
    val lessons: List<LessonDto> get() = listOf(lesson) + also
}

/** Идущая сейчас пара; нет — ближайшая из оставшихся сегодня; нет — первая пара следующего учебного дня. */
fun nextLesson(schedule: ScheduleDto?, now: LocalDateTime): NextLesson? {
    val next = findNext(schedule ?: return null, now) ?: return null
    val today = now.toLocalDate()
    val unreadOn = schedule.days.filter { it.unread != null }
        .mapNotNull { runCatching { LocalDate.parse(it.date) }.getOrNull() }
        .filter { !it.isBefore(today) && !it.isAfter(next.day) }
        .minOrNull()
    return next.copy(unreadOn = unreadOn)
}

private fun findNext(schedule: ScheduleDto, now: LocalDateTime): NextLesson? {
    val today = now.toLocalDate()
    val bells = schedule.bellsOn(today)
    // Только свои и не отменённые; у преподавателя свои все.
    fun mine(lesson: LessonDto) = schedule.isMine(lesson)
    val todayLessons = schedule.days.firstOrNull { it.date == today.toString() }
        ?.lessons.orEmpty().filter(::mine)

    fun found(date: LocalDate, lesson: LessonDto, day: List<LessonDto>): NextLesson {
        // Если у другой подгруппы пара отменена, показываем это рядом с действующим занятием.
        val off = schedule.days.firstOrNull { it.date == date.toString() }
            ?.let { schedule.cancelledHalf(it, lesson.number) }.orEmpty()
        val then = day.filter { it.number > lesson.number }.minByOrNull { it.number }
        return NextLesson(
            date, lesson, day.filter { it !== lesson && it.number == lesson.number }, off = off,
            then = then,
            thenAlso = day.filter { then != null && it !== then && it.number == then.number },
        )
    }

    currentLessonNumber(bells, today, now)
        ?.let { number -> todayLessons.firstOrNull { it.number == number } }
        ?.let { return found(today, it, todayLessons) }

    val time = now.toLocalTime()
    todayLessons.firstOrNull { lesson ->
        val start = parseTime(bells[lesson.number.toString()]?.getOrNull(0))
        start == null || start > time
    }?.let { return found(today, it, todayLessons) }

    // Если на сегодня пары закончились, ищем следующий день с занятиями.
    for (day in schedule.days) {
        val date = runCatching { LocalDate.parse(day.date) }.getOrNull() ?: continue
        if (date <= today) continue
        val lessons = day.lessons.filter(::mine)
        lessons.firstOrNull()?.let { return found(date, it, lessons) }
    }
    return null
}

/** При отсутствии ближайшей пары сначала проверяем календарь на сегодня, затем полноту данных на следующие дни. */
internal fun noNextLesson(
    groupName: String?,
    schedule: ScheduleDto?,
    today: LocalDate,
    broken: Boolean,
    /** Для статуса «не опубликовано» нужна успешная проверка в текущие сутки. */
    checked: Boolean = true,
    /** Сервер эту сборку не обслуживает (426). */
    unsupported: Boolean = false,
    /** Колледж правит таблицу — не сбой сервера. */
    editing: Boolean = false,
): String {
    // «…группу или себя»: виджет ставит и преподаватель.
    if (groupName == null) return NO_GROUP_HINT
    if (schedule == null) return NOT_LOADED_HINT
    if (unsupported) return "Нужно обновить приложение"
    if (broken) return if (editing) "Колледж правит таблицу" else "Сбой: расписание не обновляется"
    // График колледжа бывает опубликован дальше расписания пар.
    schedule.days.firstOrNull { it.date == today.toString() && it.unread != UnreadDay.MISSING }
        ?.state?.let { return stateDayText(it) }
    // По непрочитанному дню нельзя заключить, что занятия закончились.
    schedule.days.firstOrNull { day ->
        day.unread == UnreadDay.MISSING &&
            runCatching { !LocalDate.parse(day.date).isBefore(today) }.getOrDefault(false)
    }?.let { return "Сервер не прочитал день: " + formatDayTitleShort(LocalDate.parse(it.date)) }
    val end = schedule.coverage.getOrNull(1)?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
    if (end == null || end.isBefore(today.plusDays(6))) {
        return if (checked) "Дальше расписание ещё не опубликовано" else "Дальше расписание не загружено"
    }
    // Если лист охватывает больше дней, чем снимок на телефоне, указываем последнюю проверенную дату.
    val last = schedule.days.mapNotNull { runCatching { LocalDate.parse(it.date) }.getOrNull() }.maxOrNull()
    if (last == null || last.isBefore(today)) return "Расписание на эти дни не загружено"
    return "Пар нет по ${formatWeekDay(last)}"
}

/** После полуночи «сегодня» и «завтра» можно понять двояко. */
internal const val NIGHT_END_HOUR = 5

/** До [NIGHT_END_HOUR] уточняем время суток по часу начала пары. Для других дней используем дату. */
internal fun nextLessonWhen(day: LocalDate, now: java.time.LocalDateTime, ongoing: Boolean, start: String = ""): String {
    val today = now.toLocalDate()
    val night = now.hour < NIGHT_END_HOUR
    val hour = Regex("""^(\d{1,2}):""").find(start)?.groupValues?.get(1)?.toInt()
    return when {
        ongoing -> "идёт сейчас"
        day == today && night && hour != null -> when {
            hour < 12 -> "утром"
            hour < 17 -> "днём"
            else -> "вечером"
        }
        day == today -> "сегодня"
        day == today.plusDays(1) && !night -> "завтра"
        else -> formatDayDate(day)
    }
}

/** Строка обрезается справа, поэтому первой ставим отметку «Идёт сейчас» или время начала пары. */
internal fun nextLessonHead(
    time: String,
    whenWord: String,
    ongoing: Boolean,
    groups: String?,
    place: String? = null,
    unread: String? = null,
    /** Тихая пометка графика: «сессия», «каникулы», «практика». */
    state: String? = null,
): String {
    // В узком виджете нет третьей строки, поэтому место занятия переносим в заголовок.
    if (place != null) {
        val parts = if (ongoing) {
            listOf("идёт", place)
        } else {
            listOfNotNull(time, place, whenWord.takeUnless { it == "сегодня" })
        }
        return (parts + listOfNotNull(state, unread, groups)).joinToString(" · ")
    }
    val core = if (ongoing) "$whenWord · $time" else "$time · $whenWord"
    return listOfNotNull(core, state, unread, groups).joinToString(" · ")
}

/** Строка «потом 3 пара · Алг»: те же имена, что у самой пары выше. */
internal fun thenLine(time: String, lessons: List<LessonDto>, names: ru.whensclass.data.SubjectNames): String =
    "потом $time · " + joinSubjects(distinctSubjects(lessons, names))

/** Три строки маленького виджета — в sp, без отступов. */
private const val TIGHT_HEIGHT_SP = 55

/**
 * Высота четырёх строк в sp без отступов, включая две строки названия.
 * Время в заголовке на 3 sp крупнее. Оценка по виджету высотой около 80 dp на TECNO LF7n.
 */
private const val ROOMY_HEIGHT_SP = 66

/** Кегль названия пары и средняя ширина жирной кириллической буквы в его долях. */
private const val SUBJECT_SP = 13
private const val CHAR_EM = 0.6f

/**
 * Места одновременных занятий разделяем косой чертой. При одинаковых предметах
 * у отменённого занятия указываем преподавателя, чтобы различать подгруппы.
 */
internal fun places(next: NextLesson): String =
    next.lessons.joinToString(" / ") { place(it, withKind = false) } +
        next.off.joinToString("") { off ->
            val who = off.teachers.firstOrNull()?.takeIf { next.lessons.any { it.subject == off.subject } }
            " · отменена: " + off.subject + (who?.let { ", $it" } ?: "")
        }

private fun place(lesson: LessonDto, withKind: Boolean = true, copyable: Boolean = false): String = buildString {
    // Замена — первым словом: другой предмет без пометки похож на ошибку виджета.
    if (lesson.replaces != null && !lesson.isCancelled) append("замена · ")
    // Место — первым, тип — после: строка обрезается справа.
    if (lesson.isOnline) {
        // Значок обещает копирование ссылки — только когда она есть.
        append(onlineLabel(lesson))
        if (copyable && lesson.url != null) append("  ⧉")
    } else {
        append(roomLabel(lesson.room) ?: "место не указано")
    }
    if (withKind) kindName(lesson.kind)?.let { append(" · ").append(it) }
}
