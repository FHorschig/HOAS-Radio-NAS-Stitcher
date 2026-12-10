package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Clear
import androidx.compose.material.icons.filled.Schedule
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import java.util.Locale

internal fun clampPickerMinutes(mins: Int): Pair<Int, Int> {
    val clamped = mins.coerceIn(0, 1439)
    return (clamped / 60) to (clamped % 60)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TimePickerField(
    label: String,
    valueText: String,
    onTimeSelected: (String) -> Unit,
    strings: AppStrings,
    modifier: Modifier = Modifier,
    optional: Boolean = false,
    allowMidnightEnd: Boolean = false,
    onClear: (() -> Unit)? = null,
) {
    var showDialog by remember { mutableStateOf(false) }

    OutlinedCard(
        onClick = { showDialog = true },
        modifier = modifier,
        colors = CardDefaults.outlinedCardColors(containerColor = SlateSurface),
        border = BorderStroke(1.dp, SlateBorder),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    text = valueText.ifBlank { "--:--" },
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Medium,
                    color = if (valueText.isBlank()) {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    } else {
                        MaterialTheme.colorScheme.onSurface
                    },
                )
            }
            if (optional && valueText.isNotBlank() && onClear != null) {
                IconButton(onClick = onClear) {
                    Icon(Icons.Default.Clear, contentDescription = strings.clearTime)
                }
            }
            Icon(
                Icons.Default.Schedule,
                contentDescription = label,
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }

    if (showDialog) {
        val parsed = parseEditorTimeMinutes(valueText) ?: 480
        val (initHour, initMinute) = clampPickerMinutes(parsed)
        val pickerState = rememberTimePickerState(
            initialHour = initHour,
            initialMinute = initMinute,
            is24Hour = true,
        )
        AlertDialog(
            onDismissRequest = { showDialog = false },
            title = { Text(label) },
            text = { TimePicker(state = pickerState) },
            confirmButton = {
                TextButton(
                    onClick = {
                        onTimeSelected(
                            String.format(
                                Locale.ROOT,
                                "%02d:%02d",
                                pickerState.hour,
                                pickerState.minute,
                            )
                        )
                        showDialog = false
                    },
                ) {
                    Text(strings.timePickOk)
                }
            },
            dismissButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (allowMidnightEnd) {
                        TextButton(
                            onClick = {
                                onTimeSelected("24:00")
                                showDialog = false
                            },
                        ) {
                            Text(strings.endOfDay24)
                        }
                    }
                    TextButton(onClick = { showDialog = false }) {
                        Text(strings.cancel)
                    }
                }
            },
        )
    }
}
