package ru.whensclass.data

/** Сохраняем текущую и следующую недели, чтобы на выходных было видно ближайший понедельник. */
const val DAYS = 14

/** Размер периода входит в метку, чтобы после его изменения приложение обновило снимок. */
internal fun windowMark(from: java.time.LocalDate): String = "$from/$DAYS"

/** Начинаем с понедельника текущей недели, чтобы прошедшие пары оставались видны и в воскресенье. */
fun weekStart(today: java.time.LocalDate = ru.whensclass.widget.collegeToday()): java.time.LocalDate =
    today.with(java.time.temporal.TemporalAdjusters.previousOrSame(java.time.DayOfWeek.MONDAY))
