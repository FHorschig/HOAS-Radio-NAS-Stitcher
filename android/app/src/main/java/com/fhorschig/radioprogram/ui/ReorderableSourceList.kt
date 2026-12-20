package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DragHandle
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.AmberWarn
import com.fhorschig.radioprogram.ui.theme.EmeraldOk
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBg
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

fun reorderSourceIds(
    ids: List<String>,
    fromIndex: Int,
    toIndex: Int,
): List<String> {
    if (fromIndex !in ids.indices || toIndex !in ids.indices || fromIndex == toIndex) {
        return ids.toList()
    }
    val mutable = ids.toMutableList()
    val moved = mutable.removeAt(fromIndex)
    mutable.add(toIndex, moved)
    return mutable
}

enum class PickerScope {
    ALL,
    CONTENT,
    SOURCES,
}

fun filterPickerSources(
    sources: List<Source>,
    query: String,
    filterType: SourceType?,
    selectedIds: Set<String>,
    scope: PickerScope = PickerScope.ALL,
): List<Source> {
    val q = query.trim().lowercase()
    val byId = sources.associateBy { it.id }
    return sources
        .filter { src ->
            val scopeOk = when (scope) {
                PickerScope.ALL -> true
                PickerScope.CONTENT -> src.parentSourceId != null
                PickerScope.SOURCES -> src.parentSourceId == null
            }
            val parentName = src.parentSourceId?.let { byId[it]?.name }.orEmpty().lowercase()
            scopeOk &&
                (filterType == null || src.sourceType == filterType) &&
                (q.isEmpty() ||
                    src.name.lowercase().contains(q) ||
                    parentName.contains(q) ||
                    src.url.orEmpty().lowercase().contains(q) ||
                    src.path.orEmpty().lowercase().contains(q) ||
                    src.sourceType.name.lowercase().contains(q))
        }
        .sortedWith(
            compareBy<Source> { it.id in selectedIds }
                .thenBy { it.name.lowercase() }
        )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ReorderableSourceList(
    strings: AppStrings,
    allSources: List<Source>,
    selectedIds: MutableList<String>,
    showDefaultFallbackBadges: Boolean,
    modifier: Modifier = Modifier,
    collapsiblePicker: Boolean = false,
    initialPickerExpanded: Boolean = !collapsiblePicker,
    pickerToggleKey: Any? = Unit,
    podcastFillModes: Map<String, uniffi.radio_core.PodcastFillMode>? = null,
    onPodcastFillModeChange: ((String, uniffi.radio_core.PodcastFillMode) -> Unit)? = null,
) {
    val sourceById = remember(allSources) { allSources.associateBy { it.id } }
    var pickerExpanded by remember(pickerToggleKey, collapsiblePicker, initialPickerExpanded) {
        mutableStateOf(initialPickerExpanded)
    }
    var search by remember { mutableStateOf("") }
    var filterType by remember { mutableStateOf<SourceType?>(null) }
    var pickerScope by remember { mutableStateOf(PickerScope.ALL) }

    var draggingId by remember { mutableStateOf<String?>(null) }
    var dragOffsetY by remember { mutableFloatStateOf(0f) }
    val itemHeights = remember { mutableStateMapOf<String, Int>() }
    val rowGapPx = with(LocalDensity.current) { 6.dp.toPx() }

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (selectedIds.isEmpty()) {
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = MaterialTheme.shapes.small,
                color = SlateBg,
                border = BorderStroke(1.dp, AmberWarn.copy(alpha = 0.6f)),
            ) {
                Text(
                    text = strings.needSourceHint,
                    style = MaterialTheme.typography.bodySmall,
                    color = AmberWarn,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                )
            }
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                selectedIds.forEachIndexed { pos, id ->
                    key(id) {
                        val src = sourceById[id]
                        val isDragging = draggingId == id
                        val isDefault = showDefaultFallbackBadges && pos == 0
                        val roleText = when {
                            !showDefaultFallbackBadges -> "#${pos + 1}"
                            pos == 0 -> strings.defaultBadge
                            else -> "${strings.fallbackPrefix} $pos"
                        }
                        val roleColor = when {
                            !showDefaultFallbackBadges -> MaterialTheme.colorScheme.onSurfaceVariant
                            pos == 0 -> EmeraldOk
                            else -> AmberWarn
                        }

                        Surface(
                            modifier = Modifier
                                .fillMaxWidth()
                                .zIndex(if (isDragging) 1f else 0f)
                                .graphicsLayer {
                                    translationY = if (isDragging) dragOffsetY else 0f
                                    shadowElevation = if (isDragging) 8f else 0f
                                }
                                .onGloballyPositioned { coords ->
                                    itemHeights[id] = coords.size.height
                                },
                            shape = MaterialTheme.shapes.small,
                            color = if (isDragging) SlateSurface else SlateBg,
                            border = BorderStroke(
                                width = if (isDragging) 1.5.dp else 1.dp,
                                color = when {
                                    isDragging -> SkyAccent
                                    isDefault -> EmeraldOk.copy(alpha = 0.6f)
                                    else -> SlateBorder
                                },
                            ),
                        ) {
                            Column(modifier = Modifier.fillMaxWidth()) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(start = 4.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(40.dp)
                                        .pointerInput(id) {
                                            detectDragGestures(
                                                onDragStart = {
                                                    draggingId = id
                                                    dragOffsetY = 0f
                                                },
                                                onDragEnd = {
                                                    draggingId = null
                                                    dragOffsetY = 0f
                                                },
                                                onDragCancel = {
                                                    draggingId = null
                                                    dragOffsetY = 0f
                                                },
                                                onDrag = { change, dragAmount ->
                                                    change.consume()
                                                    dragOffsetY += dragAmount.y
                                                    while (true) {
                                                        val cur = selectedIds.indexOf(id)
                                                        if (cur < 0) break
                                                        if (dragOffsetY > 0f && cur < selectedIds.lastIndex) {
                                                            val nextId = selectedIds[cur + 1]
                                                            val stepPx = (itemHeights[nextId] ?: 96).toFloat() + rowGapPx
                                                            if (dragOffsetY >= stepPx * 0.5f) {
                                                                selectedIds[cur] = nextId
                                                                selectedIds[cur + 1] = id
                                                                dragOffsetY -= stepPx
                                                                continue
                                                            }
                                                        } else if (dragOffsetY < 0f && cur > 0) {
                                                            val prevId = selectedIds[cur - 1]
                                                            val stepPx = (itemHeights[prevId] ?: 96).toFloat() + rowGapPx
                                                            if (dragOffsetY <= -stepPx * 0.5f) {
                                                                selectedIds[cur] = prevId
                                                                selectedIds[cur - 1] = id
                                                                dragOffsetY += stepPx
                                                                continue
                                                            }
                                                        }
                                                        break
                                                    }
                                                },
                                            )
                                        },
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Icon(
                                        imageVector = Icons.Default.DragHandle,
                                        contentDescription = strings.dragToReorder,
                                        tint = if (isDragging) SkyAccent else MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }

                                Surface(
                                    color = roleColor.copy(alpha = 0.18f),
                                    shape = MaterialTheme.shapes.extraSmall,
                                ) {
                                    Text(
                                        text = roleText,
                                        color = roleColor,
                                        style = MaterialTheme.typography.labelSmall,
                                        fontWeight = FontWeight.SemiBold,
                                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                    )
                                }

                                Column(modifier = Modifier.weight(1f)) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                                    ) {
                                        Text(
                                            text = src?.name ?: id,
                                            style = MaterialTheme.typography.bodyMedium,
                                            fontWeight = FontWeight.Medium,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f, fill = false),
                                        )
                                        if (src?.parentSourceId != null) {
                                            Surface(
                                                color = SkyAccent.copy(alpha = 0.18f),
                                                shape = MaterialTheme.shapes.extraSmall,
                                            ) {
                                                Text(
                                                    text = strings.contentBadge,
                                                    color = SkyAccent,
                                                    style = MaterialTheme.typography.labelSmall,
                                                    modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp),
                                                )
                                            }
                                        }
                                    }
                                    src?.let {
                                        val subtitle = if (it.parentSourceId != null) {
                                            formatContentSummary(strings, it, sourceById)
                                        } else {
                                            sourceTypeLabel(strings, it.sourceType)
                                        }
                                        Text(
                                            text = subtitle,
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    }
                                }

                                IconButton(
                                    onClick = {
                                        val rmIdx = selectedIds.indexOf(id)
                                        if (rmIdx >= 0) selectedIds.removeAt(rmIdx)
                                        if (draggingId == id) {
                                            draggingId = null
                                            dragOffsetY = 0f
                                        }
                                    },
                                ) {
                                    Icon(
                                        imageVector = Icons.Default.Close,
                                        contentDescription = strings.delete,
                                        tint = RoseErr,
                                    )
                                }
                            }
                            if (podcastFillModes != null &&
                                onPodcastFillModeChange != null &&
                                src?.sourceType == SourceType.PODCAST
                            ) {
                                PodcastFillModeRow(
                                    strings = strings,
                                    selected = podcastFillModes[id]
                                        ?: uniffi.radio_core.PodcastFillMode.NEXT_SOURCE,
                                    onSelect = { mode -> onPodcastFillModeChange(id, mode) },
                                )
                            }
                            }
                        }
                    }
                }
            }
        }

        if (collapsiblePicker) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End,
            ) {
                FilledTonalIconButton(onClick = { pickerExpanded = !pickerExpanded }) {
                    Icon(
                        imageVector = if (pickerExpanded) Icons.Default.Close else Icons.Default.Add,
                        contentDescription = if (pickerExpanded) strings.close else strings.addSource,
                    )
                }
            }
        }

        if (!collapsiblePicker || pickerExpanded) {
            HorizontalDivider(color = SlateBorder)

            OutlinedTextField(
                value = search,
                onValueChange = { search = it },
                placeholder = { Text(strings.searchPlaceholder) },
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

            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(
                    selected = pickerScope == PickerScope.ALL,
                    onClick = { pickerScope = PickerScope.ALL },
                    label = { Text(strings.scopeAll) },
                )
                FilterChip(
                    selected = pickerScope == PickerScope.CONTENT,
                    onClick = { pickerScope = PickerScope.CONTENT },
                    label = { Text(strings.scopeContent) },
                )
                FilterChip(
                    selected = pickerScope == PickerScope.SOURCES,
                    onClick = { pickerScope = PickerScope.SOURCES },
                    label = { Text(strings.scopeSources) },
                )
            }

            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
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

            val candidates = remember(allSources, search, filterType, pickerScope, selectedIds.toList()) {
                filterPickerSources(allSources, search, filterType, selectedIds.toSet(), pickerScope)
            }

            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 180.dp),
                shape = MaterialTheme.shapes.small,
                color = SlateBg,
                border = BorderStroke(1.dp, SlateBorder),
            ) {
                if (candidates.isEmpty()) {
                    Text(
                        text = strings.noMatchingSources,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(12.dp),
                    )
                } else {
                    Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                        candidates.forEach { src ->
                            val isAdded = src.id in selectedIds
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable(enabled = !isAdded) {
                                        if (src.id !in selectedIds) {
                                            selectedIds.add(src.id)
                                        }
                                    }
                                    .padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                                    ) {
                                        Text(
                                            text = src.name,
                                            style = MaterialTheme.typography.bodyMedium,
                                            color = if (isAdded) {
                                                MaterialTheme.colorScheme.onSurfaceVariant
                                            } else {
                                                MaterialTheme.colorScheme.onSurface
                                            },
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f, fill = false),
                                        )
                                        if (src.parentSourceId != null) {
                                            Surface(
                                                color = SkyAccent.copy(alpha = 0.18f),
                                                shape = MaterialTheme.shapes.extraSmall,
                                            ) {
                                                Text(
                                                    text = strings.contentBadge,
                                                    color = SkyAccent,
                                                    style = MaterialTheme.typography.labelSmall,
                                                    modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp),
                                                )
                                            }
                                        }
                                    }
                                    val subtitle = if (src.parentSourceId != null) {
                                        "${sourceTypeLabel(strings, src.sourceType)} · ${formatContentSummary(strings, src, sourceById)}"
                                    } else {
                                        sourceTypeLabel(strings, src.sourceType)
                                    }
                                    Text(
                                        text = subtitle,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                if (isAdded) {
                                    Icon(
                                        imageVector = Icons.Default.Check,
                                        contentDescription = strings.addedBadge,
                                        tint = EmeraldOk,
                                    )
                                } else {
                                    Icon(
                                        imageVector = Icons.Default.Add,
                                        contentDescription = strings.addSource,
                                        tint = SkyAccent,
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

private fun sourceTypeLabel(strings: AppStrings, type: SourceType): String =
    when (type) {
        SourceType.FILE -> strings.typeFile
        SourceType.RADIO -> strings.typeRadio
        SourceType.PODCAST -> strings.typePodcast
    }
