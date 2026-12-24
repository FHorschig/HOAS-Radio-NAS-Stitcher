package com.friedrichhauser.radio.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.friedrichhauser.radio.i18n.AppStrings
import com.friedrichhauser.radio.playback.MAX_MANUAL_QUEUE
import com.friedrichhauser.radio.playback.ManualQueueCatalog
import com.friedrichhauser.radio.playback.QueueCatalogFilter
import com.friedrichhauser.radio.playback.QueueCatalogItem
import com.friedrichhauser.radio.ui.theme.AmberWarn
import com.friedrichhauser.radio.ui.theme.SkyAccent
import com.friedrichhauser.radio.ui.theme.SlateBorder
import com.friedrichhauser.radio.ui.theme.SlateSurface
import kotlinx.coroutines.launch
import uniffi.radio_core.SourceType
import java.util.Locale

private const val MAX_DISPLAY_ITEMS = 120

private fun formatCatalogDur(sec: Double?): String? {
    if (sec == null || sec <= 0.0) return null
    val total = sec.toInt()
    return String.format(Locale.ROOT, "%d:%02d", total / 60, total % 60)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun QueueNowSheet(
    strings: AppStrings,
    manualCount: Int,
    onLoadCatalog: suspend (Boolean) -> List<QueueCatalogItem>,
    onQueueItem: suspend (QueueCatalogItem) -> Result<Unit>,
    onDismiss: () -> Unit,
    onLongPressSong: (QueueCatalogItem) -> Unit = {},
) {
    val scope = rememberCoroutineScope()
    var items by remember { mutableStateOf<List<QueueCatalogItem>>(emptyList()) }
    var loading by remember { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    var filter by remember { mutableStateOf(QueueCatalogFilter.ALL) }
    var statusMsg by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        loading = true
        items = runCatching { onLoadCatalog(false) }.getOrDefault(emptyList())
        loading = false
    }

    val filtered = remember(items, query, filter) {
        ManualQueueCatalog.filterCatalog(items, query, filter).take(MAX_DISPLAY_ITEMS)
    }
    val isFull = manualCount >= MAX_MANUAL_QUEUE

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = strings.queueNow,
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.weight(1f),
                )
                IconButton(
                    onClick = {
                        scope.launch {
                            loading = true
                            items = runCatching { onLoadCatalog(true) }.getOrDefault(emptyList())
                            loading = false
                        }
                    },
                    enabled = !loading,
                ) {
                    Icon(Icons.Default.Refresh, contentDescription = strings.refreshShort)
                }
                IconButton(onClick = onDismiss) {
                    Icon(Icons.Default.Close, contentDescription = strings.close)
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Surface(
                    shape = MaterialTheme.shapes.small,
                    color = if (isFull) AmberWarn.copy(alpha = 0.2f) else SkyAccent.copy(alpha = 0.16f),
                ) {
                    Text(
                        text = String.format(
                            Locale.ROOT,
                            strings.queueNowLimitFmt,
                            manualCount,
                            MAX_MANUAL_QUEUE,
                        ),
                        style = MaterialTheme.typography.labelMedium,
                        color = if (isFull) AmberWarn else SkyAccent,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                    )
                }
                statusMsg?.let { msg ->
                    Text(
                        text = msg,
                        style = MaterialTheme.typography.bodySmall,
                        color = SkyAccent,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier
                            .weight(1f, fill = false)
                            .padding(start = 8.dp),
                    )
                }
            }

            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                placeholder = { Text(strings.queueNowSearch) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(
                    selected = filter == QueueCatalogFilter.ALL,
                    onClick = { filter = QueueCatalogFilter.ALL },
                    label = { Text(strings.queueNowAll) },
                )
                FilterChip(
                    selected = filter == QueueCatalogFilter.MUSIC,
                    onClick = { filter = QueueCatalogFilter.MUSIC },
                    label = { Text(strings.typeFile) },
                )
                FilterChip(
                    selected = filter == QueueCatalogFilter.PODCAST,
                    onClick = { filter = QueueCatalogFilter.PODCAST },
                    label = { Text(strings.typePodcast) },
                )
            }

            when {
                loading -> Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(140.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    CircularProgressIndicator()
                }

                filtered.isEmpty() -> Text(
                    text = strings.queueNowEmpty,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(vertical = 20.dp),
                )

                else -> LazyColumn(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 380.dp),
                    contentPadding = PaddingValues(bottom = 28.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    itemsIndexed(
                        filtered,
                        key = { idx, it -> "$idx:${it.sourceId}:${it.filePath ?: it.episode?.guid ?: it.title}" },
                    ) { _, item ->
                        QueueCatalogRow(
                            strings = strings,
                            item = item,
                            enabled = !isFull && !busy,
                            onLongPress = { onLongPressSong(item) },
                            onAdd = {
                                scope.launch {
                                    busy = true
                                    onQueueItem(item)
                                        .onSuccess {
                                            statusMsg = String.format(
                                                Locale.ROOT,
                                                strings.queueNowAddedFmt,
                                                item.title,
                                            )
                                        }
                                        .onFailure { err ->
                                            statusMsg = if (err is uniffi.radio_core.CoreException.Conflict) {
                                                strings.queueNowFull
                                            } else {
                                                err.message ?: strings.statusError
                                            }
                                        }
                                    busy = false
                                }
                            },
                        )
                    }
                }
            }
            Spacer(Modifier.height(8.dp))
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun QueueCatalogRow(
    strings: AppStrings,
    item: QueueCatalogItem,
    enabled: Boolean,
    onLongPress: () -> Unit,
    onAdd: () -> Unit,
) {
    val canInspectSong = isTrackSongDetailsSupported(item.sourceType, item.filePath)
    val haptics = LocalHapticFeedback.current
    val typeLabel = if (item.sourceType == SourceType.PODCAST) strings.typePodcast else strings.typeFile
    val dur = formatCatalogDur(item.durationSec)
    val meta = buildString {
        append(typeLabel)
        append(" · ")
        append(item.sourceName)
        if (dur != null) append(" · $dur")
    }
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = SlateSurface),
        border = BorderStroke(1.dp, SlateBorder),
    ) {
        Row(
            modifier = (
                if (canInspectSong) {
                    Modifier.combinedClickable(
                        onClick = {},
                        onLongClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onLongPress()
                        },
                    )
                } else {
                    Modifier
                }
                )
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = item.title,
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.Medium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    text = meta,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            FilledTonalIconButton(
                onClick = onAdd,
                enabled = enabled,
                modifier = Modifier.size(38.dp),
            ) {
                Icon(
                    Icons.Default.Add,
                    contentDescription = strings.queueNow,
                    modifier = Modifier.size(18.dp),
                )
            }
        }
    }
}
