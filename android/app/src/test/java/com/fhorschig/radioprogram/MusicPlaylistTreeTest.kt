package com.fhorschig.radioprogram

import androidx.compose.ui.state.ToggleableState
import com.fhorschig.radioprogram.i18n.Strings
import com.fhorschig.radioprogram.ui.MusicSelectionState
import com.fhorschig.radioprogram.ui.MusicTreeSort
import com.fhorschig.radioprogram.ui.VisibleTreeRow
import com.fhorschig.radioprogram.ui.buildMusicDirTree
import com.fhorschig.radioprogram.ui.buildQuickSlotFromContent
import com.fhorschig.radioprogram.ui.computeExpandAllTarget
import com.fhorschig.radioprogram.ui.countSelectedMusicFiles
import com.fhorschig.radioprogram.ui.dirSelectionState
import com.fhorschig.radioprogram.ui.filterMusicTree
import com.fhorschig.radioprogram.ui.flattenVisibleTree
import com.fhorschig.radioprogram.ui.formatRadioWindowSummary
import com.fhorschig.radioprogram.ui.isMusicFileSelected
import com.fhorschig.radioprogram.ui.toggleMusicDir
import com.fhorschig.radioprogram.ui.toggleMusicFile
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.RadioTimeWindow
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

class MusicPlaylistTreeTest {
    private val sampleFiles = listOf(
        "rock/a.mp3",
        "rock/b.opus",
        "rock/live/c.mp3",
        "jazz/d.flac",
        "standalone.mp3",
    )

    @Test
    fun dirToggleAndFileExclusionProduceTriStateAndAccurateCounts() {
        var sel = MusicSelectionState()
        assertEquals(0, countSelectedMusicFiles(sampleFiles, sel))
        assertEquals(ToggleableState.Off, dirSelectionState("rock", sampleFiles, sel))

        // Select rock/ -> selects all 3 tracks under rock/
        sel = toggleMusicDir("rock", sampleFiles, sel)
        assertEquals(3, countSelectedMusicFiles(sampleFiles, sel))
        assertEquals(ToggleableState.On, dirSelectionState("rock", sampleFiles, sel))
        assertEquals(ToggleableState.On, dirSelectionState("rock/live", sampleFiles, sel))
        assertTrue(isMusicFileSelected("rock/live/c.mp3", sel))

        // Exclude one file under rock/ -> rock becomes Indeterminate
        sel = toggleMusicFile("rock/b.opus", sel)
        assertEquals(2, countSelectedMusicFiles(sampleFiles, sel))
        assertFalse(isMusicFileSelected("rock/b.opus", sel))
        assertEquals(ToggleableState.Indeterminate, dirSelectionState("rock", sampleFiles, sel))

        // Toggling indeterminate rock/ selects all again and clears exclusion
        sel = toggleMusicDir("rock", sampleFiles, sel)
        assertEquals(3, countSelectedMusicFiles(sampleFiles, sel))
        assertEquals(ToggleableState.On, dirSelectionState("rock", sampleFiles, sel))
        assertTrue(sel.excludedFiles.isEmpty())

        // Toggling fully selected rock/ unselects all
        sel = toggleMusicDir("rock", sampleFiles, sel)
        assertEquals(0, countSelectedMusicFiles(sampleFiles, sel))
        assertEquals(ToggleableState.Off, dirSelectionState("rock", sampleFiles, sel))
    }

    @Test
    fun treeFilterAndSortingWorkForDirectoriesAndFiles() {
        val tree = buildMusicDirTree(sampleFiles)
        val filtered = filterMusicTree(tree, "opus")!!
        val searchRows = flattenVisibleTree(
            root = filtered,
            selection = MusicSelectionState(),
            sort = MusicTreeSort.NAME_ASC,
            expandedDirs = emptyMap(),
            forceExpandAll = true,
        )
        assertEquals(
            listOf("dir:rock", "file:rock/b.opus"),
            searchRows.map {
                when (it) {
                    is VisibleTreeRow.DirRow -> "dir:${it.path}"
                    is VisibleTreeRow.FileRow -> "file:${it.relPath}"
                }
            },
        )

        val sel = toggleMusicFile("jazz/d.flac", MusicSelectionState())
        val descTop = flattenVisibleTree(
            root = tree,
            selection = sel,
            sort = MusicTreeSort.NAME_DESC,
            expandedDirs = emptyMap(),
            forceExpandAll = false,
        ).filterIsInstance<VisibleTreeRow.DirRow>().map { it.name }
        assertEquals(listOf("rock", "jazz"), descTop)

        val selectedFirstTop = flattenVisibleTree(
            root = tree,
            selection = sel,
            sort = MusicTreeSort.SELECTED_FIRST,
            expandedDirs = emptyMap(),
            forceExpandAll = false,
        ).filterIsInstance<VisibleTreeRow.DirRow>().map { it.name }
        assertEquals(listOf("jazz", "rock"), selectedFirstTop)
    }

    @Test
    fun radioWindowSummaryAndQuickSlotMatchWindowConfig() {
        val win = RadioTimeWindow(
            startMinute = 420,
            endMinute = 430,
            repeatHourly = true,
            repeatUntilMinute = 1140,
            weekdays = listOf(0, 1, 2, 3, 4, 5, 6),
        )
        val summaryEn = formatRadioWindowSummary(Strings.en, win)
        assertTrue(summaryEn.contains("07:00–07:10"))
        assertTrue(summaryEn.contains("19:00"))
        assertTrue(summaryEn.contains("daily"))

        val content = Source(
            id = "c-news",
            name = "Nachrichten",
            sourceType = SourceType.RADIO,
            url = "https://example.com/br3",
            path = null,
            podcastOrder = PodcastOrder.NEWEST_FIRST,
            podcastAgeFilter = PodcastAgeFilter.ALL,
            parentSourceId = "br3_live",
            contentConfig = ContentConfig(
                radioWindow = win,
                podcastMode = null,
                episodeGuids = emptyList(),
                selectedDirs = emptyList(),
                selectedFiles = emptyList(),
                excludedFiles = emptyList(),
                precacheEpisodes = false,
            ),
            createdAt = "2026-01-01T00:00:00Z",
            updatedAt = "2026-01-01T00:00:00Z",
        )
        val slot = buildQuickSlotFromContent(content, sortOrder = 2)
        assertEquals("Nachrichten", slot.name)
        assertEquals(420, slot.startMinute)
        assertEquals(430, slot.endMinute)
        assertTrue(slot.repeatHourly)
        assertEquals(1140, slot.repeatUntilMinute)
        assertEquals(listOf("c-news"), slot.sourceIds)
        assertEquals(2, slot.sortOrder)
    }

    @Test
    fun expandAllToggleSwitchesBetweenExpandAndCollapse() {
        val dirs = listOf("rock", "rock/live", "jazz")
        assertTrue(computeExpandAllTarget(dirs, emptyMap()))
        assertTrue(computeExpandAllTarget(dirs, mapOf("rock" to false)))
        assertFalse(computeExpandAllTarget(dirs, mapOf("rock" to true)))
        assertFalse(computeExpandAllTarget(dirs, dirs.associateWith { true }))
    }
}
