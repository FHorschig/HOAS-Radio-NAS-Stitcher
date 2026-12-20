package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.ui.buildEmptySlotDraft
import com.fhorschig.radioprogram.ui.clampPickerMinutes
import com.fhorschig.radioprogram.ui.formatEditorMinutes
import com.fhorschig.radioprogram.ui.isContentDraftDirty
import com.fhorschig.radioprogram.ui.isNewProgramDraftDirty
import com.fhorschig.radioprogram.ui.isProgramEditorDirty
import com.fhorschig.radioprogram.ui.isSettingsDirty
import com.fhorschig.radioprogram.ui.isSlotDraftDirty
import com.fhorschig.radioprogram.ui.isSourceDraftDirty
import com.fhorschig.radioprogram.ui.parseEditorTimeMinutes
import com.fhorschig.radioprogram.ui.sortSlotInputsByStart
import com.fhorschig.radioprogram.ui.toSlotInput
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.FadeSettings
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramDetail
import uniffi.radio_core.ProgramSlot
import uniffi.radio_core.RadioTimeWindow
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

class UnsavedChangesTest {
    private fun mkSlot(
        id: String = "slot-1",
        name: String = "News",
        weekdays: List<Int> = listOf(0, 1, 2, 3, 4),
        startMinute: Int = 480,
        endMinute: Int = 495,
        repeatHourly: Boolean = false,
        repeatUntilMinute: Int? = null,
    ): ProgramSlot = ProgramSlot(
        id = id,
        name = name,
        enabled = true,
        selectionMode = SelectionMode.QUEUE,
        startMinute = startMinute,
        endMinute = endMinute,
        repeatHourly = repeatHourly,
        repeatUntilMinute = repeatUntilMinute,
        weekdays = weekdays,
        softEnd = true,
        sourceFillModes = emptyMap(),
        sortOrder = 0,
        sourceIds = listOf("ard_0630"),
    )

    private fun mkProgram(
        sourceIds: List<String> = emptyList(),
        slots: List<ProgramSlot> = listOf(mkSlot()),
    ): ProgramDetail = ProgramDetail(
        id = "standardprogramm",
        name = "Standardprogramm",
        defaultSourceId = "nas_default",
        fallbackSourceId = "br3_live",
        sourceIds = sourceIds,
        crossfadeMs = 500,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
        slots = slots,
    )

    private fun mkSource(): Source = Source(
        id = "br3_live",
        name = "Bayern 3",
        sourceType = SourceType.RADIO,
        url = "https://dispatcher.rndfnk.com/br/br3/live/mp3/mid",
        path = null,
        podcastOrder = PodcastOrder.NEWEST_FIRST,
        podcastAgeFilter = PodcastAgeFilter.ALL,
        parentSourceId = null,
        contentConfig = null,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
    )

    @Test
    fun programEditorDirtyDetectsEditsAndRevertsIncludingFallbackDerivation() {
        val prog = mkProgram(sourceIds = emptyList())
        val baseSources = listOf("nas_default", "br3_live")
        val baseSlots = prog.slots.map { it.toSlotInput() }

        assertFalse(isProgramEditorDirty(prog, "Standardprogramm", "500", baseSources, baseSlots))
        assertTrue(isProgramEditorDirty(prog, "Standardprogramm 2", "500", baseSources, baseSlots))
        assertTrue(isProgramEditorDirty(prog, "Standardprogramm", "800", baseSources, baseSlots))
        assertTrue(isProgramEditorDirty(prog, "Standardprogramm", "500", listOf("br3_live", "nas_default"), baseSlots))
        assertTrue(isProgramEditorDirty(prog, "Standardprogramm", "500", baseSources, emptyList()))

        val reorderedDaysSlot = baseSlots[0].copy(weekdays = listOf(4, 3, 2, 1, 0))
        assertFalse(isProgramEditorDirty(prog, "Standardprogramm", "500", baseSources, listOf(reorderedDaysSlot)))
    }

