package com.fhorschig.radioprogram.ui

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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import uniffi.radio_core.ProgramDetail
import uniffi.radio_core.ProgramSlotInput
import uniffi.radio_core.ProgramUpdateInput
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.Source

private fun formatMinutes(mins: Int): String {
    val h = (mins / 60).coerceIn(0, 24)
    val m = (mins % 60).coerceIn(0, 59)
    return "%02d:%02d".format(h, m)
}

private fun parseMinutes(text: String): Int? {
    val parts = text.trim().split(":")
    if (parts.size != 2) return null
    val h = parts[0].toIntOrNull() ?: return null
    val m = parts[1].toIntOrNull() ?: return null
    if (h == 24 && m == 0) return 1440
    if (h !in 0..23 || m !in 0..59) return null
    return h * 60 + m
}

@Composable
fun ProgramEditorScreen(
    strings: AppStrings,
    program: ProgramDetail?,
    sources: List<Source>,
    onSave: (String, ProgramUpdateInput) -> Unit,
) {
    if (program == null) {
        return
    }

    var name by remember(program.id) { mutableStateOf(program.name) }
    var defaultId by remember(program.id) { mutableStateOf(program.defaultSourceId) }
    var fallbackId by remember(program.id) { mutableStateOf(program.fallbackSourceId) }
    var crossfade by remember(program.id) { mutableStateOf(program.crossfadeMs.toString()) }
    val slots = remember(program.id) { mutableStateListOf<ProgramSlotInput>() }

    LaunchedEffect(program) {
        name = program.name
        defaultId = program.defaultSourceId
        fallbackId = program.fallbackSourceId
        crossfade = program.crossfadeMs.toString()
        slots.clear()
        program.slots.forEach { s ->
            slots.add(
                ProgramSlotInput(
                    id = s.id,
                    name = s.name,
                    enabled = s.enabled,
                    selectionMode = s.selectionMode,
                    startMinute = s.startMinute,
                    endMinute = s.endMinute,
                    repeatHourly = s.repeatHourly,
                    weekdays = s.weekdays,
                    endOnEpisodeConclude = s.endOnEpisodeConclude,
                    sortOrder = s.sortOrder,
                    sourceIds = s.sourceIds,
                )
            )
        }
    }

    var editingSlotIdx by remember { mutableStateOf<Int?>(null) }
    var addingSlot by remember { mutableStateOf(false) }
    val sourceById = remember(sources) { sources.associateBy { it.id } }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        contentPadding = PaddingValues(top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = strings.editorHeading,
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                )
                Button(
                    enabled = name.isNotBlank(),
                    onClick = {
                        val ms = crossfade.toIntOrNull()?.coerceIn(0, 10_000) ?: 500
                        onSave(
                            program.id,
                            ProgramUpdateInput(
                                name = name.trim(),
                                defaultSourceId = defaultId,
                                fallbackSourceId = fallbackId,
                                crossfadeMs = ms,
                                slots = slots.mapIndexed { idx, s -> s.copy(sortOrder = idx) },
                            ),
                        )
                    },
                ) {
                    Icon(Icons.Default.Save, contentDescription = null)
                    Text(" ${strings.save}")
                }
            }
        }

        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = SlateSurface),
                border = BorderStroke(1.dp, SlateBorder),
            ) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    OutlinedTextField(
                        value = name,
                        onValueChange = { name = it },
                        label = { Text(strings.programName) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    SourceDropdown(
                        label = strings.defaultSource,
                        sources = sources,
                        selectedId = defaultId,
                        onSelected = { defaultId = it },
                    )
                    SourceDropdown(
                        label = strings.fallbackSource,
                        sources = sources,
                        selectedId = fallbackId,
                        onSelected = { fallbackId = it },
                    )
                    OutlinedTextField(
                        value = crossfade,
                        onValueChange = { crossfade = it.filter(Char::isDigit) },
                        label = { Text(strings.crossfadeMs) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = strings.scheduledSlots,
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                )
                FilledTonalButton(
                    onClick = { addingSlot = true },
                    enabled = sources.isNotEmpty(),
                ) {
                    Icon(Icons.Default.Add, contentDescription = null)
                    Text(" ${strings.addSlot}")
                }
            }
        }

        if (slots.isEmpty()) {
            item {
                Text(
                    text = strings.noSlotsHint,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        itemsIndexed(slots) { idx, slot ->
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = SlateSurface),
                border = BorderStroke(1.dp, if (slot.enabled) SkyAccent.copy(alpha = 0.5f) else SlateBorder),
            ) {
                Column(modifier = Modifier.padding(14.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = slot.name,
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.SemiBold,
                            )
                            val timeRange = "${formatMinutes(slot.startMinute)}–${formatMinutes(slot.endMinute)}"
                            val freq = if (slot.repeatHourly) " · ${strings.repeatHourly}" else ""
                            val mode = if (slot.selectionMode == SelectionMode.RANDOM) strings.modeRandom else strings.modeQueue
                            Text(
                                text = "$timeRange$freq · $mode",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            val days = slot.weekdays
                                .sorted()
                                .mapNotNull { strings.weekdayShort.getOrNull(it) }
                                .joinToString(", ")
                            val srcNames = slot.sourceIds
                                .map { sourceById[it]?.name ?: it }
                                .joinToString(", ")
                            Text(
                                text = "$days · $srcNames",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Row {
                            IconButton(onClick = { editingSlotIdx = idx }) {
                                Icon(Icons.Default.Edit, contentDescription = strings.edit)
                            }
                            IconButton(onClick = { slots.removeAt(idx) }) {
                                Icon(Icons.Default.Delete, contentDescription = strings.delete, tint = RoseErr)
                            }
                        }
                    }
                }
            }
        }
    }

    if (addingSlot) {
        val defaultSlot = ProgramSlotInput(
            id = null,
            name = "",
            enabled = true,
            selectionMode = SelectionMode.QUEUE,
            startMinute = 480,
            endMinute = 495,
            repeatHourly = false,
            weekdays = listOf(0, 1, 2, 3, 4, 5, 6),
            endOnEpisodeConclude = true,
            sortOrder = slots.size,
            sourceIds = listOfNotNull(sources.firstOrNull()?.id),
        )
        SlotEditorDialog(
            strings = strings,
            title = strings.addSlot,
            initial = defaultSlot,
            sources = sources,
            onDismiss = { addingSlot = false },
            onConfirm = { newSlot ->
                slots.add(newSlot)
                addingSlot = false
            },
        )
    }

    editingSlotIdx?.let { idx ->
        slots.getOrNull(idx)?.let { existing ->
            SlotEditorDialog(
                strings = strings,
                title = strings.editSlot,
                initial = existing,
                sources = sources,
                onDismiss = { editingSlotIdx = null },
                onConfirm = { updated ->
                    slots[idx] = updated
                    editingSlotIdx = null
                },
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SlotEditorDialog(
    strings: AppStrings,
    title: String,
    initial: ProgramSlotInput,
    sources: List<Source>,
    onDismiss: () -> Unit,
    onConfirm: (ProgramSlotInput) -> Unit,
) {
    var name by remember { mutableStateOf(initial.name) }
    var enabled by remember { mutableStateOf(initial.enabled) }
    var startText by remember { mutableStateOf(formatMinutes(initial.startMinute)) }
    var endText by remember { mutableStateOf(formatMinutes(initial.endMinute)) }
    var repeatHourly by remember { mutableStateOf(initial.repeatHourly) }
    var endOnConclude by remember { mutableStateOf(initial.endOnEpisodeConclude) }
    var mode by remember { mutableStateOf(initial.selectionMode) }
    val selectedDays = remember { mutableStateListOf<Int>().apply { addAll(initial.weekdays) } }
    val selectedSources = remember { mutableStateListOf<String>().apply { addAll(initial.sourceIds) } }

    val startMin = parseMinutes(startText)
    val endMin = parseMinutes(endText)
    val timeValid = startMin != null && endMin != null && endMin > startMin &&
        (!repeatHourly || (endMin - startMin) <= 60)
    val formValid = name.isNotBlank() && timeValid && selectedDays.isNotEmpty() && selectedSources.isNotEmpty()

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text(strings.slotName) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = startText,
                        onValueChange = { startText = it },
                        label = { Text(strings.startTime) },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedTextField(
                        value = endText,
                        onValueChange = { endText = it },
                        label = { Text(strings.endTime) },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(strings.slotEnabled)
                    Switch(checked = enabled, onCheckedChange = { enabled = it })
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(strings.repeatHourly)
                    Switch(checked = repeatHourly, onCheckedChange = { repeatHourly = it })
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(strings.endOnEpisodeConclude)
                    Switch(checked = endOnConclude, onCheckedChange = { endOnConclude = it })
                }
                Text(strings.selectionMode, style = MaterialTheme.typography.labelLarge)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(
                        selected = mode == SelectionMode.QUEUE,
                        onClick = { mode = SelectionMode.QUEUE },
                        label = { Text(strings.modeQueue) },
                    )
                    FilterChip(
                        selected = mode == SelectionMode.RANDOM,
                        onClick = { mode = SelectionMode.RANDOM },
                        label = { Text(strings.modeRandom) },
                    )
                }
                Text(strings.weekdaysLabel, style = MaterialTheme.typography.labelLarge)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    strings.weekdayShort.forEachIndexed { dayIdx, label ->
                        val active = dayIdx in selectedDays
                        FilterChip(
                            selected = active,
                            onClick = {
                                if (active) selectedDays.remove(dayIdx) else selectedDays.add(dayIdx)
                            },
                            label = { Text(label) },
                        )
                    }
                }
                Text(strings.slotSources, style = MaterialTheme.typography.labelLarge)
                sources.forEach { src ->
                    val checked = src.id in selectedSources
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Checkbox(
                            checked = checked,
                            onCheckedChange = { isChecked ->
                                if (isChecked && src.id !in selectedSources) {
                                    selectedSources.add(src.id)
                                } else if (!isChecked) {
                                    selectedSources.remove(src.id)
                                }
                            },
                        )
                        Text(src.name, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        },
        confirmButton = {
            Button(
                enabled = formValid,
                onClick = {
                    onConfirm(
                        ProgramSlotInput(
                            id = initial.id,
                            name = name.trim(),
                            enabled = enabled,
                            selectionMode = mode,
                            startMinute = startMin!!,
                            endMinute = endMin!!,
                            repeatHourly = repeatHourly,
                            weekdays = selectedDays.sorted(),
                            endOnEpisodeConclude = endOnConclude,
                            sortOrder = initial.sortOrder,
                            sourceIds = selectedSources.toList(),
                        )
                    )
                },
            ) {
                Text(strings.save)
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(strings.cancel)
            }
        },
    )
}
