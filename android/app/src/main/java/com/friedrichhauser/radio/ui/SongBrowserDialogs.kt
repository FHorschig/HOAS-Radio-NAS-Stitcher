package com.friedrichhauser.radio.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.PlaylistAdd
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.friedrichhauser.radio.i18n.AppStrings
import com.friedrichhauser.radio.media.SongRichDetails
import com.friedrichhauser.radio.ui.theme.AmberWarn
import com.friedrichhauser.radio.ui.theme.EmeraldOk
import com.friedrichhauser.radio.ui.theme.RoseErr
import com.friedrichhauser.radio.ui.theme.SkyAccent
import com.friedrichhauser.radio.ui.theme.SlateBorder
import com.friedrichhauser.radio.ui.theme.SlateSurface
import java.util.Locale

private val RATING_CHOICES = listOf(
    Triple(-1, "\uD83D\uDC4E", "0"),
    Triple(0, "○", "1.0"),
    Triple(1, "\uD83D\uDC4D 1", "2.0"),
    Triple(2, "\uD83D\uDC4D 2", "2.75"),
    Triple(3, "\uD83D\uDC4D 3", "3.5"),
    Triple(4, "\uD83D\uDC4D 4", "4.25"),
)

private fun ratingLevelLabel(strings: AppStrings, level: Int): String = when {
    level < 0 -> strings.songs.songsRatingDislike
    level == 0 -> strings.songs.songsRatingUnrated
    else -> String.format(Locale.ROOT, strings.songs.songsRatingLevelFmt, level)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RatingLevelPickerGrid(
    strings: AppStrings,
    currentLevel: Int?,
    includeZero: Boolean,
    busy: Boolean,
    onPick: (Int) -> Unit,
) {
    val choices = if (includeZero) RATING_CHOICES else RATING_CHOICES.filter { it.first != 0 }
    FlowRow(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for ((lvl, badge, weight) in choices) {
            val active = currentLevel == lvl
            val btnColors = when {
                active && lvl < 0 -> ButtonDefaults.buttonColors(containerColor = RoseErr)
                active -> ButtonDefaults.buttonColors(containerColor = EmeraldOk)
                else -> ButtonDefaults.outlinedButtonColors()
            }
            if (active) {
                Button(
                    onClick = { onPick(lvl) },
                    enabled = !busy,
                    colors = btnColors,
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(badge, fontWeight = FontWeight.Bold)
                        Text(
                            String.format(Locale.ROOT, strings.songs.songsRatingWeightFmt, weight),
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
            } else {
                OutlinedButton(
                    onClick = { onPick(lvl) },
                    enabled = !busy,
                    border = BorderStroke(1.dp, SlateBorder),
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(badge, fontWeight = FontWeight.Medium)
                        Text(
                            String.format(Locale.ROOT, strings.songs.songsRatingWeightFmt, weight),
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun DetailLine(label: String, value: String?) {
    if (value.isNullOrBlank()) return
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(end = 12.dp),
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            fontWeight = FontWeight.Medium,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SongDetailsSheet(
    strings: AppStrings,
    entry: SongBrowserEntry,
    details: SongRichDetails?,
    loading: Boolean,
    busy: Boolean,
    isPlayingPreview: Boolean,
    queueFull: Boolean,
    onTogglePreview: () -> Unit,
    onQueue: () -> Unit,
    onRateLevel: (Int) -> Unit,
    onDismiss: () -> Unit,
    previewEnabled: Boolean = true,
) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp)
                .padding(bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = details?.title ?: entry.title,
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                IconButton(onClick = onDismiss) {
                    Icon(Icons.Default.Close, contentDescription = strings.close)
                }
            }

            if (loading && details == null) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    CircularProgressIndicator(modifier = Modifier.size(20.dp))
                    Text(strings.loadingItems, style = MaterialTheme.typography.bodyMedium)
                }
            }

            details?.let { d ->
                val curLvl = displayRatingLevel(d.voteState)
                val playsText = if (d.playStats.totalPlayCount > 0) {
                    val date = d.playStats.lastPlayedAt?.take(10).orEmpty()
                    if (date.isNotBlank()) {
                        "${d.playStats.totalPlayCount}× ($date)"
                    } else {
                        "${d.playStats.totalPlayCount}×"
                    }
                } else {
                    strings.songs.songsNeverPlayed
                }

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = onTogglePreview, enabled = previewEnabled) {
                        Icon(
                            if (isPlayingPreview) Icons.Default.Pause else Icons.Default.PlayArrow,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(if (isPlayingPreview) strings.songs.songsPreviewPause else strings.songs.songsPreviewPlay)
                    }
                    OutlinedButton(onClick = onQueue, enabled = !queueFull) {
                        Icon(
                            Icons.AutoMirrored.Filled.PlaylistAdd,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(strings.queueNow)
                    }
                }

                Surface(
                    shape = MaterialTheme.shapes.small,
                    color = SlateSurface,
                    border = BorderStroke(1.dp, SlateBorder),
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        DetailLine(strings.songs.songsFieldArtist, d.artist)
                        DetailLine(strings.songs.songsFieldAlbum, d.album)
                        DetailLine(strings.songs.songsFieldYear, d.year)
                        DetailLine(strings.songs.songsFieldGenre, d.genre)
                        DetailLine(strings.songs.songsFieldDuration, formatSongDuration(d.durationSec).ifBlank { null })
                        DetailLine(strings.songs.songsFieldFormat, d.formatName)
                        DetailLine(strings.songs.songsFieldBitrate, d.bitrateKbps?.let { "$it kbps" })
                        DetailLine(strings.songs.songsFieldSize, formatFileSize(d.fileSizeBytes))
                        DetailLine(strings.songs.songsFieldSource, d.sourceName)
                        DetailLine(strings.songs.songsFieldPath, d.filePath)
                        DetailLine(strings.songs.songsFieldPlays, playsText)
                        DetailLine(strings.songs.songsFieldRating, ratingLevelLabel(strings, curLvl))
                        DetailLine(
                            strings.songs.songsFieldWeight,
                            String.format(Locale.ROOT, "%.2f×", d.voteState.effectiveWeight),
                        )
                    }
                }

                Text(
                    text = strings.songs.songsRateBtn,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                )
                RatingLevelPickerGrid(
                    strings = strings,
                    currentLevel = curLvl,
                    includeZero = true,
                    busy = busy,
                    onPick = onRateLevel,
                )
            }
        }
    }
}

@Composable
fun SongRatingDialog(
    strings: AppStrings,
    entry: SongBrowserEntry,
    busy: Boolean,
    onPick: (Int) -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(strings.songs.songsRateSongTitle) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = entry.title,
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.Medium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                RatingLevelPickerGrid(
                    strings = strings,
                    currentLevel = displayRatingLevel(entry),
                    includeZero = true,
                    busy = busy,
                    onPick = onPick,
                )
            }
        },
        confirmButton = {},
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !busy) {
                Text(strings.close)
            }
        },
    )
}