    @Test
    fun slotDraftDirtyIgnoresWeekdayOrderAndTracksFieldEdits() {
        val initial = mkSlot(weekdays = listOf(0, 2, 4)).toSlotInput()
        assertFalse(
            isSlotDraftDirty(
                initial = initial,
                name = "News",
                enabled = true,
                startText = "08:00",
                endText = "08:15",
                repeatHourly = false,
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(4, 0, 2),
                selectedSources = listOf("ard_0630"),
            )
        )
        assertTrue(
            isSlotDraftDirty(
                initial = initial,
                name = "News Updated",
                enabled = true,
                startText = "08:00",
                endText = "08:15",
                repeatHourly = false,
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 2, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
        assertTrue(
            isSlotDraftDirty(
                initial = initial,
                name = "News",
                enabled = true,
                startText = "08:00",
                endText = "08:20",
                repeatHourly = false,
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 2, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
    }

    @Test
    fun sourceAndNewProgramDirtyChecksBehaveAsExpected() {
        val existing = mkSource()
        assertFalse(
            isSourceDraftDirty(
                initial = existing,
                name = "Bayern 3",
                type = SourceType.RADIO,
                url = "https://dispatcher.rndfnk.com/br/br3/live/mp3/mid",
                folderUri = "",
                order = PodcastOrder.NEWEST_FIRST,
                age = PodcastAgeFilter.ALL,
            )
        )
        assertTrue(
            isSourceDraftDirty(
                initial = existing,
                name = "Bayern 3",
                type = SourceType.PODCAST,
                url = "https://dispatcher.rndfnk.com/br/br3/live/mp3/mid",
                folderUri = "",
                order = PodcastOrder.NEWEST_FIRST,
                age = PodcastAgeFilter.ALL,
            )
        )
        assertFalse(
            isSourceDraftDirty(
                initial = null,
                name = "",
                type = SourceType.FILE,
                url = "",
                folderUri = "",
                order = PodcastOrder.NEWEST_FIRST,
                age = PodcastAgeFilter.ALL,
            )
        )

        val initProgSources = listOf("nas_default", "br3_live")
        assertFalse(isNewProgramDraftDirty(initProgSources, "", "500", initProgSources))
        assertTrue(isNewProgramDraftDirty(initProgSources, "Holiday", "500", initProgSources))
        assertTrue(isNewProgramDraftDirty(initProgSources, "", "250", initProgSources))
        assertTrue(isNewProgramDraftDirty(initProgSources, "", "500", listOf("br3_live")))
    }

    @Test
    fun contentDraftDirtyIgnoresOrderAndTracksConfigChanges() {
        val baseCfg = ContentConfig(
            radioWindow = RadioTimeWindow(420, 430, true, 1140, listOf(0, 1, 2)),
            podcastMode = null,
            episodeGuids = emptyList(),
            selectedDirs = listOf("rock", "jazz"),
            selectedFiles = emptyList(),
            excludedFiles = emptyList(),
            precacheEpisodes = false,
        )
        val reorderedCfg = baseCfg.copy(
            radioWindow = RadioTimeWindow(420, 430, true, 1140, listOf(2, 0, 1)),
            selectedDirs = listOf("jazz", "rock"),
        )
        assertFalse(
            isContentDraftDirty(
                initialName = "Nachrichten",
                initialParentId = "br3_live",
                initialOrder = PodcastOrder.NEWEST_FIRST,
                initialAge = PodcastAgeFilter.ALL,
                initialConfig = baseCfg,
                name = "Nachrichten",
                parentId = "br3_live",
                order = PodcastOrder.NEWEST_FIRST,
                age = PodcastAgeFilter.ALL,
                config = reorderedCfg,
            )
        )
        assertTrue(
            isContentDraftDirty(
                initialName = "Nachrichten",
                initialParentId = "br3_live",
                initialOrder = PodcastOrder.NEWEST_FIRST,
                initialAge = PodcastAgeFilter.ALL,
                initialConfig = baseCfg,
                name = "Nachrichten",
                parentId = "br3_live",
                order = PodcastOrder.NEWEST_FIRST,
                age = PodcastAgeFilter.ALL,
                config = baseCfg.copy(precacheEpisodes = true),
            )
        )
        assertTrue(
            isContentDraftDirty(
                initialName = "Nachrichten",
                initialParentId = "br3_live",
                initialOrder = PodcastOrder.NEWEST_FIRST,
                initialAge = PodcastAgeFilter.ALL,
                initialConfig = baseCfg,
                name = "Nachrichten",
                parentId = "br3_live",
                order = PodcastOrder.NEWEST_FIRST,
                age = PodcastAgeFilter.ALL,
                config = baseCfg.copy(
                    radioWindow = RadioTimeWindow(420, 435, true, 1140, listOf(0, 1, 2)),
                ),
            )
        )
    }

    @Test
    fun settingsDirtyTracksGlobalAndSameSourceChanges() {
        val saved = FadeSettings(crossfadeMs = 500, sameSourceCrossfadeMs = 250)
        assertFalse(isSettingsDirty(saved, "500", "250"))
        assertFalse(isSettingsDirty(saved, " 500 ", "250 "))
        assertTrue(isSettingsDirty(saved, "800", "250"))
        assertTrue(isSettingsDirty(saved, "500", "0"))
    }

    @Test
    fun sortSlotInputsClampPickerAndRepeatUntilDirtyWorkCorrectly() {
        val late = mkSlot(id = "s-late", name = "Evening", startMinute = 1200, endMinute = 1230).toSlotInput()
        val earlyB = mkSlot(id = "s-b", name = "Beta", startMinute = 480, endMinute = 500).toSlotInput()
        val earlyA = mkSlot(id = "s-a", name = "Alpha", startMinute = 480, endMinute = 495).toSlotInput()
        val sorted = sortSlotInputsByStart(listOf(late, earlyB, earlyA))
        assertEquals(listOf("Alpha", "Beta", "Evening"), sorted.map { it.name })

        assertEquals(0 to 0, clampPickerMinutes(-5))
        assertEquals(23 to 59, clampPickerMinutes(1440))

        val hourlyInit = mkSlot(
            id = "h1",
            name = "Hourly",
            startMinute = 480,
            endMinute = 490,
            repeatHourly = true,
            repeatUntilMinute = 1080,
        ).toSlotInput()
        assertFalse(
            isSlotDraftDirty(
                initial = hourlyInit,
                name = "Hourly",
                enabled = true,
                startText = "08:00",
                endText = "08:10",
                repeatHourly = true,
                repeatUntilText = "18:00",
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
        assertTrue(
            isSlotDraftDirty(
                initial = hourlyInit,
                name = "Hourly",
                enabled = true,
                startText = "08:00",
                endText = "08:10",
                repeatHourly = true,
                repeatUntilText = "",
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
    }

    @Test
    fun midnight2400FormattingAndParsingWorkCorrectly() {
        assertEquals("00:00", formatEditorMinutes(0))
        assertEquals("24:00", formatEditorMinutes(1440))
        assertEquals(0, parseEditorTimeMinutes("00:00"))
        assertEquals(1439, parseEditorTimeMinutes("23:59"))
        assertEquals(1440, parseEditorTimeMinutes("24:00"))
        assertNull(parseEditorTimeMinutes("24:01"))

        val eodSlot = mkSlot(
            id = "eod",
            name = "Late",
            startMinute = 1439,
            endMinute = 1440,
        ).toSlotInput()
        assertFalse(
            isSlotDraftDirty(
                initial = eodSlot,
                name = "Late",
                enabled = true,
                startText = "23:59",
                endText = "24:00",
                repeatHourly = false,
                repeatUntilText = "",
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
        assertTrue(
            isSlotDraftDirty(
                initial = eodSlot,
                name = "Late",
                enabled = true,
                startText = "23:59",
                endText = "23:59",
                repeatHourly = false,
                repeatUntilText = "",
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
    }

    @Test
    fun emptySlotDraftHasNoDefaultSource() {
        val draft = buildEmptySlotDraft(sortOrder = 3)
        assertEquals("", draft.name)
        assertTrue(draft.sourceIds.isEmpty())
        assertTrue(draft.softEnd)
        assertTrue(draft.sourceFillModes.isEmpty())
        assertEquals(3, draft.sortOrder)
    }

    @Test
    fun softEndAndFillModesTriggerDirtyChecks() {
        val initial = mkSlot().toSlotInput()
        assertTrue(
            isSlotDraftDirty(
                initial = initial,
                name = "News",
                enabled = true,
                startText = "08:00",
                endText = "08:15",
                repeatHourly = false,
                softEnd = false,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
            )
        )
        assertFalse(
            isSlotDraftDirty(
                initial = initial,
                name = "News",
                enabled = true,
                startText = "08:00",
                endText = "08:15",
                repeatHourly = false,
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
                sourceFillModes = mapOf("ard_0630" to uniffi.radio_core.PodcastFillMode.NEXT_SOURCE),
            )
        )
        assertTrue(
            isSlotDraftDirty(
                initial = initial,
                name = "News",
                enabled = true,
                startText = "08:00",
                endText = "08:15",
                repeatHourly = false,
                softEnd = true,
                mode = SelectionMode.QUEUE,
                selectedDays = listOf(0, 1, 2, 3, 4),
                selectedSources = listOf("ard_0630"),
                sourceFillModes = mapOf("ard_0630" to uniffi.radio_core.PodcastFillMode.END_EARLY),
            )
        )
    }
}
