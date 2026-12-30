package ru.whensclass.ui

import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED
import android.content.pm.PackageManager.DONT_KILL_APP
import android.os.Build
import android.widget.Toast
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import ru.whensclass.R

internal enum class LauncherIcon(
    val alias: String,
    val foreground: Int,
    val background: Color,
    val nostalgia: Boolean = false,
) {
    DEFAULT("ru.whensclass.ui.MainActivity", R.drawable.ic_launcher_foreground, Color.White),
    NOSTALGIA("ru.whensclass.ui.Nostalgia", R.drawable.ic_launcher_0900_foreground, Color.White, nostalgia = true),
    DARK("ru.whensclass.ui.Dark", R.drawable.ic_launcher_dark_foreground, Color.Black),
    DARK_NOSTALGIA("ru.whensclass.ui.DarkNostalgia", R.drawable.ic_launcher_dark_0900_foreground, Color.Black, nostalgia = true);

    fun component(context: Context) = ComponentName(context, alias)
}

// Состояние ярлыков хранит сам Android, в том числе при обновлении приложения.
private fun LauncherIcon.isEnabled(context: Context): Boolean =
    when (context.packageManager.getComponentEnabledSetting(component(context))) {
        COMPONENT_ENABLED_STATE_DEFAULT -> this == LauncherIcon.DEFAULT
        COMPONENT_ENABLED_STATE_ENABLED -> true
        else -> false
    }

private fun selectedIcon(context: Context): LauncherIcon =
    LauncherIcon.entries.firstOrNull { it != LauncherIcon.DEFAULT && it.isEnabled(context) } ?: LauncherIcon.DEFAULT

internal fun notificationIcon(context: Context): Int =
    if (runCatching { selectedIcon(context).nostalgia }.getOrDefault(false)) R.drawable.ic_notification_0900
    else R.drawable.ic_notification

internal fun applyLauncherIcon(context: Context, new: LauncherIcon) {
    try {
        changeIcon(context, new)
    } catch (_: RuntimeException) {
        Toast.makeText(context, "Не удалось изменить лого", Toast.LENGTH_SHORT).show()
    }
}

private fun changeIcon(context: Context, new: LauncherIcon) {
    val pm = context.packageManager
    // После прерванной смены могут остаться включёнными сразу несколько ярлыков.
    val needsEnable = !new.isEnabled(context)
    val others = LauncherIcon.entries.filter { it != new && it.isEnabled(context) }
    if (!needsEnable && others.isEmpty()) return
    val enable = new.component(context)
    if (Build.VERSION.SDK_INT >= 33) {
        pm.setComponentEnabledSettings(
            buildList {
                if (needsEnable) add(PackageManager.ComponentEnabledSetting(enable, COMPONENT_ENABLED_STATE_ENABLED, DONT_KILL_APP))
                for (other in others) {
                    add(PackageManager.ComponentEnabledSetting(other.component(context), COMPONENT_ENABLED_STATE_DISABLED, DONT_KILL_APP))
                }
            },
        )
    } else {
        // Без атомарной смены сначала оставляем рабочий вход в приложение.
        if (needsEnable) pm.setComponentEnabledSetting(enable, COMPONENT_ENABLED_STATE_ENABLED, DONT_KILL_APP)
        try {
            for (other in others) {
                pm.setComponentEnabledSetting(other.component(context), COMPONENT_ENABLED_STATE_DISABLED, DONT_KILL_APP)
            }
        } catch (error: RuntimeException) {
            if (needsEnable && others.any { it.isEnabled(context) }) {
                pm.setComponentEnabledSetting(enable, COMPONENT_ENABLED_STATE_DISABLED, DONT_KILL_APP)
            }
            throw error
        }
    }
}

@Composable
internal fun LauncherIconPicker() {
    val activity = LocalActivity.current as? ScheduleActivity ?: return
    val current = remember(ScreenClock.resumes) { selectedIcon(activity) }
    val selected = activity.pendingIcon ?: current
    val colors = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(14.dp)
    Text("Лого приложения", style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(top = 16.dp, bottom = 8.dp))
    FlowRow(
        modifier = Modifier.fillMaxWidth().selectableGroup(),
        maxItemsInEachRow = if (scaledWidth() < 320) 1 else 2,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for (icon in LauncherIcon.entries) {
            val active = selected == icon
            Column(
                modifier = Modifier.weight(1f)
                    .clip(shape)
                    .background(if (active) colors.primary.copy(alpha = 0.1f) else colors.surfaceVariant)
                    .then(if (active) Modifier.border(1.dp, colors.primary, shape) else Modifier)
                    .selectable(selected = active, role = Role.RadioButton) {
                        activity.pendingIcon = icon
                    }
                    .padding(10.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Image(
                    painterResource(icon.foreground),
                    contentDescription = if (icon.background == Color.Black) "Чёрный фон" else "Белый фон",
                    modifier = Modifier.size(48.dp).clip(RoundedCornerShape(12.dp)).background(icon.background).scale(1.5f),
                )
                Text(
                    if (icon.nostalgia) "Ностальгия" else "Основное",
                    style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(top = 6.dp),
                )
                Text(
                    if (icon.nostalgia) "09:00" else "08:20", style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.SemiBold,
                    color = if (active) colors.primary else colors.onSurface,
                )
            }
        }
    }
    if (selected != current) {
        Text(
            "Лого изменится, когда свернёте приложение.",
            style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant,
            modifier = Modifier.padding(top = 6.dp),
        )
    }
}
