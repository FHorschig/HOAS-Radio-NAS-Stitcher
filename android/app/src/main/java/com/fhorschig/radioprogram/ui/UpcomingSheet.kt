package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDownward
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.FastForward
import androidx.compose.material.icons.filled.Restore
import androidx.compose.material.icons.filled.Shuffle
import androidx.compose.material.icons.filled.VerticalAlignTop
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.AmberWarn
import com.fhorschig.radioprogram.ui.theme.IndigoAccent
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import uniffi.radio_core.ProjectionResult
import uniffi.radio_core.UpcomingEntry
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

private val HHMM_FMT = DateTimeFormatter.ofPattern("HH:mm")

private fun formatStartTime(iso: String): String {
    return runCatching { ZonedDateTime.parse(iso).format(HHMM_FMT) }.getOrDefault("--:--")
}

private fun formatDuration(sec: Double?, estimated: Boolean, approxPrefix: String, live: String): String {
    if (sec == null) return live
    val total = sec.toInt().coerceAtLeast(0)
    val mins = total / 60
    val rem = total % 60
    val core = "%d:%02d".format(mins, rem)
    return if (estimated) "$approxPrefix$core" else core
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun UpcomingSheet(
    strings: AppStrings,
    projection: ProjectionResult?,
    onDismiss: () -> Unit,
    onReshuffle: () -> Unit,
    onRestoreSkipped: () -> Unit,
    onPlayNext: (UpcomingEntry) -> Unit,
    onMoveUp: (UpcomingEntry) -> Unit,
    onMoveDown: (UpcomingEntry) -> Unit,
    onRemove: (UpcomingEntry) -> Unit,
    onSkipSlot: (UpcomingEntry) -> Unit,
) {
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
                )
                FilledTonalButton(onClick = onReshuffle) {
                    Icon(Icons.Default.Shuffle, contentDescription = null)
                    Text(" ${strings.upcomingReshuffle}")
                }
            }

            if ((projection?.skippedSlotCount ?: 0) > 0) {
                Spacer(Modifier.height(8.dp))
                OutlinedButton(
                    onClick = onRestoreSkipped,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.Restore, contentDescription = null)
                    Text(" ${strings.upcomingRestoreSkipped} (${projection?.skippedSlotCount})")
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
                        )
                    }
                }
            }
        }
    }
}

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
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = SlateSurface),
        border = BorderStroke(
            width = if (isCurrent) 1.5.dp else 1.dp,
            color = if (isCurrent) SkyAccent else SlateBorder,
        ),
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                val prefix = if (isCurrent) strings.upcomingNowPlaying else "#${entry.index} · ${formatStartTime(entry.startsAt)}"
                Text(
                    text = prefix,
                    style = MaterialTheme.typography.labelMedium,
                    color = if (isCurrent) SkyAccent else MaterialTheme.colorScheme.onSurfaceVariant,
                    fontWeight = FontWeight.SemiBold,
                )
                val durText = formatDuration(
                    entry.durationSec,
                    entry.durationEstimated,
                    strings.upcomingApproxPrefix,
                    strings.upcomingLiveBadge,
                )
                Text(
                    text = durText,
                    style = MaterialTheme.typography.labelMedium,
                    color = if (entry.onFallback) AmberWarn else IndigoAccent,
                )
            }

            Spacer(Modifier.height(4.dp))
            Text(
                text = entry.title,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.Medium,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            val meta = buildString {
                append(entry.sourceName)
                entry.slotName?.let { append(" · $it") }
                if (entry.onFallback) append(" · ${strings.fallbackBadge}")
            }
            Text(
                text = meta,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            if (!isCurrent && (entry.canReorder || entry.canRemove || entry.canSkipSlot)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End,
                ) {
                    if (entry.canReorder && (entry.deckIndex ?: 0) > 0) {
                        IconButton(onClick = onPlayNext) {
                            Icon(Icons.Default.VerticalAlignTop, contentDescription = strings.upcomingPlayNext)
                        }
                        IconButton(onClick = onMoveUp) {
                            Icon(Icons.Default.ArrowUpward, contentDescription = strings.upcomingMoveUp)
                        }
                    }
                    if (entry.canReorder) {
                        IconButton(onClick = onMoveDown) {
                            Icon(Icons.Default.ArrowDownward, contentDescription = strings.upcomingMoveDown)
                        }
                    }
                    if (entry.canRemove) {
                        IconButton(onClick = onRemove) {
                            Icon(Icons.Default.Close, contentDescription = strings.upcomingRemove, tint = RoseErr)
                        }
                    }
                    if (entry.canSkipSlot) {
                        IconButton(onClick = onSkipSlot) {
                            Icon(Icons.Default.FastForward, contentDescription = strings.upcomingSkipSlot, tint = AmberWarn)
                        }
                    }
                }
            }
        }
    }
}
