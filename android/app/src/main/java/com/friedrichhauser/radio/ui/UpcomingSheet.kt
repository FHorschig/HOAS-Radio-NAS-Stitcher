package com.friedrichhauser.radio.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.PlaylistAdd
import androidx.compose.material.icons.filled.ArrowDownward
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.FastForward
import androidx.compose.material.icons.filled.Restore
import androidx.compose.material.icons.filled.Shuffle
import androidx.compose.material.icons.filled.VerticalAlignTop
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.friedrichhauser.radio.i18n.AppStrings
import com.friedrichhauser.radio.ui.theme.AmberWarn
import com.friedrichhauser.radio.ui.theme.IndigoAccent
import com.friedrichhauser.radio.ui.theme.RoseErr
import com.friedrichhauser.radio.ui.theme.SkyAccent
import com.friedrichhauser.radio.ui.theme.SlateBorder
import com.friedrichhauser.radio.ui.theme.SlateSurface
import uniffi.radio_core.ProjectionResult
import uniffi.radio_core.UpcomingEntry
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

private val HHMM_FMT = DateTimeFormatter.ofPattern("HH:mm")

private fun formatStartTime(iso: String): String {
    return runCatching { ZonedDateTime.parse(iso).format(HHMM_FMT) }.getOrDefault("--:--")
}

