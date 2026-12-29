package ru.whensclass.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import ru.whensclass.BuildConfig
import ru.whensclass.data.MAX_GROUPS
import ru.whensclass.data.ReleaseDto
import ru.whensclass.notify.Vendor
import ru.whensclass.widget.formatDurationLong
import ru.whensclass.widget.formatDurationShort

/** Одна строка списка групп: добавленная группа («Убрать») или подгруппа своей («Добавить»). */
private data class GroupLine(
    val id: String,
    val name: String,
    val onAction: () -> Unit,
    val mark: String? = null,
    val added: Boolean = false,
    val gone: Boolean = false,
)

/** Раздел «Группы и подгруппы» или «Преподаватель»: своя, другие группы и подгруппы. */
@Composable
internal fun GroupSection(
    teacherMode: Boolean,
    groupName: String?,
    extraGroups: List<ru.whensclass.data.ExtraGroup>,
    subgroups: List<ru.whensclass.data.GroupDto>,
    onChangeGroup: () -> Unit,
    onAddGroup: () -> Unit,
    onAddSubgroup: (ru.whensclass.data.GroupDto) -> Unit,
    onRemoveGroup: (String) -> Unit,
) {
    Section(
        if (teacherMode) "Преподаватель" else "Группы и подгруппы",
        // Строки добавляются и пропадают по одной: высота карточки едет за ними, а не прыгает.
        modifier = Modifier.animateContentSize(),
    ) {
        val marks = if (teacherMode || extraGroups.isEmpty()) emptyList()
        else shortLabels(listOf(groupName.orEmpty()) + extraGroups.map { it.name })
        val remaining = MAX_GROUPS - 1 - extraGroups.size

        Column {
            GroupRow(
                name = groupName ?: "не выбрано",
                caption = if (teacherMode) null else "Основная группа",
                mark = marks.firstOrNull()?.takeIf { groupName != null },
                own = true,
            ) {
                if (teacherMode) {
                    TextButton(onClick = onChangeGroup) { Text("Выбрать заново") }
                } else {
                    IconButton(onClick = onChangeGroup) {
                        Icon(
                            Icons.Default.Edit,
                            contentDescription = "Сменить основную группу",
                            modifier = Modifier.size(32.dp)
                                .background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(9.dp)).padding(4.dp),
                            tint = MaterialTheme.colorScheme.primary,
                        )
                    }
                }
            }
            if (!teacherMode) {
                val added = extraGroups.mapIndexed { index, group ->
                    GroupLine(
                        id = group.id,
                        name = group.name,
                        mark = marks.getOrNull(index + 1),
                        onAction = { onRemoveGroup(group.id) },
                        added = true,
                        gone = group.gone,
                    )
                }
                val addedById = added.associateBy { it.id }
                val subgroupIds = subgroups.map { it.id }.toSet()
                var free = remaining
                val lines = buildList {
                    for (group in subgroups) {
                        val selected = addedById[group.id]
                        if (selected != null) {
                            add(selected)
                        } else if (free > 0) {
                            add(GroupLine(group.id, group.name, onAction = { onAddSubgroup(group) }))
                            free--
                        }
                    }
                    addAll(added.filterNot { it.id in subgroupIds })
                }
                // Подгруппа сохраняет своё место при смене действия.
                lines.forEach { line ->
                    key(line.id) {
                        Column {
                            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            GroupRow(
                                name = line.name,
                                mark = line.mark,
                                caption = "Нет в таблице".takeIf { line.gone },
                            ) {
                                IconButton(onClick = line.onAction) {
                                    Icon(
                                        if (line.added) Icons.Default.Close else Icons.Default.Add,
                                        contentDescription = if (line.added) "Убрать ${line.name}" else "Добавить ${line.name}",
                                        modifier = Modifier.size(32.dp)
                                            .background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(9.dp)).padding(4.dp),
                                        tint = if (line.added) MaterialTheme.colorScheme.onSurfaceVariant
                                        else MaterialTheme.colorScheme.primary,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }

        if (!teacherMode) {
            if (remaining > 0) {
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                GroupRow(
                    name = "Добавить группу",
                    modifier = Modifier.clip(RoundedCornerShape(10.dp)).clickable(role = Role.Button, onClick = onAddGroup),
                ) {
                    Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                        Icon(Icons.Default.Add, null, tint = MaterialTheme.colorScheme.primary)
                    }
                }
            }
            if (extraGroups.isEmpty()) {
                Hint("Пары других групп можно видеть в расписании рядом со своими.", Modifier.padding(top = 8.dp))
            } else {
                Hint("Виджеты и уведомления — по основной группе.", Modifier.padding(top = 8.dp))
            }
        }
    }
}

/** Раздел «Уведомления»: выключатель и канал у каждого вида. */
@Composable
internal fun NotificationsSection(
    teacherMode: Boolean,
    extraGroups: List<ru.whensclass.data.ExtraGroup>,
    notifications: Boolean,
    phone: ru.whensclass.notify.PhoneState,
    notifyBefore: Int,
    onAskMinutes: () -> Unit,
    notifyEnabled: Boolean,
    onNotifyEnabled: (Boolean) -> Unit,
    notifyChanges: Boolean,
    onNotifyChanges: (Boolean) -> Unit,
    notifyServer: Boolean,
    onNotifyServer: (Boolean) -> Unit,
    notifyGroupsGone: Boolean,
    onNotifyGroupsGone: (Boolean) -> Unit,
    notifyUpdates: Boolean,
    onNotifyUpdates: (Boolean) -> Unit,
    notifyNotices: Boolean,
    onNotifyNotices: (Boolean) -> Unit,
    /** Вечерняя сводка: минута дня, 0 — выключена. */
    digestMinutes: Int = 0,
    onDigest: (Boolean) -> Unit = {},
    onAskDigest: () -> Unit = {},
) {
    Section("Уведомления") {
        NotificationsDenied(notifications)
        NotificationOption(
            "Напоминать о паре", notifyEnabled, onNotifyEnabled,
            "Напоминание о первой паре дня или между парами.",
        ) {
            if (notifyEnabled && notifications && phone.lessonChannelOff) {
                ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_LESSON)
            }
            NotificationTiming(notifyEnabled, "За ${formatDurationShort(notifyBefore)}",
                "Изменить напоминание за ${formatDurationLong(notifyBefore)}", onAskMinutes)
        }

        NotificationOption("Сообщать об изменениях", notifyChanges, onNotifyChanges,
            "Отмены и замены на сегодня и завтра, новые ссылки на экзамены.", separated = true) {
            if (notifyChanges && notifications && phone.changesChannelOff) {
                ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_CHANGES)
            }
        }

        NotificationOption("Вечерняя сводка", digestMinutes > 0, onDigest,
            "Первая пара завтрашнего дня.", separated = true) {
            if (digestMinutes > 0 && notifications && phone.digestChannelOff) {
                ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_DIGEST)
            }
            NotificationTiming(digestMinutes > 0, "В ${clockText(digestMinutes)}",
                "Изменить время вечерней сводки в ${clockText(digestMinutes)}", onAskDigest)
        }

        if (!teacherMode && extraGroups.isNotEmpty()) {
            NotificationOption("Сообщать о пропаже других групп", notifyGroupsGone, onNotifyGroupsGone,
                "Если одной из выбранных групп не стало в таблице.", separated = true) {
                if (notifyGroupsGone && notifications && phone.subgroupChannelOff) {
                    ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_SUBGROUP)
                }
            }
        }

        NotificationOption("Сообщать о новых версиях", notifyUpdates, onNotifyUpdates,
            "Приложение проверяет наличие обновлений раз в час.", separated = true) {
            if (notifyUpdates && notifications && phone.updateChannelOff) {
                ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_UPDATE)
            }
        }

        NotificationOption("Объявления", notifyNotices, onNotifyNotices,
            "Сообщать о новых объявлениях над расписанием.", separated = true) {
            if (notifyNotices && notifications && phone.noticeChannelOff) {
                ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_NOTICES)
            }
        }

        NotificationOption("Сообщать о сбоях сервера", notifyServer, onNotifyServer,
            "Если расписание не обновляется дольше двух часов.", separated = true) {
            if (notifyServer && notifications && phone.serverChannelOff) {
                ChannelOff(ru.whensclass.notify.Notifications.CHANNEL_SERVER)
            }
        }
    }
}

