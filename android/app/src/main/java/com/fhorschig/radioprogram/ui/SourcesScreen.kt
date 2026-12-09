package com.fhorschig.radioprogram.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.PlaylistAdd
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.FileUpload
import androidx.compose.material.icons.filled.FolderOpen
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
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
import com.fhorschig.radioprogram.ui.theme.EmeraldOk
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import kotlinx.coroutines.launch
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.Source
import uniffi.radio_core.SourceInput
import uniffi.radio_core.SourceType

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SourcesScreen(
    strings: AppStrings,
    sources: List<Source>,
    formatFolderLabel: (String?) -> String,
    onPersistFolderUri: (Uri) -> Unit,
    onCreate: (SourceInput) -> Unit,
    onUpdate: (String, SourceInput) -> Unit,
    onDelete: (String) -> Unit,
    onTestSource: suspend (Source) -> Pair<Boolean, String>,
    onRescanSource: suspend (Source) -> Pair<Boolean, Int>,
    onCreateContentForSource: (Source) -> Unit = {},
    onExportSources: () -> Unit = {},
) {
    var search by remember { mutableStateOf("") }
    var filterType by remember { mutableStateOf<SourceType?>(null) }
    var editingSource by remember { mutableStateOf<Source?>(null) }
    var addingSource by remember { mutableStateOf(false) }
    var testMessage by remember { mutableStateOf<Pair<String, Pair<Boolean, String>>?>(null) }
    var rescanningId by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    val rootSources = remember(sources) { sources.filter { it.parentSourceId == null } }
    val contentCountByParent = remember(sources) {
        sources.mapNotNull { it.parentSourceId }.groupingBy { it }.eachCount()
    }

    val filtered = remember(rootSources, search, filterType) {
        val q = search.trim().lowercase()
        rootSources.filter { src ->
            (filterType == null || src.sourceType == filterType) &&
                (q.isEmpty() || src.name.lowercase().contains(q) ||
                    src.url.orEmpty().lowercase().contains(q) ||
                    src.path.orEmpty().lowercase().contains(q))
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
                text = strings.sourcesHeading,
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onExportSources) {
                    Icon(
                        Icons.Default.FileUpload,
                        contentDescription = strings.exportSources,
                    )
                }
                FilledTonalButton(onClick = { addingSource = true }) {
                    Icon(Icons.Default.Add, contentDescription = null)
                    Text(" ${strings.addSource}")
                }
            }
        }

        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            placeholder = { Text(strings.searchPlaceholder) },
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
                selected = filterType == SourceType.FILE,
                onClick = { filterType = SourceType.FILE },
                label = { Text(strings.typeFile) },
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
        }

        Spacer(Modifier.height(8.dp))

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            items(filtered, key = { it.id }) { src ->
                val childCount = contentCountByParent[src.id] ?: 0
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
                                        text = src.name,
                                        style = MaterialTheme.typography.titleSmall,
                                        fontWeight = FontWeight.SemiBold,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f, fill = false),
                                    )
                                    if (childCount > 0) {
                                        Surface(
                                            color = SkyAccent.copy(alpha = 0.18f),
                                            shape = MaterialTheme.shapes.extraSmall,
                                        ) {
                                            Text(
                                                text = "$childCount ${strings.contentCountSuffix}",
                                                color = SkyAccent,
                                                style = MaterialTheme.typography.labelSmall,
                                                modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                            )
                                        }
                                    }
                                }
                                val typeLabel = when (src.sourceType) {
                                    SourceType.FILE -> strings.typeFile
                                    SourceType.RADIO -> strings.typeRadio
                                    SourceType.PODCAST -> strings.typePodcast
                                }
                                val target = if (src.sourceType == SourceType.FILE) {
                                    val label = formatFolderLabel(src.path)
                                    label.ifBlank { strings.noFolderSelected }
                                } else {
                                    src.url.orEmpty()
                                }
                                Text(
                                    text = "$typeLabel · $target",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            Row {
                                IconButton(onClick = { onCreateContentForSource(src) }) {
                                    Icon(
                                        Icons.AutoMirrored.Filled.PlaylistAdd,
                                        contentDescription = strings.addContent,
                                        tint = SkyAccent,
                                    )
                                }
                                if (src.sourceType == SourceType.FILE) {
                                    val isScanning = rescanningId == src.id
                                    IconButton(
                                        enabled = rescanningId == null,
                                        onClick = {
                                            rescanningId = src.id
                                            scope.launch {
                                                try {
                                                    val (ok, count) = onRescanSource(src)
                                                    val summary = "${strings.rescanDone}: $count ${strings.audioFilesUnit}"
                                                    testMessage = src.id to (ok to summary)
                                                } finally {
                                                    rescanningId = null
                                                }
                                            }
                                        },
                                    ) {
                                        if (isScanning) {
                                            CircularProgressIndicator(
                                                modifier = Modifier.size(18.dp),
                                                strokeWidth = 2.dp,
                                            )
                                        } else {
                                            Icon(
                                                Icons.Default.Refresh,
                                                contentDescription = strings.rescanFolder,
                                            )
                                        }
                                    }
                                }
                                IconButton(onClick = {
                                    scope.launch {
                                        val (ok, detail) = onTestSource(src)
                                        val prefix = if (ok) strings.testOk else strings.testFailed
                                        testMessage = src.id to (ok to "$prefix: $detail")
                                    }
                                }) {
                                    Icon(Icons.Default.PlayArrow, contentDescription = strings.testSource)
                                }
                                IconButton(onClick = { editingSource = src }) {
                                    Icon(Icons.Default.Edit, contentDescription = strings.edit)
                                }
                                IconButton(onClick = { onDelete(src.id) }) {
                                    Icon(Icons.Default.Delete, contentDescription = strings.delete, tint = RoseErr)
                                }
                            }
                        }

                        if (testMessage?.first == src.id) {
                            val (ok, detail) = testMessage!!.second
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = detail,
                                color = if (ok) EmeraldOk else RoseErr,
                                style = MaterialTheme.typography.labelMedium,
                            )
                        }
                    }
                }
            }
        }
    }

    if (addingSource) {
        SourceEditorDialog(
            strings = strings,
            title = strings.addSource,
            initial = null,
            formatFolderLabel = formatFolderLabel,
            onPersistFolderUri = onPersistFolderUri,
            onRescanSource = null,
            onDismiss = { addingSource = false },
            onConfirm = { input ->
                addingSource = false
                onCreate(input)
            },
        )
    }

    editingSource?.let { src ->
        SourceEditorDialog(
            strings = strings,
            title = strings.editSource,
            initial = src,
            formatFolderLabel = formatFolderLabel,
            onPersistFolderUri = onPersistFolderUri,
            onRescanSource = if (src.sourceType == SourceType.FILE) {
                { updatedPath ->
                    onRescanSource(src.copy(path = updatedPath))
                }
            } else {
                null
            },
            onDismiss = { editingSource = null },
            onConfirm = { input ->
                editingSource = null
                onUpdate(src.id, input)
            },
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SourceEditorDialog(
    strings: AppStrings,
    title: String,
    initial: Source?,
    formatFolderLabel: (String?) -> String,
    onPersistFolderUri: (Uri) -> Unit,
    onRescanSource: (suspend (String) -> Pair<Boolean, Int>)?,
    onDismiss: () -> Unit,
    onConfirm: (SourceInput) -> Unit,
) {
    var name by remember { mutableStateOf(initial?.name.orEmpty()) }
    var type by remember { mutableStateOf(initial?.sourceType ?: SourceType.FILE) }
    var url by remember { mutableStateOf(initial?.url.orEmpty()) }
    var folderUri by remember { mutableStateOf(initial?.path.orEmpty()) }
    var order by remember { mutableStateOf(initial?.podcastOrder ?: PodcastOrder.NEWEST_FIRST) }
    var age by remember { mutableStateOf(initial?.podcastAgeFilter ?: PodcastAgeFilter.ALL) }
    var scanning by remember { mutableStateOf(false) }
    var scanResult by remember { mutableStateOf<Pair<Boolean, String>?>(null) }
    var showDiscardConfirm by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    val folderPicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocumentTree(),
    ) { uri: Uri? ->
        if (uri != null) {
            onPersistFolderUri(uri)
            folderUri = uri.toString()
            scanResult = null
            if (name.isBlank()) {
                name = formatFolderLabel(folderUri)
            }
        }
    }

    val valid = name.isNotBlank() && when (type) {
        SourceType.FILE -> true
        SourceType.RADIO, SourceType.PODCAST ->
            url.trim().startsWith("http://") || url.trim().startsWith("https://")
    }
    val dirty = isSourceDraftDirty(
        initial = initial,
        name = name,
        type = type,
        url = url,
        folderUri = folderUri,
        order = order,
        age = age,
    )
    val requestClose = {
        if (dirty) showDiscardConfirm = true else onDismiss()
    }

    AlertDialog(
        onDismissRequest = requestClose,
        title = { Text(title) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text(strings.sourceName) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    FilterChip(
                        selected = type == SourceType.FILE,
                        onClick = { type = SourceType.FILE },
                        label = { Text(strings.typeFile) },
                    )
                    FilterChip(
                        selected = type == SourceType.RADIO,
                        onClick = { type = SourceType.RADIO },
                        label = { Text(strings.typeRadio) },
                    )
                    FilterChip(
                        selected = type == SourceType.PODCAST,
                        onClick = { type = SourceType.PODCAST },
                        label = { Text(strings.typePodcast) },
                    )
                }

                if (type == SourceType.FILE) {
                    Text(strings.sourceFolder, style = MaterialTheme.typography.labelLarge)
                    val label = formatFolderLabel(folderUri).ifBlank { strings.noFolderSelected }
                    Text(
                        text = label,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    OutlinedButton(
                        onClick = { folderPicker.launch(null) },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Icon(Icons.Default.FolderOpen, contentDescription = null)
                        Text(" ${strings.pickFolder}")
                    }
                    if (onRescanSource != null && folderUri.isNotBlank()) {
                        OutlinedButton(
                            enabled = !scanning,
                            onClick = {
                                scanning = true
                                scope.launch {
                                    try {
                                        val (ok, count) = onRescanSource(folderUri)
                                        scanResult = ok to "${strings.rescanDone}: $count ${strings.audioFilesUnit}"
                                    } finally {
                                        scanning = false
                                    }
                                }
                            },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(Icons.Default.Refresh, contentDescription = null)
                            Text(" ${if (scanning) strings.rescanning else strings.rescanFolder}")
                        }
                        scanResult?.let { (ok, msg) ->
                            Text(
                                text = msg,
                                color = if (ok) EmeraldOk else RoseErr,
                                style = MaterialTheme.typography.labelMedium,
                            )
                        }
                    }
                } else {
                    OutlinedTextField(
                        value = url,
                        onValueChange = { url = it },
                        label = { Text(strings.sourceUrl) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }

                if (type == SourceType.PODCAST) {
                    Text(strings.podcastOrder, style = MaterialTheme.typography.labelLarge)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(
                            selected = order == PodcastOrder.NEWEST_FIRST,
                            onClick = { order = PodcastOrder.NEWEST_FIRST },
                            label = { Text(strings.newestFirst) },
                        )
                        FilterChip(
                            selected = order == PodcastOrder.OLDEST_FIRST,
                            onClick = { order = PodcastOrder.OLDEST_FIRST },
                            label = { Text(strings.oldestFirst) },
                        )
                    }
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
                                selected = age == f,
                                onClick = { age = f },
                                label = { Text(label) },
                            )
                        }
                    }
                }
            }
        },
        confirmButton = {
            Button(
                enabled = valid,
                onClick = {
                    onConfirm(
                        SourceInput(
                            name = name.trim(),
                            sourceType = type,
                            url = if (type == SourceType.FILE) null else url.trim(),
                            path = if (type == SourceType.FILE) folderUri else null,
                            podcastOrder = order,
                            podcastAgeFilter = age,
                            parentSourceId = null,
                            contentConfig = null,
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
