package ru.whensclass.ui

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.animation.core.tween
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.clip
import androidx.compose.ui.Alignment
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.background
import android.widget.Toast
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import ru.whensclass.data.ReleaseDto
import ru.whensclass.widget.ThemeChoice

private enum class SettingsPage(val title: String) {
    SCHEDULE("Расписание"),
    NOTIFICATIONS("Уведомления"),
    APP("Приложение"),
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    groupName: String?,
    /** Остальные выбранные группы по порядку — их пары на экране рядом со своими. */
    extraGroups: List<ru.whensclass.data.ExtraGroup> = emptyList(),
    /** Подгруппы своей группы, которых ещё нет среди выбранных и которые влезают. */
    subgroups: List<ru.whensclass.data.GroupDto> = emptyList(),
    /** Короткие названия предметов и своя таблица сокращений. */
    shortSubjects: Boolean = false,
    onShortSubjects: (Boolean) -> Unit = {},
    onSubjects: () -> Unit = {},
    teacherMode: Boolean,
    theme: ThemeChoice,
    update: ReleaseDto?,
    installing: Boolean,
    notifyBefore: Int,
    notifyEnabled: Boolean,
    notifyChanges: Boolean,
    notifyUpdates: Boolean,
    notifyNotices: Boolean,
    notifyServer: Boolean = true,
    notifyGroupsGone: Boolean = true,
    /** Вечерняя сводка: минута дня, 0 — выключена. */
    digestMinutes: Int = 0,
    onDigest: (Boolean) -> Unit = {},
    onDigestTime: (Int) -> Unit = {},
    exactAlarms: Boolean,
    notifications: Boolean,
    /** Что телефон делает с приложением помимо его настроек. */
    phone: ru.whensclass.notify.PhoneState = ru.whensclass.notify.PhoneState(),
    onNotifyBefore: (Int) -> Unit,
    onNotifyEnabled: (Boolean) -> Unit,
    onNotifyChanges: (Boolean) -> Unit,
    onNotifyUpdates: (Boolean) -> Unit,
    onNotifyNotices: (Boolean) -> Unit,
    onNotifyServer: (Boolean) -> Unit = {},
    onNotifyGroupsGone: (Boolean) -> Unit = {},
    focusUpdate: Boolean,
    /** Прокрутили к «Версии» — больше не нужно. */
    onUpdateFocused: () -> Unit = {},
    checkingUpdate: Boolean,
    updateChecked: Boolean,
    updateFailed: Boolean,
    updateError: String?,
    onCheckUpdate: () -> Unit,
    onTheme: (ThemeChoice) -> Unit,
    /** «Стекло»: свет за экраном и прозрачные поверхности. */
    glow: Boolean = false,
    onGlow: (Boolean) -> Unit = {},
    /** «Vice» — временная тема заката. Пока она работает, «Стекло» не применяется. */
    vice: Boolean = false,
    onVice: (Boolean) -> Unit = {},
    rowStays: Boolean = false,
    onRowStays: (Boolean) -> Unit = {},
    /** Компактный вид: null — не выбирали, решает ширина экрана. */
    compact: Boolean? = null,
    onCompact: (Boolean) -> Unit = {},
    showAnthem: Boolean = false,
    onShowAnthem: (Boolean) -> Unit = {},
    onChangeGroup: () -> Unit,
    onAddGroup: () -> Unit = {},
    onAddSubgroup: (ru.whensclass.data.GroupDto) -> Unit = {},
    onRemoveGroup: (String) -> Unit = {},
    onUpdate: () -> Unit,
    loadDiagnostics: suspend () -> String,
    /** Таблица колледжа — к своей колонке на сегодня. Null, пока сервер не назвал адрес. */
    sheetUrl: () -> String?,
    onBack: () -> Unit,
) {
    var askMinutes by rememberSaveable { mutableStateOf(false) }
    if (askMinutes) {
        ReminderDialog(
            current = notifyBefore,
            onDismiss = { askMinutes = false },
            onPick = {
                onNotifyBefore(it)
                askMinutes = false
            },
        )
    }
    var askDigest by rememberSaveable { mutableStateOf(false) }
    if (askDigest) {
        DigestTimeDialog(
            current = digestMinutes.takeIf { it > 0 } ?: ru.whensclass.notify.Digest.DEFAULT,
            onDismiss = { askDigest = false },
            onPick = {
                onDigestTime(it)
                askDigest = false
            },
        )
    }

    var page by rememberSaveable { mutableStateOf(if (focusUpdate) SettingsPage.APP else SettingsPage.SCHEDULE) }
    val scheduleScroll = rememberScrollState()
    val notificationsScroll = rememberScrollState()
    val appScroll = rememberScrollState()
    val pageStates = rememberSaveableStateHolder()
    LaunchedEffect(focusUpdate) {
        if (focusUpdate) {
            page = SettingsPage.APP
            appScroll.scrollTo(0)
            onUpdateFocused()
        }
    }

    Scaffold(
        containerColor = Color.Transparent,
        topBar = {
            Column(Modifier.background(MaterialTheme.colorScheme.background)) {
                TopAppBar(
                    title = {
                        Text(
                            "Настройки",
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.Bold,
                        )
                    },
                    navigationIcon = {
                        IconButton(onClick = onBack) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Назад")
                        }
                    },
                    colors = TopAppBarDefaults.topAppBarColors(
                        containerColor = Color.Transparent,
                    ),
                )
                Segmented(
                    options = SettingsPage.entries.map { it.title to it },
                    separateTabs = true,
                    selected = page,
                    onPick = { page = it },
                    modifier = Modifier.padding(horizontal = 12.dp).padding(bottom = 4.dp),
                )
            }
        },
    ) { padding ->
        AnimatedContent(
            targetState = page,
            modifier = Modifier.fillMaxSize().padding(padding),
            transitionSpec = { fadeIn(tween(100)) togetherWith fadeOut(tween(70)) },
            label = "settings page",
        ) { target ->
            val scroll = when (target) {
                SettingsPage.SCHEDULE -> scheduleScroll
                SettingsPage.NOTIFICATIONS -> notificationsScroll
                SettingsPage.APP -> appScroll
            }
            pageStates.SaveableStateProvider(target.name) {
                Column(
                    Modifier.fillMaxSize().verticalScroll(scroll).padding(horizontal = 12.dp, vertical = 4.dp),
                ) {
                    when (target) {
                        SettingsPage.SCHEDULE -> {
                            Section("Исходная таблица") {
                                Text(
                                    "На экране расписание обновляется при открытии и по графику сервера с 06:00 до полуночи по Новосибирску. " +
                                        "В фоне — примерно раз в час, а также за 20 минут до пары и в начале. Android может задержать проверку.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                // Постоянное место для ссылки: её хотят и в обычный день — сверить, посмотреть соседей.
                                val context = LocalContext.current
                                ActionButton(
                                    label = "Открыть таблицу колледжа",
                                    modifier = Modifier.fillMaxWidth(),
                                    onClick = {
                                        val url = sheetUrl()
                                        if (url == null) {
                                            Toast.makeText(context, "Адрес таблицы ещё не получен от сервера", Toast.LENGTH_SHORT).show()
                                        } else {
                                            openLink(context, url)
                                        }
                                    },
                                )
                            }

                            GroupSection(
                                teacherMode = teacherMode,
                                groupName = groupName,
                                extraGroups = extraGroups,
                                subgroups = subgroups,
                                onChangeGroup = onChangeGroup,
                                onAddGroup = onAddGroup,
                                onAddSubgroup = onAddSubgroup,
                                onRemoveGroup = onRemoveGroup,
                            )

                            Section("Названия предметов") {
                                SwitchRow(
                                    "Короткие названия предметов",
                                    shortSubjects,
                                    onShortSubjects,
                                    hint = "Короткие имена вместо длинных: например, «Алгоритмы» вместо «Основы " +
                                        "алгоритмизации и программирования».",
                                )
                                ActionButton("Таблица сокращений", onSubjects, modifier = Modifier.fillMaxWidth())
                            }
                        }
                        SettingsPage.NOTIFICATIONS -> {
                            NotificationsSection(
                                teacherMode = teacherMode,
                                extraGroups = extraGroups,
                                notifications = notifications,
                                phone = phone,
                                notifyBefore = notifyBefore,
                                onAskMinutes = { askMinutes = true },
                                notifyEnabled = notifyEnabled,
                                onNotifyEnabled = onNotifyEnabled,
                                notifyChanges = notifyChanges,
                                onNotifyChanges = onNotifyChanges,
                                notifyServer = notifyServer,
                                onNotifyServer = onNotifyServer,
                                notifyGroupsGone = notifyGroupsGone,
                                onNotifyGroupsGone = onNotifyGroupsGone,
                                digestMinutes = digestMinutes,
                                onDigest = onDigest,
                                onAskDigest = { askDigest = true },
                                notifyUpdates = notifyUpdates,
                                onNotifyUpdates = onNotifyUpdates,
                                notifyNotices = notifyNotices,
                                onNotifyNotices = onNotifyNotices,
                            )

                            Section("Перед первой парой") {
                                val colors = MaterialTheme.colorScheme
                                FlowRow(
                                    modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    verticalArrangement = Arrangement.spacedBy(4.dp),
                                    itemVerticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        "Во сколько выйти",
                                        style = MaterialTheme.typography.bodyLarge,
                                        color = colors.onSurfaceVariant,
                                    )
                                    Text(
                                        "скоро, 2027",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = colors.onSurfaceVariant,
                                        modifier = Modifier
                                            .background(colors.surfaceVariant, androidx.compose.foundation.shape.RoundedCornerShape(6.dp))
                                            .padding(horizontal = 6.dp, vertical = 2.dp),
                                    )
                                }
                                SwitchRow(
                                    "Пропускать гимн",
                                    showAnthem,
                                    onShowAnthem,
                                    hint = "Шуточная функция. Отмечает первую пару в 08:20 в главном корпусе. " +
                                        "Гимн может быть в другое время или его может не быть.",
                                )
                            }

                            BackgroundWork(phone, exactAlarms, notifyEnabled)

                        }
                        SettingsPage.APP -> {
                            VersionSection(
                                update = update,
                                phone = phone,
                                installing = installing,
                                updateError = updateError,
                                onUpdate = onUpdate,
                                checkingUpdate = checkingUpdate,
                                updateChecked = updateChecked,
                                updateFailed = updateFailed,
                                onCheckUpdate = onCheckUpdate,
                            )

                            Section("Оформление") {
                                // «Как в системе» в треть строки не влезает.
                                Segmented(
                                    options = listOf(
                                        "Системная" to ThemeChoice.SYSTEM,
                                        "Тёмная" to ThemeChoice.DARK,
                                        "Светлая" to ThemeChoice.LIGHT,
                                    ),
                                    selected = theme,
                                    onPick = onTheme,
                                )
                                if (viceOffered(ru.whensclass.widget.collegeToday())) ViceToggle(vice, onVice)
                                GlassToggle(glow, onGlow)
                                LauncherIconPicker()
                                SwitchRow(
                                    "Компактный вид",
                                    checked = compactView(compact),
                                    onCheckedChange = onCompact,
                                    hint = "Тесные карточки: время и место с преподавателем в одну строку. Включается сам, " +
                                        "если экран у́же 360 dp.",
                                )
                                SwitchRow(
                                    "Второй ряд вкладок остаётся на месте",
                                    checked = rowStays,
                                    onCheckedChange = onRowStays,
                                    hint = "Стоят, пока листаете расписание. В альбомном и компактном всё равно скрываются.",
                                )
                            }

                            PinWidgets()

                            AboutSections(teacherMode, loadDiagnostics)
                        }
                    }
                }
            }
        }
    }
}

