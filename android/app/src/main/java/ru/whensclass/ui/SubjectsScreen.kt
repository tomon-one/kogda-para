package ru.whensclass.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import ru.whensclass.data.SubjectCatalog
import ru.whensclass.data.SubjectLine
import ru.whensclass.data.SubjectNames
import ru.whensclass.data.withoutCredit

private const val ALL_SUBJECTS = "all"
private const val UNKNOWN_SUBJECTS = "unknown"
private const val UNKNOWN_LABEL = "Без источника"

/**
 * Таблица сокращений: свои названия предметов. Свёрнутое имя пишется здесь и
 * хранится на телефоне; пустое поле — «как у службы» (короткое или полное).
 * Записывается кнопкой: человек видит, что и когда сохранилось.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun SubjectsScreen(
    catalog: SubjectCatalog,
    names: SubjectNames,
    onSave: suspend (Map<String, String?>) -> Unit,
    onBack: () -> Unit,
) {
    val subjects = catalog.lines
    val filters = remember(catalog) {
        buildMap {
            put(ALL_SUBJECTS, "Все предметы")
            putAll(catalog.sources)
            if (subjects.any { it.sourceId == null }) put(UNKNOWN_SUBJECTS, UNKNOWN_LABEL)
        }
    }
    var filter by rememberSaveable { mutableStateOf<String?>(null) }
    val selected = filter?.takeIf { it in filters } ?: catalog.sources.keys.firstOrNull() ?: ALL_SUBJECTS
    var menuOpen by remember { mutableStateOf(false) }
    val visible = remember(subjects, selected) {
        if (selected == ALL_SUBJECTS) subjects
        else subjects.filter { (it.sourceId ?: UNKNOWN_SUBJECTS) == selected }
    }
    // Правки до сохранения: кнопка внизу пишет их разом.
    var edits by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    fun saved(line: SubjectLine): String =
        line.variants.firstNotNullOfOrNull { names.custom[it]?.takeIf { text -> text.isNotBlank() } }
            ?.let(::withoutCredit).orEmpty()
    fun value(line: SubjectLine): String = edits[line.subject] ?: saved(line)
    val changed = subjects.filter { line ->
        val edit = edits[line.subject]
        edit != null && edit.trim() != saved(line).trim()
    }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val list = rememberLazyListState()
    LaunchedEffect(selected) { list.scrollToItem(0) }

    Scaffold(
        modifier = Modifier.imePadding(),
        topBar = {
            Column {
                TopAppBar(
                    title = {
                        Text(
                            "Названия предметов",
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
                        containerColor = MaterialTheme.colorScheme.background,
                    ),
                )
                if (filters.size > 2 || UNKNOWN_SUBJECTS in filters) {
                    Box(Modifier.padding(horizontal = 12.dp)) {
                        TextButton(onClick = { menuOpen = true }) {
                            Text(filters.getValue(selected), Modifier.weight(1f, fill = false))
                            Spacer(Modifier.width(6.dp))
                            Icon(Icons.Default.KeyboardArrowDown, null)
                        }
                        DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                            filters.forEach { (id, label) ->
                                DropdownMenuItem(
                                    text = { Text(label) },
                                    onClick = { filter = id; menuOpen = false },
                                )
                            }
                        }
                    }
                }
            }
        },
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            if (changed.isNotEmpty()) ActionButton(
                label = "Сохранить",
                modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                onClick = {
                    val changes = buildMap {
                        changed.forEach { line ->
                            val text = withoutCredit(value(line)).ifEmpty { null }
                            line.variants.forEach { full -> put(full, text) }
                        }
                    }
                    scope.launch {
                        onSave(changes)
                        snackbar.showSnackbar("Сохранено", duration = SnackbarDuration.Short)
                    }
                },
            )
        },
    ) { padding ->
        LazyColumn(
            state = list,
            modifier = Modifier.fillMaxSize().padding(padding),
            contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item(key = "подсказка") {
                Text(
                    "Сокращения видны только на этом телефоне. Чтобы вернуть название по умолчанию, очисти поле.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(start = 4.dp, bottom = 4.dp),
                )
            }
            if (visible.isEmpty()) {
                item(key = "пусто") {
                    Text(
                        if (selected == ALL_SUBJECTS) "В расписании выбранных групп пока нет предметов."
                        else "В этом списке пока нет предметов.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
            items(visible, key = { it.subject }) { line ->
                SubjectRow(
                    line = line,
                    source = line.sourceId?.let(catalog.sources::get) ?: UNKNOWN_LABEL,
                    fallback = line.short?.replaceFirstChar { it.uppercase() }
                        ?.takeUnless { it == line.subject } ?: "Сокращение",
                    value = value(line),
                    onChange = { edits = edits + (line.subject to it) },
                )
            }
        }
    }
}

@Composable
private fun SubjectRow(line: SubjectLine, source: String, fallback: String, value: String, onChange: (String) -> Unit) {
    val colors = MaterialTheme.colorScheme
    val fieldShape = RoundedCornerShape(10.dp)
    var focused by remember { mutableStateOf(false) }
    Surface(shape = RoundedCornerShape(16.dp), color = colors.surface) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Column {
                Text(line.subject, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
                Text(source, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
            }
            BasicTextField(
                value = value,
                onValueChange = onChange,
                singleLine = true,
                textStyle = MaterialTheme.typography.bodyMedium.copy(color = colors.onSurface),
                cursorBrush = SolidColor(colors.primary),
                modifier = Modifier.fillMaxWidth()
                    .onFocusChanged { focused = it.isFocused }
                    .semantics { contentDescription = "Сокращение для «${line.subject}»" }
                    .background(colors.surfaceVariant, fieldShape)
                    .border(1.dp, if (focused) colors.primary else colors.surfaceVariant, fieldShape)
                    .padding(horizontal = 12.dp, vertical = 11.dp),
                decorationBox = { input ->
                    Box {
                        if (value.isEmpty()) Text(fallback, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                        input()
                    }
                },
            )
        }
    }
}
