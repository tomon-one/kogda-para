package ru.whensclass.data

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext
import kotlinx.coroutines.sync.withLock
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.notify.Notifications

internal suspend fun ScheduleRepository.select(row: GroupDto, teacher: Boolean): RefreshResult {
    withContext(NonCancellable) {
        choiceLock.withLock {
            val previous = store.subject()
            store.select(row, teacher)
            if (previous.id != row.id || previous.teacher != teacher) Notifications.choiceGone(context)
        }
        updateWidgets()
        LessonAlarms.reschedule(context)
    }
    val result = try {
        refresh(force = true)
    } catch (error: CancellationException) {
        // Загрузку оборвали («назад», поворот): без повтора снимка не будет до следующего захода.
        ru.whensclass.work.SyncWorker.now(context)
        throw error
    }
    if (result is RefreshResult.Failed) {
        ru.whensclass.work.SyncWorker.now(context)
    }
    return result
}

internal suspend fun ScheduleRepository.addExtraGroups(groups: List<GroupDto>): RefreshResult? {
    var added = emptyList<ExtraGroup>()
    // Чтение и запись одной правкой: фон мог отметить пропажу между ними.
    store.editExtras { current, own ->
        added = groups
            .filter { group -> group.id != own && current.none { it.id == group.id } }
            .distinctBy { it.id }
            .take((MAX_GROUPS - 1 - current.size).coerceAtLeast(0))
            .map { ExtraGroup(it.id, it.name) }
        current + added
    }
    if (added.isEmpty()) return null
    // Добавленная группа не пришла — повторить при связи: значок без пар читается как «пар нет».
    val result = refresh(force = true)
    if (result is RefreshResult.Failed || result is RefreshResult.Partial) {
        ru.whensclass.work.SyncWorker.now(context)
    }
    return result
}

/** Убрать группу из остальных — вместе с её парами на экране, сразу и без сети. */
internal suspend fun ScheduleRepository.removeExtraGroup(id: String) {
    store.editExtras { list -> list.filter { it.id != id } }
}
