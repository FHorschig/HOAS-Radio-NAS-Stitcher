package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Schedule
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBg
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import kotlinx.coroutines.launch
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastContentMode
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramSlotInput
import uniffi.radio_core.RadioTimeWindow
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.Source
import uniffi.radio_core.SourceInput
import uniffi.radio_core.SourceType

internal fun parseEditorTimeMinutes(text: String): Int? {
    val parts = text.trim().split(":")
    if (parts.size != 2) return null
    val h = parts[0].toIntOrNull() ?: return null
    val m = parts[1].toIntOrNull() ?: return null
    if (h == 24 && m == 0) return 1440
    if (h !in 0..23 || m !in 0..59) return null
    return h * 60 + m
}

fun formatRadioWindowSummary(strings: AppStrings, win: RadioTimeWindow): String {
    val range = "${formatEditorMinutes(win.startMinute)}–${formatEditorMinutes(win.endMinute)}"
    val repeat = when {
        !win.repeatHourly -> ""
        win.repeatUntilMinute != null ->
            ", ${strings.windowHourlyUntil} ${formatEditorMinutes(win.repeatUntilMinute!!)}"
        else -> ", ${strings.windowHourly}"
    }
    val sortedDays = win.weekdays.sorted().distinct()
    val days = if (sortedDays == listOf(0, 1, 2, 3, 4, 5, 6)) {
        strings.daysDaily
    } else {
        sortedDays.mapNotNull { strings.weekdayShort.getOrNull(it) }.joinToString(", ")
    }
    return "$range$repeat · $days"
}

fun formatContentSummary(
    strings: AppStrings,
    item: Source,
    sourceById: Map<String, Source>,
): String {
    val parentName = item.parentSourceId?.let { sourceById[it]?.name }
    val cfg = item.contentConfig
    val detail = when (item.sourceType) {
        SourceType.RADIO -> {
            val win = cfg?.radioWindow
            if (win != null) formatRadioWindowSummary(strings, win) else strings.radioWindowAlways
        }

        SourceType.PODCAST -> {
            val base = if (cfg?.podcastMode == PodcastContentMode.EPISODES) {
                "${cfg.episodeGuids.size} ${strings.episodesSelectedCount}"
            } else {
                val ageLabel = when (item.podcastAgeFilter) {
                    PodcastAgeFilter.ALL -> strings.ageAll
                    PodcastAgeFilter.TODAY -> strings.ageToday
                    PodcastAgeFilter.THIS_WEEK -> strings.ageThisWeek
                    PodcastAgeFilter.THIS_MONTH -> strings.ageThisMonth
                    PodcastAgeFilter.THIS_YEAR -> strings.ageThisYear
                }
                val orderLabel = if (item.podcastOrder == PodcastOrder.OLDEST_FIRST) {
                    strings.oldestFirst
                } else {
                    strings.newestFirst
                }
                "$ageLabel · $orderLabel"
            }
            if (cfg?.precacheEpisodes == true) "$base · ${strings.precacheBadge}" else base
        }

        SourceType.FILE -> {
            val dCount = cfg?.selectedDirs?.size ?: 0
            val fCount = cfg?.selectedFiles?.size ?: 0
            val exCount = cfg?.excludedFiles?.size ?: 0
            buildString {
                append("$dCount dirs, $fCount files")
                if (exCount > 0) append(" (-$exCount)")
            }
        }
    }
    return if (!parentName.isNullOrBlank()) "$parentName · $detail" else detail
}

fun buildQuickSlotFromContent(content: Source, sortOrder: Int): ProgramSlotInput {
    val win = content.contentConfig?.radioWindow
    return ProgramSlotInput(
        id = null,
        name = content.name,
        enabled = true,
        selectionMode = SelectionMode.QUEUE,
        startMinute = win?.startMinute ?: 420,
        endMinute = win?.endMinute ?: 430,
        repeatHourly = win?.repeatHourly ?: false,
        repeatUntilMinute = if (win?.repeatHourly == true) win.repeatUntilMinute else null,
        weekdays = (win?.weekdays ?: listOf(0, 1, 2, 3, 4, 5, 6)).sorted(),
        softEnd = true,
        sourceFillModes = if (content.sourceType == SourceType.PODCAST) {
            mapOf(content.id to uniffi.radio_core.PodcastFillMode.NEXT_SOURCE)
        } else {
            emptyMap()
        },
        sortOrder = sortOrder,
        sourceIds = listOf(content.id),
    )
}

