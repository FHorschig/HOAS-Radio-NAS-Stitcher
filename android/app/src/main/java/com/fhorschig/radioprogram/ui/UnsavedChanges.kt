package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.RoseErr
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.FadeSettings
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramDetail
import uniffi.radio_core.ProgramSlot
import uniffi.radio_core.ProgramSlotInput
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import java.util.Locale

internal fun formatEditorMinutes(mins: Int): String {
    val h = (mins / 60).coerceIn(0, 24)
    val m = (mins % 60).coerceIn(0, 59)
    return String.format(Locale.ROOT, "%02d:%02d", h, m)
}

internal fun initialProgramSources(program: ProgramDetail): List<String> =
    program.sourceIds.ifEmpty {
        listOf(program.defaultSourceId, program.fallbackSourceId)
            .filter { it.isNotBlank() }
            .distinct()
    }

internal fun normalizedFillModes(
    sourceIds: List<String>,
    rawModes: Map<String, uniffi.radio_core.PodcastFillMode>,
): Map<String, uniffi.radio_core.PodcastFillMode> =
    sourceIds.sorted().associateWith {
        rawModes[it] ?: uniffi.radio_core.PodcastFillMode.NEXT_SOURCE
    }

internal fun ProgramSlot.toSlotInput(sortOrderOverride: Int = sortOrder): ProgramSlotInput =
    ProgramSlotInput(
        id = id,
        name = name,
        enabled = enabled,
        selectionMode = selectionMode,
        startMinute = startMinute,
        endMinute = endMinute,
        repeatHourly = repeatHourly,
        repeatUntilMinute = repeatUntilMinute,
        weekdays = weekdays.sorted(),
        softEnd = softEnd,
        sourceFillModes = sourceFillModes.filterKeys { it in sourceIds },
        sortOrder = sortOrderOverride,
        sourceIds = sourceIds,
    )

internal fun sortSlotInputsByStart(slots: List<ProgramSlotInput>): List<ProgramSlotInput> =
    slots.sortedWith(
        compareBy<ProgramSlotInput> { it.startMinute }
            .thenBy { it.endMinute }
            .thenBy { it.name.lowercase() }
    )

internal fun isProgramEditorDirty(
    program: ProgramDetail,
    name: String,
    crossfade: String = program.crossfadeMs.toString(),
    programSources: List<String>,
    slots: List<ProgramSlotInput>,
): Boolean {
    if (name != program.name) return true
    if (crossfade != program.crossfadeMs.toString()) return true
    if (programSources != initialProgramSources(program)) return true
    val baselineSlots = program.slots.mapIndexed { idx, s ->
        s.toSlotInput(sortOrderOverride = idx).copy(
            sourceFillModes = normalizedFillModes(s.sourceIds, s.sourceFillModes),
        )
    }
    val normalizedCurrent = slots.mapIndexed { idx, s ->
        s.copy(
            sortOrder = idx,
            weekdays = s.weekdays.sorted(),
            sourceFillModes = normalizedFillModes(s.sourceIds, s.sourceFillModes),
        )
    }
    return normalizedCurrent != baselineSlots
}

internal fun isSlotDraftDirty(
    initial: ProgramSlotInput,
    name: String,
    enabled: Boolean,
    startText: String,
    endText: String,
    repeatHourly: Boolean,
    repeatUntilText: String = "",
    softEnd: Boolean,
    mode: SelectionMode,
    selectedDays: List<Int>,
    selectedSources: List<String>,
    sourceFillModes: Map<String, uniffi.radio_core.PodcastFillMode> = emptyMap(),
): Boolean {
    val initUntil = if (initial.repeatHourly) {
        initial.repeatUntilMinute?.let(::formatEditorMinutes).orEmpty()
    } else {
        ""
    }
    val curUntil = if (repeatHourly) repeatUntilText else ""
    return name != initial.name ||
        enabled != initial.enabled ||
        startText != formatEditorMinutes(initial.startMinute) ||
        endText != formatEditorMinutes(initial.endMinute) ||
        repeatHourly != initial.repeatHourly ||
        curUntil != initUntil ||
        softEnd != initial.softEnd ||
        mode != initial.selectionMode ||
        selectedDays.sorted() != initial.weekdays.sorted() ||
        selectedSources != initial.sourceIds ||
        normalizedFillModes(selectedSources, sourceFillModes) !=
        normalizedFillModes(initial.sourceIds, initial.sourceFillModes)
}