/** Уже этого (ширина экрана в dp, делённая на шрифт) — плашка «Стекла» без картинки. */
private const val GLASS_PREVIEW_MIN_DP = 250

@Composable
private fun ThemePreviewCheck() {
    Box(
        modifier = Modifier.padding(4.dp).size(18.dp)
            .clip(androidx.compose.foundation.shape.CircleShape)
            .background(Color.Black.copy(alpha = 0.55f)),
        contentAlignment = Alignment.Center,
    ) {
        Icon(Icons.Filled.Check, contentDescription = null, tint = Color.White, modifier = Modifier.size(12.dp))
    }
}

@Composable
private fun GlassToggle(on: Boolean, onChange: (Boolean) -> Unit) {
    val dark = MaterialTheme.colorScheme.isDark
    ThemeToggle(on, onChange, "Почти как Liquid Glass на iPhone.", preview = {
        val glass = if (dark) Color.White.copy(alpha = 0.10f) else Color.White.copy(alpha = 0.75f)
        glowBackdrop(dark)
        val side = 6.dp.toPx()
        val corner = androidx.compose.ui.geometry.CornerRadius(4.dp.toPx())
        listOf(7.dp to 7.dp, 18.dp to 8.dp, 30.dp to 8.dp).forEach { (top, height) ->
            drawRoundRect(
                glass,
                topLeft = androidx.compose.ui.geometry.Offset(side, top.toPx()),
                size = androidx.compose.ui.geometry.Size(size.width - side * 2, height.toPx()),
                cornerRadius = corner,
            )
        }
    }) {
        Text("Стекло", style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun ViceToggle(on: Boolean, onChange: (Boolean) -> Unit) {
    ThemeToggle(on, onChange, "Тёплый свет города, где не бывает зимы.", preview = {
        drawRect(
            androidx.compose.ui.graphics.Brush.linearGradient(
                VICE_SUNSET,
                start = androidx.compose.ui.geometry.Offset.Zero,
                end = androidx.compose.ui.geometry.Offset(size.width, size.height),
            ),
        )
    }) {
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            Text("Vice", style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.SemiBold)
            Text(
                "до 1 января",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary,
                maxLines = 1,
                softWrap = false,
                modifier = Modifier
                    .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.12f), androidx.compose.foundation.shape.RoundedCornerShape(6.dp))
                    .padding(horizontal = 6.dp, vertical = 1.dp),
            )
        }
    }
}

@Composable
private fun ThemeToggle(
    on: Boolean,
    onChange: (Boolean) -> Unit,
    description: String,
    preview: androidx.compose.ui.graphics.drawscope.DrawScope.() -> Unit,
    title: @Composable () -> Unit,
) {
    val shape = androidx.compose.foundation.shape.RoundedCornerShape(14.dp)
    val tight = scaledWidth() < GLASS_PREVIEW_MIN_DP
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 12.dp)
            .clip(shape)
            .background(MaterialTheme.colorScheme.surfaceVariant)
            .toggleable(value = on, onValueChange = onChange, role = androidx.compose.ui.semantics.Role.Switch)
            .padding(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // При крупном шрифте оставляем ширину подписи.
        if (!tight) {
            Box(
                Modifier.size(44.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(10.dp)).drawBehind(preview),
                contentAlignment = Alignment.TopEnd,
            ) {
                if (on) ThemePreviewCheck()
            }
            Spacer(Modifier.width(12.dp))
        }
        Column(Modifier.weight(1f)) {
            title()
            Text(description, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(8.dp))
        MinimalSwitch(checked = on)
    }
}