private fun emptyContentConfig(): ContentConfig = ContentConfig(
    radioWindow = null,
    podcastMode = null,
    episodeGuids = emptyList(),
    selectedDirs = emptyList(),
    selectedFiles = emptyList(),
    excludedFiles = emptyList(),
    precacheEpisodes = false,
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ContentScreen(
    strings: AppStrings,
    allSources: List<Source>,
    preselectedParentId: String?,
    onConsumePreselectedParent: () -> Unit,
    onCreate: (SourceInput) -> Unit,
    onUpdate: (String, SourceInput) -> Unit,
    onDelete: (String) -> Unit,
    onFetchEpisodes: suspend (Source, Boolean) -> List<EpisodeInfo>,
    onListFiles: suspend (Source, Boolean) -> List<String>,
    onQuickAddToSchedule: (Source) -> Unit,
    onPrecacheContent: (Source) -> Unit = {},
) {
    var search by remember { mutableStateOf("") }
    var filterType by remember { mutableStateOf<SourceType?>(null) }
    var addingParentId by remember { mutableStateOf<String?>(null) }
    var showCreate by remember { mutableStateOf(false) }
    var editingItem by remember { mutableStateOf<Source?>(null) }

    val rootSources = remember(allSources) { allSources.filter { it.parentSourceId == null } }
    val contents = remember(allSources) { allSources.filter { it.parentSourceId != null } }
    val sourceById = remember(allSources) { allSources.associateBy { it.id } }

    LaunchedEffect(preselectedParentId) {
        if (preselectedParentId != null && rootSources.any { it.id == preselectedParentId }) {
            addingParentId = preselectedParentId
            showCreate = true
            onConsumePreselectedParent()
        }
    }

    val filtered = remember(contents, search, filterType, sourceById) {
        val q = search.trim().lowercase()
        contents.filter { item ->
            val parentName = item.parentSourceId?.let { sourceById[it]?.name }.orEmpty().lowercase()
            (filterType == null || item.sourceType == filterType) &&
                (q.isEmpty() || item.name.lowercase().contains(q) || parentName.contains(q))
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = 12.dp, bottom = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = strings.contentHeading,
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
            )
            FilledTonalIconButton(
                enabled = rootSources.isNotEmpty(),
                onClick = {
                    addingParentId = rootSources.firstOrNull()?.id
                    showCreate = true
                },
            ) {
                Icon(Icons.Default.Add, contentDescription = strings.addContent)
            }
        }

        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            placeholder = { Text(strings.searchContentPlaceholder) },
            leadingIcon = { Icon(Icons.Default.Search, contentDescription = null) },
            trailingIcon = {
                if (search.isNotEmpty()) {
                    IconButton(onClick = { search = "" }) {
                        Icon(Icons.Default.Close, contentDescription = null)
                    }
                }
            },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        Spacer(Modifier.height(8.dp))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = filterType == null,
                onClick = { filterType = null },
                label = { Text(strings.allTypes) },
            )
            FilterChip(
                selected = filterType == SourceType.RADIO,
                onClick = { filterType = SourceType.RADIO },
                label = { Text(strings.typeRadio) },
            )
            FilterChip(
                selected = filterType == SourceType.PODCAST,
                onClick = { filterType = SourceType.PODCAST },
                label = { Text(strings.typePodcast) },
            )
            FilterChip(
                selected = filterType == SourceType.FILE,
                onClick = { filterType = SourceType.FILE },
                label = { Text(strings.typeFile) },
            )
        }

        Spacer(Modifier.height(8.dp))

        if (contents.isEmpty()) {
            Text(
                text = strings.contentEmpty,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 8.dp),
            )
        } else if (filtered.isEmpty()) {
            Text(
                text = strings.noMatchingContent,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 8.dp),
            )
        } else {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(bottom = 24.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(filtered, key = { it.id }) { item ->
                    Card(
                        modifier = Modifier.fillMaxWidth(),
                        colors = CardDefaults.cardColors(containerColor = SlateSurface),
                        border = BorderStroke(1.dp, SlateBorder),
                    ) {
                        Column(modifier = Modifier.padding(14.dp)) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                                    ) {
                                        Text(
                                            text = item.name,
                                            style = MaterialTheme.typography.titleSmall,
                                            fontWeight = FontWeight.SemiBold,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f, fill = false),
                                        )
                                        Surface(
                                            color = SkyAccent.copy(alpha = 0.18f),
                                            shape = MaterialTheme.shapes.extraSmall,
                                        ) {
                                            Text(
                                                text = strings.contentBadge,
                                                color = SkyAccent,
                                                style = MaterialTheme.typography.labelSmall,
                                                fontWeight = FontWeight.SemiBold,
                                                modifier = Modifier.padding(
                                                    horizontal = 6.dp,
                                                    vertical = 2.dp,
                                                ),
                                            )
                                        }
                                    }
                                    Spacer(Modifier.height(2.dp))
                                    val typeLabel = when (item.sourceType) {
                                        SourceType.FILE -> strings.typeFile
                                        SourceType.RADIO -> strings.typeRadio
                                        SourceType.PODCAST -> strings.typePodcast
                                    }
                                    Text(
                                        text = "$typeLabel · ${formatContentSummary(strings, item, sourceById)}",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        maxLines = 2,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    if (item.sourceType == SourceType.RADIO &&
                                        item.contentConfig?.radioWindow != null
                                    ) {
                                        IconButton(onClick = { onQuickAddToSchedule(item) }) {
                                            Icon(
                                                Icons.Default.Schedule,
                                                contentDescription = strings.quickAddSchedule,
                                                tint = SkyAccent,
                                            )
                                        }
                                    }
                                    if (item.sourceType == SourceType.PODCAST &&
                                        item.contentConfig?.precacheEpisodes == true
                                    ) {
                                        IconButton(onClick = { onPrecacheContent(item) }) {
                                            Icon(
                                                Icons.Default.Download,
                                                contentDescription = strings.precacheNow,
                                                tint = SkyAccent,
                                            )
                                        }
                                    }
                                    IconButton(onClick = { editingItem = item }) {
                                        Icon(Icons.Default.Edit, contentDescription = strings.edit)
                                    }
                                    IconButton(onClick = { onDelete(item.id) }) {
                                        Icon(
                                            Icons.Default.Delete,
                                            contentDescription = strings.delete,
                                            tint = RoseErr,
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showCreate && rootSources.isNotEmpty()) {
        ContentEditorDialog(
            strings = strings,
            title = strings.addContent,
            initial = null,
            initialParentId = addingParentId ?: rootSources.first().id,
            rootSources = rootSources,
            onFetchEpisodes = onFetchEpisodes,
            onListFiles = onListFiles,
            onDismiss = {
                showCreate = false
                addingParentId = null
            },
            onConfirm = { input ->
                showCreate = false
                addingParentId = null
                onCreate(input)
            },
        )
    }

    editingItem?.let { existing ->
        ContentEditorDialog(
            strings = strings,
            title = strings.editContent,
            initial = existing,
            initialParentId = existing.parentSourceId ?: rootSources.firstOrNull()?.id.orEmpty(),
            rootSources = rootSources,
            onFetchEpisodes = onFetchEpisodes,
            onListFiles = onListFiles,
            onDismiss = { editingItem = null },
            onConfirm = { input ->
                editingItem = null
                onUpdate(existing.id, input)
            },
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ContentEditorDialog(
    strings: AppStrings,
    title: String,
    initial: Source?,
    initialParentId: String,
    rootSources: List<Source>,
    onFetchEpisodes: suspend (Source, Boolean) -> List<EpisodeInfo>,
    onListFiles: suspend (Source, Boolean) -> List<String>,
    onDismiss: () -> Unit,
    onConfirm: (SourceInput) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf(initial?.name.orEmpty()) }
    var parentId by remember { mutableStateOf(initialParentId) }
    var parentMenuOpen by remember { mutableStateOf(false) }

    val parentSource = remember(rootSources, parentId) {
        rootSources.firstOrNull { it.id == parentId } ?: rootSources.firstOrNull()
    }
    val activeType = parentSource?.sourceType ?: initial?.sourceType ?: SourceType.RADIO

    // Radio window state
    val initWin = initial?.contentConfig?.radioWindow
    var useWindow by remember { mutableStateOf(initWin != null || (initial == null && activeType == SourceType.RADIO)) }
    var startText by remember { mutableStateOf(formatEditorMinutes(initWin?.startMinute ?: 420)) }
    var endText by remember { mutableStateOf(formatEditorMinutes(initWin?.endMinute ?: 430)) }
    var repeatHourly by remember { mutableStateOf(initWin?.repeatHourly ?: false) }
    var repeatUntilText by remember {
        mutableStateOf(initWin?.repeatUntilMinute?.let(::formatEditorMinutes).orEmpty())
    }
    val selectedDays = remember {
        mutableStateListOf<Int>().apply {
            addAll(initWin?.weekdays ?: listOf(0, 1, 2, 3, 4, 5, 6))
        }
    }

    // Podcast state
    var podcastMode by remember {
        mutableStateOf(initial?.contentConfig?.podcastMode ?: PodcastContentMode.FILTER)
    }
    var podcastOrder by remember {
        mutableStateOf(initial?.podcastOrder ?: PodcastOrder.NEWEST_FIRST)
    }
    var podcastAge by remember {
        mutableStateOf(initial?.podcastAgeFilter ?: PodcastAgeFilter.ALL)
    }
    val selectedGuids = remember {
        mutableStateListOf<String>().apply {
            addAll(initial?.contentConfig?.episodeGuids.orEmpty())
        }
    }
    var episodes by remember { mutableStateOf<List<EpisodeInfo>>(emptyList()) }
    var loadingEpisodes by remember { mutableStateOf(false) }
    var episodeSearch by remember { mutableStateOf("") }
    var precacheEpisodes by remember {
        mutableStateOf(initial?.contentConfig?.precacheEpisodes ?: false)
    }

    // Music state
    var musicFiles by remember { mutableStateOf<List<String>>(emptyList()) }
    var loadingFiles by remember { mutableStateOf(false) }
    var musicSelection by remember {
        mutableStateOf(
            MusicSelectionState(
                selectedDirs = initial?.contentConfig?.selectedDirs.orEmpty().toSet(),
                selectedFiles = initial?.contentConfig?.selectedFiles.orEmpty().toSet(),
                excludedFiles = initial?.contentConfig?.excludedFiles.orEmpty().toSet(),
            )
        )
    }

    var showDiscardConfirm by remember { mutableStateOf(false) }

    fun loadEpisodes(src: Source, bypassCache: Boolean) {
        loadingEpisodes = true
        scope.launch {
            episodes = runCatching { onFetchEpisodes(src, bypassCache) }.getOrDefault(emptyList())
            loadingEpisodes = false
        }
    }

    fun loadFiles(src: Source, forceRefresh: Boolean) {
        loadingFiles = true
        scope.launch {
            musicFiles = runCatching { onListFiles(src, forceRefresh) }.getOrDefault(emptyList())
            loadingFiles = false
        }
    }

    LaunchedEffect(parentSource?.id, activeType, podcastMode) {
        val src = parentSource ?: return@LaunchedEffect
        when (activeType) {
            SourceType.PODCAST -> {
                if (podcastMode == PodcastContentMode.EPISODES) {
                    loadEpisodes(src, bypassCache = false)
                }
            }

            SourceType.FILE -> loadFiles(src, forceRefresh = false)
            SourceType.RADIO -> Unit
        }
    }

    fun buildCurrentConfig(): Pair<Boolean, ContentConfig> {
        return when (activeType) {
            SourceType.RADIO -> {
                if (!useWindow) {
                    true to emptyContentConfig()
                } else {
                    val sMin = parseEditorTimeMinutes(startText)
                    val eMin = parseEditorTimeMinutes(endText)
                    val untilMin = if (repeatHourly && repeatUntilText.isNotBlank()) {
                        parseEditorTimeMinutes(repeatUntilText)
                    } else {
                        null
                    }
                    val untilValid = !repeatHourly || repeatUntilText.isBlank() ||
                        (untilMin != null && sMin != null && untilMin in sMin..1440)
                    val valid = sMin != null && eMin != null &&
                        sMin in 0..1439 && eMin > sMin && eMin <= 1440 &&
                        (!repeatHourly || (eMin - sMin) <= 60) &&
                        untilValid &&
                        selectedDays.isNotEmpty()
                    val win = if (sMin != null && eMin != null) {
                        RadioTimeWindow(
                            startMinute = sMin,
                            endMinute = eMin,
                            repeatHourly = repeatHourly,
                            repeatUntilMinute = if (repeatHourly) untilMin else null,
                            weekdays = selectedDays.sorted(),
                        )
                    } else {
                        null
                    }
                    valid to emptyContentConfig().copy(radioWindow = win)
                }
            }

            SourceType.PODCAST -> {
                val cfg = emptyContentConfig().copy(
                    podcastMode = podcastMode,
                    episodeGuids = if (podcastMode == PodcastContentMode.EPISODES) {
                        selectedGuids.distinct()
                    } else {
                        emptyList()
                    },
                    precacheEpisodes = precacheEpisodes,
                )
                true to cfg
            }

            SourceType.FILE -> {
                val cfg = emptyContentConfig().copy(
                    selectedDirs = musicSelection.selectedDirs.sorted(),
                    selectedFiles = musicSelection.selectedFiles.sorted(),
                    excludedFiles = musicSelection.excludedFiles.sorted(),
                )
                true to cfg
            }
        }
    }

    val baselineConfig = remember(initial, initialParentId, rootSources) {
        if (initial != null) {
            initial.contentConfig ?: emptyContentConfig()
        } else {
            val initParentType = rootSources.firstOrNull { it.id == initialParentId }?.sourceType
            when (initParentType) {
                SourceType.RADIO -> emptyContentConfig().copy(
                    radioWindow = RadioTimeWindow(
                        startMinute = 420,
                        endMinute = 430,
                        repeatHourly = false,
                        repeatUntilMinute = null,
                        weekdays = listOf(0, 1, 2, 3, 4, 5, 6),
                    )
                )

                SourceType.PODCAST -> emptyContentConfig().copy(
                    podcastMode = PodcastContentMode.FILTER,
                )

                else -> emptyContentConfig()
            }
        }
    }

    val (configValid, currentConfig) = buildCurrentConfig()
    val formValid = name.isNotBlank() && parentSource != null && configValid
    val dirty = isContentDraftDirty(
        initialName = initial?.name.orEmpty(),
        initialParentId = initialParentId,
        initialOrder = initial?.podcastOrder ?: PodcastOrder.NEWEST_FIRST,
        initialAge = initial?.podcastAgeFilter ?: PodcastAgeFilter.ALL,
        initialConfig = baselineConfig,
        name = name,
        parentId = parentId,
        order = podcastOrder,
        age = podcastAge,
        config = currentConfig,
    )
    val requestClose = {
        if (dirty) showDiscardConfirm = true else onDismiss()
    }

    AlertDialog(
        onDismissRequest = requestClose,
        title = { Text(title) },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(strings.contentParent, style = MaterialTheme.typography.labelLarge)
                Box(modifier = Modifier.fillMaxWidth()) {
                    OutlinedButton(
                        enabled = initial == null,
                        onClick = { parentMenuOpen = true },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        val label = parentSource?.let { src ->
                            val typeTag = when (src.sourceType) {
                                SourceType.RADIO -> strings.typeRadio
                                SourceType.PODCAST -> strings.typePodcast
                                SourceType.FILE -> strings.typeFile
                            }
                            "${src.name} ($typeTag)"
                        }.orEmpty()
                        Text(
                            text = label,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f),
                        )
                        if (initial == null) {
                            Icon(Icons.Default.ArrowDropDown, contentDescription = null)
                        }
                    }
                    DropdownMenu(
                        expanded = parentMenuOpen,
                        onDismissRequest = { parentMenuOpen = false },
                    ) {
                        rootSources.forEach { src ->
                            val typeTag = when (src.sourceType) {
                                SourceType.RADIO -> strings.typeRadio
                                SourceType.PODCAST -> strings.typePodcast
                                SourceType.FILE -> strings.typeFile
                            }
                            DropdownMenuItem(
                                text = { Text("${src.name} ($typeTag)") },
                                onClick = {
                                    parentId = src.id
                                    parentMenuOpen = false
                                    useWindow = src.sourceType == SourceType.RADIO
                                    selectedGuids.clear()
                                    musicSelection = MusicSelectionState()
                                },
                            )
                        }
                    }
                }

                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text(strings.contentName) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )

                when (activeType) {
                    SourceType.RADIO -> {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(strings.radioWindowEnable)
                            Switch(checked = useWindow, onCheckedChange = { useWindow = it })
                        }
                        if (useWindow) {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                TimePickerField(
                                    label = strings.startTime,
                                    valueText = startText,
                                    onTimeSelected = { startText = it },
                                    strings = strings,
                                    modifier = Modifier.weight(1f),
                                )
                                TimePickerField(
                                    label = strings.endTime,
                                    valueText = endText,
                                    onTimeSelected = { endText = it },
                                    strings = strings,
                                    allowMidnightEnd = true,
                                    modifier = Modifier.weight(1f),
                                )
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(strings.repeatHourly)
                                Switch(
                                    checked = repeatHourly,
                                    onCheckedChange = { repeatHourly = it },
                                )
                            }
                            if (repeatHourly) {
                                TimePickerField(
                                    label = strings.radioRepeatUntil,
                                    valueText = repeatUntilText,
                                    onTimeSelected = { repeatUntilText = it },
                                    strings = strings,
                                    modifier = Modifier.fillMaxWidth(),
                                    optional = true,
                                    onClear = { repeatUntilText = "" },
                                )
                                val uMin = parseEditorTimeMinutes(repeatUntilText)
                                val sMin = parseEditorTimeMinutes(startText)
                                if (repeatUntilText.isNotBlank() &&
                                    (uMin == null || sMin == null || uMin !in sMin..1440)
                                ) {
                                    Text(
                                        text = strings.slotUntilInvalid,
                                        style = MaterialTheme.typography.bodySmall,
                                        color = RoseErr,
                                    )
                                }
                            }
                            Text(strings.weekdaysLabel, style = MaterialTheme.typography.labelLarge)
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                strings.weekdayShort.forEachIndexed { dayIdx, label ->
                                    val active = dayIdx in selectedDays
                                    FilterChip(
                                        selected = active,
                                        onClick = {
                                            if (active) selectedDays.remove(dayIdx)
                                            else selectedDays.add(dayIdx)
                                        },
                                        label = { Text(label) },
                                    )
                                }
                            }
                            currentConfig.radioWindow?.takeIf { configValid }?.let { previewWin ->
                                Text(
                                    text = formatRadioWindowSummary(strings, previewWin),
                                    style = MaterialTheme.typography.labelMedium,
                                    color = SkyAccent,
                                )
                            }
                        }
                    }

                    SourceType.PODCAST -> {
                        Text(strings.podcastContentMode, style = MaterialTheme.typography.labelLarge)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            FilterChip(
                                selected = podcastMode == PodcastContentMode.FILTER,
                                onClick = { podcastMode = PodcastContentMode.FILTER },
                                label = { Text(strings.podcastModeFilter) },
                            )
                            FilterChip(
                                selected = podcastMode == PodcastContentMode.EPISODES,
                                onClick = { podcastMode = PodcastContentMode.EPISODES },
                                label = { Text(strings.podcastModeEpisodes) },
                            )
                        }

                        Text(strings.podcastOrder, style = MaterialTheme.typography.labelLarge)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilterChip(
                                selected = podcastOrder == PodcastOrder.NEWEST_FIRST,
                                onClick = { podcastOrder = PodcastOrder.NEWEST_FIRST },
                                label = { Text(strings.newestFirst) },
                            )
                            FilterChip(
                                selected = podcastOrder == PodcastOrder.OLDEST_FIRST,
                                onClick = { podcastOrder = PodcastOrder.OLDEST_FIRST },
                                label = { Text(strings.oldestFirst) },
                            )
                        }

                        if (podcastMode == PodcastContentMode.FILTER) {
                            Text(strings.podcastAge, style = MaterialTheme.typography.labelLarge)
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                listOf(
                                    PodcastAgeFilter.ALL to strings.ageAll,
                                    PodcastAgeFilter.TODAY to strings.ageToday,
                                    PodcastAgeFilter.THIS_WEEK to strings.ageThisWeek,
                                    PodcastAgeFilter.THIS_MONTH to strings.ageThisMonth,
                                    PodcastAgeFilter.THIS_YEAR to strings.ageThisYear,
                                ).forEach { (f, label) ->
                                    FilterChip(
                                        selected = podcastAge == f,
                                        onClick = { podcastAge = f },
                                        label = { Text(label) },
                                    )
                                }
                            }
                        } else {
                            OutlinedTextField(
                                value = episodeSearch,
                                onValueChange = { episodeSearch = it },
                                placeholder = { Text(strings.searchEpisodes) },
                                leadingIcon = { Icon(Icons.Default.Search, contentDescription = null) },
                                trailingIcon = {
                                    if (episodeSearch.isNotEmpty()) {
                                        IconButton(onClick = { episodeSearch = "" }) {
                                            Icon(Icons.Default.Close, contentDescription = null)
                                        }
                                    }
                                },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    text = "${selectedGuids.size} ${strings.episodesSelectedCount}",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = SkyAccent,
                                )
                                IconButton(
                                    enabled = !loadingEpisodes && parentSource != null,
                                    onClick = {
                                        parentSource?.let { loadEpisodes(it, bypassCache = true) }
                                    },
                                ) {
                                    Icon(
                                        Icons.Default.Refresh,
                                        contentDescription = strings.refreshShort,
                                        modifier = Modifier.size(18.dp),
                                    )
                                }
                            }
                            val episodeScrollState = rememberScrollState()
                            val visibleEps = remember(episodes, episodeSearch) {
                                val q = episodeSearch.trim().lowercase()
                                if (q.isEmpty()) episodes
                                else episodes.filter { it.title.lowercase().contains(q) }
                            }
                            Surface(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .heightIn(min = 80.dp, max = 220.dp),
                                shape = MaterialTheme.shapes.small,
                                color = SlateBg,
                                border = BorderStroke(1.dp, SlateBorder),
                            ) {
                                when {
                                    loadingEpisodes -> Text(
                                        text = strings.loadingItems,
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        modifier = Modifier.padding(12.dp),
                                    )

                                    visibleEps.isEmpty() -> Text(
                                        text = strings.noEpisodesLoaded,
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        modifier = Modifier.padding(12.dp),
                                    )

                                    else -> Column(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .verticalScroll(episodeScrollState),
                                    ) {
                                        visibleEps.forEach { ep ->
                                            val checked = ep.guid in selectedGuids
                                            Row(
                                                modifier = Modifier
                                                    .fillMaxWidth()
                                                    .clickable {
                                                        if (checked) selectedGuids.remove(ep.guid)
                                                        else selectedGuids.add(ep.guid)
                                                    }
                                                    .padding(horizontal = 8.dp, vertical = 4.dp),
                                                verticalAlignment = Alignment.CenterVertically,
                                            ) {
                                                Checkbox(
                                                    checked = checked,
                                                    onCheckedChange = {
                                                        if (checked) selectedGuids.remove(ep.guid)
                                                        else selectedGuids.add(ep.guid)
                                                    },
                                                )
                                                Column(modifier = Modifier.weight(1f)) {
                                                    Text(
                                                        text = ep.title,
                                                        style = MaterialTheme.typography.bodySmall,
                                                        maxLines = 2,
                                                        overflow = TextOverflow.Ellipsis,
                                                    )
                                                    ep.publishedAt?.take(10)?.let { dateStr ->
                                                        Text(
                                                            text = dateStr,
                                                            style = MaterialTheme.typography.labelSmall,
                                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                                        )
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Spacer(modifier = Modifier.height(6.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(
                                modifier = Modifier.weight(1f),
                                verticalArrangement = Arrangement.spacedBy(2.dp),
                            ) {
                                Text(
                                    text = strings.precacheEpisodesLabel,
                                    style = MaterialTheme.typography.labelLarge,
                                )
                                Text(
                                    text = strings.precacheEpisodesHint,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            Switch(
                                checked = precacheEpisodes,
                                onCheckedChange = { precacheEpisodes = it },
                            )
                        }
                    }

                    SourceType.FILE -> {
                        MusicPlaylistTree(
                            strings = strings,
                            allFiles = musicFiles,
                            selection = musicSelection,
                            loading = loadingFiles,
                            onSelectionChange = { musicSelection = it },
                            onRefresh = parentSource?.let { src ->
                                { loadFiles(src, forceRefresh = true) }
                            },
                        )
                    }
                }
            }
        },
        confirmButton = {
            Button(
                enabled = formValid,
                onClick = {
                    val parent = parentSource ?: return@Button
                    onConfirm(
                        SourceInput(
                            name = name.trim(),
                            sourceType = parent.sourceType,
                            url = parent.url,
                            path = parent.path,
                            podcastOrder = podcastOrder,
                            podcastAgeFilter = podcastAge,
                            parentSourceId = parent.id,
                            contentConfig = currentConfig,
                        )
                    )
                },
            ) {
                Text(strings.save)
            }
        },
        dismissButton = {
            TextButton(onClick = requestClose) {
                Text(strings.cancel)
            }
        },
    )

    if (showDiscardConfirm) {
        UnsavedChangesDialog(
            strings = strings,
            onStay = { showDiscardConfirm = false },
            onDiscard = {
                showDiscardConfirm = false
                onDismiss()
            },
        )
    }
}