internal fun isSourceDraftDirty(
    initial: Source?,
    name: String,
    type: SourceType,
    url: String,
    folderUri: String,
    order: PodcastOrder,
    age: PodcastAgeFilter,
): Boolean {
    return name != initial?.name.orEmpty() ||
        type != (initial?.sourceType ?: SourceType.FILE) ||
        url != initial?.url.orEmpty() ||
        folderUri != initial?.path.orEmpty() ||
        order != (initial?.podcastOrder ?: PodcastOrder.NEWEST_FIRST) ||
        age != (initial?.podcastAgeFilter ?: PodcastAgeFilter.ALL)
}

internal fun isContentDraftDirty(
    initialName: String,
    initialParentId: String,
    initialOrder: PodcastOrder,
    initialAge: PodcastAgeFilter,
    initialConfig: ContentConfig,
    name: String,
    parentId: String,
    order: PodcastOrder,
    age: PodcastAgeFilter,
    config: ContentConfig,
): Boolean {
    return name != initialName ||
        parentId != initialParentId ||
        order != initialOrder ||
        age != initialAge ||
        normalizeContentConfigForCompare(config) != normalizeContentConfigForCompare(initialConfig)
}

private fun normalizeContentConfigForCompare(cfg: ContentConfig): ContentConfig =
    ContentConfig(
        radioWindow = cfg.radioWindow?.copy(weekdays = cfg.radioWindow!!.weekdays.sorted().distinct()),
        podcastMode = cfg.podcastMode,
        episodeGuids = cfg.episodeGuids.distinct().sorted(),
        selectedDirs = cfg.selectedDirs.distinct().sorted(),
        selectedFiles = cfg.selectedFiles.distinct().sorted(),
        excludedFiles = cfg.excludedFiles.distinct().sorted(),
        precacheEpisodes = cfg.precacheEpisodes,
    )

internal fun isNewProgramDraftDirty(
    initialSources: List<String>,
    name: String,
    crossfade: String = "500",
    programSources: List<String>,
): Boolean {
    return name.isNotEmpty() ||
        crossfade != "500" ||
        programSources != initialSources
}

internal fun isSettingsDirty(
    saved: FadeSettings,
    globalText: String,
    sameSourceText: String,
): Boolean {
    return globalText.trim() != saved.crossfadeMs.toString() ||
        sameSourceText.trim() != saved.sameSourceCrossfadeMs.toString()
}

@Composable
internal fun UnsavedChangesDialog(
    strings: AppStrings,
    onStay: () -> Unit,
    onDiscard: () -> Unit,
    onSaveAndLeave: (() -> Unit)? = null,
    saving: Boolean = false,
) {
    AlertDialog(
        onDismissRequest = { if (!saving) onStay() },
        title = { Text(strings.unsavedTitle) },
        text = { Text(strings.unsavedPrompt) },
        confirmButton = {
            if (onSaveAndLeave != null) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(enabled = !saving, onClick = onDiscard) {
                        Text(strings.unsavedDiscard, color = RoseErr)
                    }
                    Button(enabled = !saving, onClick = onSaveAndLeave) {
                        Text(strings.unsavedSaveLeave)
                    }
                }
            } else {
                TextButton(enabled = !saving, onClick = onDiscard) {
                    Text(strings.unsavedDiscard, color = RoseErr)
                }
            }
        },
        dismissButton = {
            TextButton(enabled = !saving, onClick = onStay) {
                Text(strings.unsavedStay)
            }
        },
    )
}