@Composable
private fun NotificationOption(
    label: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    hint: String,
    separated: Boolean = false,
    content: @Composable () -> Unit,
) {
    if (separated) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    Column(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
        SwitchRow(label, checked, onCheckedChange, hint = hint, verticalPadding = 6.dp)
        content()
    }
}

@Composable
private fun NotificationTiming(visible: Boolean, label: String, spoken: String, onOpen: () -> Unit) {
    AnimatedVisibility(
        visible = visible,
        enter = expandVertically(tween(220), expandFrom = Alignment.Top) + fadeIn(tween(150)),
        exit = shrinkVertically(tween(220), shrinkTowards = Alignment.Top) + fadeOut(tween(110)),
    ) {
        ActionButton(label, onOpen, modifier = Modifier.padding(start = 12.dp, bottom = 5.dp),
            top = 2.dp, side = 12.dp, spoken = spoken)
    }
}

/** Раздел «Версия»: установленная, вышедшая и проверка обновлений. */
@Composable
internal fun VersionSection(
    update: ReleaseDto?,
    phone: ru.whensclass.notify.PhoneState,
    installing: Boolean,
    updateError: String?,
    onUpdate: () -> Unit,
    checkingUpdate: Boolean,
    updateChecked: Boolean,
    updateFailed: Boolean,
    onCheckUpdate: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Section(
        // Установленная версия — сам заголовок блока.
        "Версия ${BuildConfig.VERSION_NAME}",
        modifier = modifier,
    ) {
        if (update != null) {
            Text(
                "Вышла ${update.versionName}",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (update.notes.isNotBlank()) {
                Text(
                    update.notes,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (!phone.canInstall) {
                // Заранее: иначе системный запрос на установку из этого источника выглядит
                // подозрительно, и осторожный человек отказывает. Имя — как у этого приложения: у
                // tested своё.
                val name = androidx.compose.ui.res.stringResource(ru.whensclass.R.string.app_name)
                Text(
                    "В первый раз Android попросит разрешить «$name» установку " +
                        "приложений: так она ставит обновление самой себе. Другие " +
                        "приложения она не ставит.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }
            if (remember { Vendor.current() } == Vendor.SAMSUNG) {
                // С One UI 6.1.1 «Автоблокировка» молча запрещает установку из файлов.
                Text(
                    "Samsung может не дать поставить: тогда выключите на время " +
                        "«Настройки» → «Безопасность и конфиденциальность» → «Автоблокировка».",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }
            ActionButton(
                label = if (installing) "Обновляется…" else "Обновить приложение",
                onClick = onUpdate,
                enabled = !installing,
                modifier = Modifier.fillMaxWidth(),
            )
            updateError?.let { why ->
                Text(
                    "Не удалось: $why",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
        } else {
            // Кнопка отвечает всегда, и «не дозвонился» отдельно от «новее нет».
            if (updateChecked && !checkingUpdate) {
                Text(
                    if (updateFailed) {
                        "Проверить не вышло: сервер не ответил"
                    } else {
                        "Установлена последняя версия"
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = if (updateFailed) {
                        MaterialTheme.colorScheme.error
                    } else {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    },
                )
            }
            ActionButton(
                label = when {
                    checkingUpdate -> "Проверка…"
                    updateChecked -> "Проверить ещё раз"
                    else -> "Проверить обновления"
                },
                onClick = onCheckUpdate,
                enabled = !checkingUpdate,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

/** Разделы «Данные и ответственность» и «О приложении». */
@Composable
internal fun AboutSections(teacherMode: Boolean, loadDiagnostics: suspend () -> String) {
    // Два текста, которые читают один раз, — одной карточкой.
    Section("Данные и ответственность") {
        Text(
            (if (teacherMode) {
                "Сервер получает имя преподавателя из таблицы и номер версии приложения."
            } else {
                "Сервер получает названия выбранных групп и номер версии приложения."
            }) + " Когда открываете чужое расписание, сервер получает, чьё именно. " +
                "Всё для вашего удобства.\n\n" +
                "Для отдельной квоты запросов приложение может отправить подтверждение пакета и подписи " +
                "через Android. Сервер проверяет его и выдаёт пропуск на полчаса. " +
                "Учётной записи, аналитики и рекламы нет.\n\n" +
                // GitHub — запасной путь к новой версии, когда сервер не отвечает: он видит адрес телефона.
                "Когда сервер не отвечает, приложение спрашивает у GitHub, не вышла ли новая " +
                "версия, и берёт её оттуда: GitHub видит адрес телефона.\n\n" +
                "Что написано в таблице колледжа, то и покажет приложение: за " +
                "ошибки, замены и опоздавшие обновления автор не отвечает.\n\n" +
                "Если однажды что-то сломается, автор постарается починить, но " +
                "сроков не обещает. Пропущенная пара остаётся на вашей совести, " +
                "даже если приложение в этот момент показывало неправильно. " +
                "Сверяйтесь с таблицей, когда это важно.",
            // Тем же приглушённым, что и остальные пояснения.
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }

    Section("О приложении") {
        Text(
            "Неофициальное приложение для студентов и преподавателей НГОК.",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        var details by rememberSaveable { mutableStateOf(false) }
        val arrowAngle by animateFloatAsState(if (details) 180f else 0f, tween(220), label = "detailsArrow")
        val spacing = Arrangement.spacedBy(6.dp)
        Column(Modifier.padding(top = 8.dp), verticalArrangement = spacing) {
            Row(horizontalArrangement = spacing) {
                LinkButton("Новости в Telegram", CHANNEL_URL, Modifier.weight(1f))
                LinkButton("Новости ВКонтакте", VK_URL, Modifier.weight(1f))
            }
            Row(horizontalArrangement = spacing) {
                LinkButton("Сайт", "https://kogda-para-nsk.ru", Modifier.weight(1f))
                LinkButton("Написать автору", "https://t.me/toomonn", Modifier.weight(1f))
            }
            ShareButton(Modifier.fillMaxWidth())
            TextButton(
                onClick = { details = !details },
                modifier = Modifier.fillMaxWidth().semantics {
                    stateDescription = if (details) "Раскрыто" else "Свёрнуто"
                },
            ) {
                Text("Код и диагностика", Modifier.weight(1f))
                Icon(Icons.Default.KeyboardArrowDown, null, Modifier.rotate(arrowAngle))
            }
            AnimatedVisibility(
                visible = details,
                enter = expandVertically(tween(260), expandFrom = Alignment.Top) + fadeIn(tween(140, delayMillis = 35)),
                exit = shrinkVertically(tween(240), shrinkTowards = Alignment.Top) + fadeOut(tween(120)),
            ) {
                Column(verticalArrangement = spacing) {
                    Row(horizontalArrangement = spacing) {
                        LinkButton("Исходный код", "https://github.com/tomon-one/kogda-para", Modifier.weight(1f))
                        LinkButton("GitHub автора", "https://github.com/tomon-one", Modifier.weight(1f))
                    }
                    ReportLink(loadDiagnostics, modifier = Modifier.fillMaxWidth(), asButton = true)
                }
            }
        }
        Text(
            "Создано Tomon",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 12.dp),
        )
        Text(
            "Собрано задолго до рассвета",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
