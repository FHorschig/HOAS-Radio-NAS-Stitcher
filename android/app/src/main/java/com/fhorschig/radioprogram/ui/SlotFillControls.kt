package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import uniffi.radio_core.PodcastFillMode

internal fun fillModeLabel(strings: AppStrings, mode: PodcastFillMode): String = when (mode) {
    PodcastFillMode.NEXT_SOURCE -> strings.fillNextSource
    PodcastFillMode.PLAY_ANOTHER -> strings.fillPlayAnother
    PodcastFillMode.END_EARLY -> strings.fillEndEarly
}

@Composable
internal fun PodcastFillModeRow(
    strings: AppStrings,
    selected: PodcastFillMode,
    onSelect: (PodcastFillMode) -> Unit,
    modifier: Modifier = Modifier,
) {
    var expanded by remember { mutableStateOf(false) }
    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(start = 46.dp, end = 8.dp, bottom = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = strings.podcastAfterEpisode,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Box {
            OutlinedButton(onClick = { expanded = true }) {
                Text(
                    text = fillModeLabel(strings, selected),
                    style = MaterialTheme.typography.labelSmall,
                )
                Icon(Icons.Default.ArrowDropDown, contentDescription = null)
            }
            DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                PodcastFillMode.entries.forEach { mode ->
                    DropdownMenuItem(
                        text = { Text(fillModeLabel(strings, mode)) },
                        onClick = {
                            expanded = false
                            onSelect(mode)
                        },
                    )
                }
            }
        }
    }
}