private fun formatDuration(sec: Double?, estimated: Boolean, approxPrefix: String, live: String): String {
    if (sec == null) return live
    val total = sec.toInt().coerceAtLeast(0)
    val mins = total / 60
    val rem = total % 60
    val core = String.format(Locale.ROOT, "%d:%02d", mins, rem)
    return if (estimated) "$approxPrefix$core" else core
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun UpcomingSheet(
    strings: AppStrings,
    projection: ProjectionResult?,
    onDismiss: () -> Unit,
    onOpenQueueNow: () -> Unit,
    onReshuffle: () -> Unit,
    onRestoreSkipped: () -> Unit,
    onPlayNext: (UpcomingEntry) -> Unit,
    onMoveUp: (UpcomingEntry) -> Unit,
    onMoveDown: (UpcomingEntry) -> Unit,
    onRemove: (UpcomingEntry) -> Unit,
    onSkipSlot: (UpcomingEntry) -> Unit,
    onLongPressSong: (UpcomingEntry) -> Unit = {},
) {
    val skippedCount = projection?.skippedSlotCount ?: 0
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = strings.upcomingTitle,
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.weight(1f),
                )
                Row(
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onOpenQueueNow) {
                        Icon(
                            Icons.AutoMirrored.Filled.PlaylistAdd,
                            contentDescription = strings.queueNow,
                        )
                    }
                    if (skippedCount > 0) {
                        BadgedBox(
                            badge = {
                                Badge { Text("$skippedCount") }
                            },
                        ) {
                            IconButton(onClick = onRestoreSkipped) {
                                Icon(
                                    Icons.Default.Restore,
                                    contentDescription =
                                        "${strings.upcomingRestoreSkipped} ($skippedCount)",
                                )
                            }
                        }
                    }
                    FilledTonalIconButton(onClick = onReshuffle) {
                        Icon(
                            Icons.Default.Shuffle,
                            contentDescription = strings.upcomingReshuffle,
                        )
                    }
                }
            }

            Spacer(Modifier.height(10.dp))

            LazyColumn(
                contentPadding = PaddingValues(bottom = 32.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                projection?.current?.let { cur ->
                    item(key = "current") {
                        UpcomingRow(
                            strings = strings,
                            entry = cur,
                            isCurrent = true,
                            onPlayNext = {},
                            onMoveUp = {},
                            onMoveDown = {},
                            onRemove = {},
                            onSkipSlot = {},
                            onLongPress = { onLongPressSong(cur) },
                        )
                    }
                }

                val items = projection?.items.orEmpty()
                if (items.isEmpty()) {
                    item {
                        Text(
                            text = strings.upcomingEmpty,
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(vertical = 16.dp),
                        )
                    }
                } else {
                    items(items, key = { "${it.index}-${it.startsAt}-${it.title}" }) { entry ->
                        UpcomingRow(
                            strings = strings,
                            entry = entry,
                            isCurrent = false,
                            onPlayNext = { onPlayNext(entry) },
                            onMoveUp = { onMoveUp(entry) },
                            onMoveDown = { onMoveDown(entry) },
                            onRemove = { onRemove(entry) },
                            onSkipSlot = { onSkipSlot(entry) },
                            onLongPress = { onLongPressSong(entry) },
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun UpcomingRow(
    strings: AppStrings,
    entry: UpcomingEntry,
    isCurrent: Boolean,
    onPlayNext: () -> Unit,
    onMoveUp: () -> Unit,
    onMoveDown: () -> Unit,
    onRemove: () -> Unit,
    onSkipSlot: () -> Unit,
    onLongPress: () -> Unit,
) {
    val canInspectSong = isTrackSongDetailsSupported(entry.sourceType, entry.filePath)
    val haptics = LocalHapticFeedback.current
    val durText = formatDuration(
        entry.durationSec,
        entry.durationEstimated,
        strings.upcomingApproxPrefix,
        strings.upcomingLiveBadge,
    )
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = SlateSurface),
        border = BorderStroke(
            width = if (isCurrent) 1.5.dp else 1.dp,
            color = if (isCurrent) SkyAccent else SlateBorder,
        ),
    ) {
        Column(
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
                ).padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.Top,
            ) {
                Text(
                    text = formatStartTime(entry.startsAt),
                    style = MaterialTheme.typography.labelLarge,
                    color = if (isCurrent) SkyAccent else IndigoAccent,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = entry.title,
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.Medium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                val meta = buildString {
                    if (isCurrent) append("${strings.upcomingNowPlaying} · ")
                    if (entry.isManual) append("${strings.manualBadge} · ")
                    append(durText)
                    append(" · ")
                    append(entry.sourceName)
                    entry.slotName?.let { append(" · $it") }
                    if (entry.onFallback) append(" · ${strings.fallbackBadge}")
                }
                Text(
                    text = meta,
                    style = MaterialTheme.typography.bodySmall,
                    color = when {
                        entry.onFallback -> AmberWarn
                        entry.isManual -> SkyAccent
                        else -> MaterialTheme.colorScheme.onSurfaceVariant
                    },
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (!isCurrent && (entry.canReorder || entry.canRemove || entry.canSkipSlot)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        if (entry.canReorder && (entry.deckIndex ?: 0) > 0) {
                            IconButton(onClick = onPlayNext, modifier = Modifier.size(36.dp)) {
                                Icon(
                                    Icons.Default.VerticalAlignTop,
                                    contentDescription = strings.upcomingPlayNext,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                            IconButton(onClick = onMoveUp, modifier = Modifier.size(36.dp)) {
                                Icon(
                                    Icons.Default.ArrowUpward,
                                    contentDescription = strings.upcomingMoveUp,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                        }
                        if (entry.canReorder) {
                            IconButton(onClick = onMoveDown, modifier = Modifier.size(36.dp)) {
                                Icon(
                                    Icons.Default.ArrowDownward,
                                    contentDescription = strings.upcomingMoveDown,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                        }
                        if (entry.canRemove) {
                            IconButton(onClick = onRemove, modifier = Modifier.size(36.dp)) {
                                Icon(
                                    Icons.Default.Close,
                                    contentDescription = strings.upcomingRemove,
                                    tint = RoseErr,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                        }
                        if (entry.canSkipSlot) {
                            IconButton(onClick = onSkipSlot, modifier = Modifier.size(36.dp)) {
                                Icon(
                                    Icons.Default.FastForward,
                                    contentDescription = strings.upcomingSkipSlot,
                                    tint = AmberWarn,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
