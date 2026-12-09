package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.ui.PickerScope
import com.fhorschig.radioprogram.ui.filterPickerSources
import com.fhorschig.radioprogram.ui.reorderSourceIds
import org.junit.Assert.assertEquals
import org.junit.Test
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

class ReorderableSourceListTest {
    private fun mkSource(
        id: String,
        name: String,
        type: SourceType,
        url: String? = null,
        path: String? = null,
        parentSourceId: String? = null,
    ): Source = Source(
        id = id,
        name = name,
        sourceType = type,
        url = url,
        path = path,
        podcastOrder = PodcastOrder.NEWEST_FIRST,
        podcastAgeFilter = PodcastAgeFilter.ALL,
        parentSourceId = parentSourceId,
        contentConfig = null,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
    )

    @Test
    fun reorderSourceIdsMovesItemsAndIgnoresInvalidIndices() {
        val initial = listOf("nas", "antenne", "br3", "pod")
        assertEquals(listOf("br3", "nas", "antenne", "pod"), reorderSourceIds(initial, 2, 0))
        assertEquals(listOf("antenne", "br3", "nas", "pod"), reorderSourceIds(initial, 0, 2))
        assertEquals(initial, reorderSourceIds(initial, -1, 1))
        assertEquals(initial, reorderSourceIds(initial, 0, 99))
        assertEquals(initial, reorderSourceIds(initial, 1, 1))
    }

    @Test
    fun filterPickerSourcesSearchesMetadataFiltersTypeScopeAndSortsAddedLast() {
        val sources = listOf(
            mkSource("s1", "Bayern 3", SourceType.RADIO, url = "https://br.de/br3.mp3"),
            mkSource("s2", "Antenne Bayern", SourceType.RADIO, url = "https://antenne.de/live"),
            mkSource("s3", "Morning News", SourceType.PODCAST, url = "https://wdr.de/0630.xml"),
            mkSource("s4", "USB Hits", SourceType.FILE, path = "content://tree/primary%3AHits"),
            mkSource("c1", "Nachrichten", SourceType.RADIO, url = "https://br.de/br3.mp3", parentSourceId = "s1"),
        )

        val unfiltered = filterPickerSources(
            sources = sources,
            query = "",
            filterType = null,
            selectedIds = setOf("s2", "s3"),
        )
        assertEquals(listOf("s1", "c1", "s4", "s2", "s3"), unfiltered.map { it.id })

        val onlyRadio = filterPickerSources(
            sources = sources,
            query = "antenne.de",
            filterType = SourceType.RADIO,
            selectedIds = emptySet(),
        )
        assertEquals(listOf("s2"), onlyRadio.map { it.id })

        val byTypeName = filterPickerSources(
            sources = sources,
            query = "podcast",
            filterType = null,
            selectedIds = emptySet(),
        )
        assertEquals(listOf("s3"), byTypeName.map { it.id })

        val contentOnly = filterPickerSources(
            sources = sources,
            query = "Bayern 3",
            filterType = null,
            selectedIds = emptySet(),
            scope = PickerScope.CONTENT,
        )
        assertEquals(listOf("c1"), contentOnly.map { it.id })

        val rootsOnly = filterPickerSources(
            sources = sources,
            query = "",
            filterType = SourceType.RADIO,
            selectedIds = emptySet(),
            scope = PickerScope.SOURCES,
        )
        assertEquals(listOf("s2", "s1"), rootsOnly.map { it.id })
    }
}
