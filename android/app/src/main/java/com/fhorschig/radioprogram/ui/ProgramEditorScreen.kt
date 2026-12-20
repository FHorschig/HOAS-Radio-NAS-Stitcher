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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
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
import com.fhorschig.radioprogram.playback.CrossfadeMath
import com.fhorschig.radioprogram.ui.theme.AmberWarn
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import uniffi.radio_core.ProgramDetail
import uniffi.radio_core.ProgramSlotInput
import uniffi.radio_core.ProgramUpdateInput
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.Source

internal fun buildEmptySlotDraft(sortOrder: Int): ProgramSlotInput = ProgramSlotInput(
    id = null,
    name = "",
    enabled = true,
    selectionMode = SelectionMode.QUEUE,
    startMinute = 480,
    endMinute = 495,
    repeatHourly = false,
    repeatUntilMinute = null,
    weekdays = listOf(0, 1, 2, 3, 4, 5, 6),
    softEnd = true,
    sourceFillModes = emptyMap(),
    sortOrder = sortOrder,
    sourceIds = emptyList(),
)

@Composable
fun ProgramEditorScreen(
    strings: AppStrings,
    program: ProgramDetail?,
    sources: List<Source>,
    onSave: (String, ProgramUpdateInput) -> Unit,
    onBack: () -> Unit = {},
    onDirtyStateChanged: (Boolean, (() -> ProgramUpdateInput?)?) -> Unit = { _, _ -> },
    pendingQuickSlot: ProgramSlotInput? = null,
    onConsumeQuickSlot: () -> Unit = {},
) {
    if (program == null) {
        return
    }

    var name by remember(program.id) { mutableStateOf(program.name) }
    val programSources = remember(program.id) {
        mutableStateListOf<String>().apply { addAll(initialProgramSources(program)) }
    }
    val slots = remember(program.id) {
        mutableStateListOf<ProgramSlotInput>().apply {
            addAll(program.slots.map { it.toSlotInput() })
        }
    }

    LaunchedEffect(program) {
        name = program.name
        programSources.clear()
        programSources.addAll(initialProgramSources(program))
        slots.clear()
        program.slots.forEach { s -> slots.add(s.toSlotInput()) }
    }

    fun buildUpdateInput(): ProgramUpdateInput =
        ProgramUpdateInput(
            name = name.trim(),
            sourceIds = programSources.toList(),
            crossfadeMs = program.crossfadeMs.coerceIn(0, CrossfadeMath.MAX_CROSSFADE_MS),
            slots = sortSlotInputsByStart(slots).mapIndexed { idx, s ->
                s.copy(sortOrder = idx, weekdays = s.weekdays.sorted())
            },
        )

    val isDirty = isProgramEditorDirty(
        program = program,
        name = name,
        programSources = programSources.toList(),
        slots = slots.toList(),
    )
    val canSave = name.isNotBlank() && programSources.isNotEmpty()

    LaunchedEffect(
        program.id,
        isDirty,
        canSave,
        name,
        programSources.toList(),
        slots.toList(),
    ) {
        onDirtyStateChanged(isDirty, if (canSave) ({ buildUpdateInput() }) else null)
    }
    DisposableEffect(Unit) {
        onDispose { onDirtyStateChanged(false, null) }
    }

    var editingSlotIdx by remember { mutableStateOf<Int?>(null) }
    var addingSlot by remember { mutableStateOf(false) }
    var quickSlotDraft by remember { mutableStateOf<ProgramSlotInput?>(null) }
    val sourceById = remember(sources) { sources.associateBy { it.id } }

    LaunchedEffect(pendingQuickSlot) {
        if (pendingQuickSlot != null) {
            quickSlotDraft = pendingQuickSlot.copy(sortOrder = slots.size)
            onConsumeQuickSlot()
        }
    }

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
                Row(
                    modifier = Modifier.weight(1f, fill = false),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onBack) {
                        Icon(
                            Icons.AutoMirrored.Filled.ArrowBack,
                            contentDescription = strings.backLabel,
                        )
                    }
                    Column {
                        Text(
                            text = strings.editorHeading,
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.Bold,
                        )
                        if (isDirty) {
                            Spacer(Modifier.height(4.dp))
                            Surface(
                                color = AmberWarn.copy(alpha = 0.2f),
                                shape = MaterialTheme.shapes.small,
                            ) {
                                Text(
                                    text = strings.unsavedBadge,
                                    color = AmberWarn,
                                    style = MaterialTheme.typography.labelSmall,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                                )
                            }
                        }
                    }
                }
                FilledIconButton(
                    enabled = canSave,
                    onClick = { onSave(program.id, buildUpdateInput()) },
                ) {
                    Icon(Icons.Default.Save, contentDescription = strings.save)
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
                    Text(
                        text = strings.programSources,
                        style = MaterialTheme.typography.labelLarge,
                    )
                    Text(
                        text = strings.programSourcesHint,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    ReorderableSourceList(
                        strings = strings,
                        allSources = sources,
                        selectedIds = programSources,
                        showDefaultFallbackBadges = true,
                        collapsiblePicker = true,
                        initialPickerExpanded = false,
                        pickerToggleKey = program.id,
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
                FilledTonalIconButton(
                    onClick = { addingSlot = true },
                    enabled = sources.isNotEmpty(),
                ) {
                    Icon(Icons.Default.Add, contentDescription = strings.addSlot)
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

        val sortedEntries = slots.withIndex().sortedWith(
            compareBy<IndexedValue<ProgramSlotInput>> { it.value.startMinute }
                .thenBy { it.value.endMinute }
                .thenBy { it.value.name.lowercase() }
        )
        items(sortedEntries) { entry ->
            val idx = entry.index
            val slot = entry.value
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
                            val timeRange = "${formatEditorMinutes(slot.startMinute)}–${formatEditorMinutes(slot.endMinute)}"
                            val untilMin = slot.repeatUntilMinute
                            val freq = when {
                                !slot.repeatHourly -> ""
                                untilMin != null ->
                                    " · ${strings.windowHourlyUntil} ${formatEditorMinutes(untilMin)}"
                                else -> " · ${strings.windowHourly}"
                            }
                            val mode = if (slot.selectionMode == SelectionMode.RANDOM) strings.modeRandom else strings.modeQueue
                            val softSuffix = if (slot.softEnd) " · ${strings.softEndBadge}" else ""
                            Text(
                                text = "$timeRange$freq · $mode$softSuffix",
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
        SlotEditorDialog(
            strings = strings,
            title = strings.addSlot,
            initial = buildEmptySlotDraft(slots.size),
            sources = sources,
            onDismiss = { addingSlot = false },
            onConfirm = { newSlot ->
                slots.add(newSlot)
                addingSlot = false
            },
        )
    }

    quickSlotDraft?.let { draft ->
        SlotEditorDialog(
            strings = strings,
            title = strings.addSlot,
            initial = draft,
            sources = sources,
            onDismiss = { quickSlotDraft = null },
            onConfirm = { newSlot ->
                slots.add(newSlot)
                quickSlotDraft = null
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
    var startText by remember { mutableStateOf(formatEditorMinutes(initial.startMinute)) }
    var endText by remember { mutableStateOf(formatEditorMinutes(initial.endMinute)) }
    var repeatHourly by remember { mutableStateOf(initial.repeatHourly) }
    var repeatUntilText by remember {
        mutableStateOf(initial.repeatUntilMinute?.let(::formatEditorMinutes).orEmpty())
    }
    var softEnd by remember { mutableStateOf(initial.softEnd) }
    var mode by remember { mutableStateOf(initial.selectionMode) }
    val selectedDays = remember { mutableStateListOf<Int>().apply { addAll(initial.weekdays) } }
    val selectedSources = remember { mutableStateListOf<String>().apply { addAll(initial.sourceIds) } }
    val fillModes = remember {
        androidx.compose.runtime.mutableStateMapOf<String, uniffi.radio_core.PodcastFillMode>().apply {
            putAll(initial.sourceFillModes)
        }
    }
    val sourceById = remember(sources) { sources.associateBy { it.id } }
    val currentFillModes = selectedSources
        .filter { sourceById[it]?.sourceType == uniffi.radio_core.SourceType.PODCAST }
        .associateWith { fillModes[it] ?: uniffi.radio_core.PodcastFillMode.NEXT_SOURCE }
    var showDiscardConfirm by remember { mutableStateOf(false) }

    val startMin = parseEditorTimeMinutes(startText)
    val endMin = parseEditorTimeMinutes(endText)
    val untilMin = if (repeatHourly && repeatUntilText.isNotBlank()) {
        parseEditorTimeMinutes(repeatUntilText)
    } else {
        null
    }
    val untilValid = !repeatHourly || repeatUntilText.isBlank() ||
        (untilMin != null && startMin != null && untilMin in startMin..1440)
    val timeValid = startMin != null && endMin != null && endMin > startMin &&
        (!repeatHourly || (endMin - startMin) <= 60) && untilValid
    val formValid = name.isNotBlank() && timeValid && selectedDays.isNotEmpty() && selectedSources.isNotEmpty()
    val dirty = isSlotDraftDirty(
        initial = initial,
        name = name,
        enabled = enabled,
        startText = startText,
        endText = endText,
        repeatHourly = repeatHourly,
        repeatUntilText = repeatUntilText,
        softEnd = softEnd,
        mode = mode,
        selectedDays = selectedDays.toList(),
        selectedSources = selectedSources.toList(),
        sourceFillModes = currentFillModes,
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
                    label = { Text(strings.slotName) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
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
                    if (!untilValid) {
                        Text(
                            text = strings.slotUntilInvalid,
                            style = MaterialTheme.typography.bodySmall,
                            color = RoseErr,
                        )
                    }
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(strings.softEnd)
                        Text(
                            text = strings.softEndHint,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(checked = softEnd, onCheckedChange = { softEnd = it })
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
                ReorderableSourceList(
                    strings = strings,
                    allSources = sources,
                    selectedIds = selectedSources,
                    showDefaultFallbackBadges = mode == SelectionMode.QUEUE,
                    collapsiblePicker = true,
                    initialPickerExpanded = initial.sourceIds.isEmpty(),
                    pickerToggleKey = initial.id ?: "new-slot",
                    podcastFillModes = fillModes,
                    onPodcastFillModeChange = { sid, fillMode -> fillModes[sid] = fillMode },
                )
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
                            repeatUntilMinute = if (repeatHourly) untilMin else null,
                            weekdays = selectedDays.sorted(),
                            softEnd = softEnd,
                            sourceFillModes = currentFillModes,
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