@Composable
fun FolderRatingDialog(
    strings: AppStrings,
    folderName: String,
    unratedCount: Int,
    totalCount: Int,
    busy: Boolean,
    onPick: (Int, Boolean) -> Unit,
    onDismiss: () -> Unit,
) {
    var overwriteRated by remember(folderName, unratedCount, totalCount) {
        mutableStateOf(unratedCount == 0)
    }
    val accentColor = if (overwriteRated) AmberWarn else SkyAccent
    val hintText = when {
        overwriteRated -> String.format(
            Locale.ROOT,
            strings.songs.songsRateFolderHintAllFmt,
            totalCount,
        )

        unratedCount == 0 -> strings.songs.songsAllRated
        else -> String.format(
            Locale.ROOT,
            strings.songs.songsRateFolderHintFmt,
            unratedCount,
            totalCount,
        )
    }
    val gridDisabled = busy || (!overwriteRated && unratedCount == 0)

    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = {
            Text(String.format(Locale.ROOT, strings.songs.songsRateFolderTitleFmt, folderName))
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    val unratedLbl = "${strings.songs.songsScopeUnrated} ($unratedCount)"
                    val allLbl = "${strings.songs.songsScopeAll} ($totalCount)"
                    if (!overwriteRated) {
                        Button(
                            onClick = { overwriteRated = false },
                            enabled = !busy,
                            colors = ButtonDefaults.buttonColors(containerColor = SkyAccent),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(unratedLbl, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        OutlinedButton(
                            onClick = { overwriteRated = true },
                            enabled = !busy,
                            border = BorderStroke(1.dp, SlateBorder),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(allLbl, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    } else {
                        OutlinedButton(
                            onClick = { overwriteRated = false },
                            enabled = !busy,
                            border = BorderStroke(1.dp, SlateBorder),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(unratedLbl, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        Button(
                            onClick = { overwriteRated = true },
                            enabled = !busy,
                            colors = ButtonDefaults.buttonColors(containerColor = AmberWarn),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(allLbl, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
                Surface(
                    shape = MaterialTheme.shapes.small,
                    color = accentColor.copy(alpha = 0.14f),
                    border = BorderStroke(1.dp, accentColor.copy(alpha = 0.4f)),
                ) {
                    Text(
                        text = hintText,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(10.dp),
                    )
                }
                if (busy) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        CircularProgressIndicator(modifier = Modifier.size(18.dp))
                        Text(strings.loadingItems, style = MaterialTheme.typography.bodySmall)
                    }
                }
                RatingLevelPickerGrid(
                    strings = strings,
                    currentLevel = null,
                    includeZero = overwriteRated,
                    busy = gridDisabled,
                    onPick = { lvl -> onPick(lvl, overwriteRated) },
                )
                Spacer(Modifier.height(2.dp))
            }
        },
        confirmButton = {},
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !busy) {
                Text(strings.close)
            }
        },
    )
}
