package com.friedrichhauser.radio

import com.friedrichhauser.radio.playback.QueueCatalogItem
import com.friedrichhauser.radio.ui.TrackSongTarget
import com.friedrichhauser.radio.ui.buildFallbackSongDetails
import com.friedrichhauser.radio.ui.resolveFileRootSource
import com.friedrichhauser.radio.ui.toBrowserEntry
import com.friedrichhauser.radio.ui.trackSongTargetFromQueueItem
import com.friedrichhauser.radio.ui.trackSongTargetFromUpcoming
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import uniffi.radio_core.MusicPlayStats
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import uniffi.radio_core.TrackVoteState
import uniffi.radio_core.UpcomingEntry

class TrackSongDetailsTest {
    private fun upcoming(
        sourceType: SourceType = SourceType.FILE,
        filePath: String? = "Album\\01 Track.mp3",
        title: String = "Track One",
    ) = UpcomingEntry(
        index = 0,
        isCurrent = false,
        isManual = false,
        manualId = null,
        startsAt = "2026-12-24T19:00:00Z",
        endsAt = null,
        durationSec = 185.0,
        durationEstimated = false,
        truncated = false,
        title = title,
        sourceId = "src-child",
        sourceName = "Music Folder",
        sourceType = sourceType,
        filePath = filePath,
        episodeGuid = null,
        slotId = null,
        slotName = null,
        slotWindowStart = null,
        slotSelectionMode = null,
        onFallback = false,
        deckIndex = 0,
        canReorder = true,
        canRemove = true,
        canSkipSlot = false,
    )

    private fun source(id: String, name: String, parentId: String? = null) = Source(
        id = id,
        name = name,
        sourceType = SourceType.FILE,
        url = null,
        path = "content://tree/$id",
        podcastOrder = PodcastOrder.NEWEST_FIRST,
        podcastAgeFilter = PodcastAgeFilter.ALL,
        parentSourceId = parentId,
        contentConfig = null,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
    )

    @Test
    fun upcomingFileEntryProducesNormalizedTarget() {
        val target = trackSongTargetFromUpcoming(upcoming(filePath = "/Album\\01 Track.mp3/"))
        assertEquals("src-child", target?.sourceId)
        assertEquals("Music Folder", target?.sourceName)
        assertEquals("Album/01 Track.mp3", target?.filePath)
        assertEquals("Track One", target?.title)
        assertEquals(185.0, target?.durationSec)
    }

    @Test
    fun upcomingPodcastRadioAndBlankPathEntriesReturnNull() {
        assertNull(trackSongTargetFromUpcoming(upcoming(sourceType = SourceType.PODCAST)))
        assertNull(trackSongTargetFromUpcoming(upcoming(sourceType = SourceType.RADIO)))
        assertNull(trackSongTargetFromUpcoming(upcoming(filePath = "   ")))
        assertNull(trackSongTargetFromUpcoming(upcoming(filePath = null)))
    }

    @Test
    fun queueCatalogFileItemProducesTargetAndPodcastReturnsNull() {
        val fileItem = QueueCatalogItem(
            sourceId = "root-1",
            sourceName = "Local Music",
            sourceType = SourceType.FILE,
            title = "Song A",
            subtitle = "rock/song_a.flac",
            filePath = "\\rock\\song_a.flac",
            durationSec = 210.0,
        )
        val podcastItem = fileItem.copy(sourceType = SourceType.PODCAST, filePath = null)
        val target = trackSongTargetFromQueueItem(fileItem)
        assertEquals("rock/song_a.flac", target?.filePath)
        assertEquals("Song A", target?.title)
        assertNull(trackSongTargetFromQueueItem(podcastItem))
    }

    @Test
    fun resolveFileRootSourceFollowsParentSourceId() {
        val root = source(id = "root-1", name = "Root Music")
        val child = source(id = "child-1", name = "80s", parentId = "root-1")
        val orphan = source(id = "orphan-1", name = "Orphan", parentId = "missing")
        val all = listOf(root, child, orphan)
        assertEquals(root, resolveFileRootSource(all, "child-1"))
        assertEquals(root, resolveFileRootSource(all, "root-1"))
        assertEquals(orphan, resolveFileRootSource(all, "orphan-1"))
        assertNull(resolveFileRootSource(all, "nope"))
    }

    @Test
    fun buildFallbackSongDetailsAndToBrowserEntryPopulateFields() {
        val root = source(id = "root-1", name = "Root Music")
        val target = TrackSongTarget("child-1", "80s", "mix/track.mp3", "My Track", 200.0)
        val vote = TrackVoteState("mix/track.mp3", 1, 2, 1.5, null, 1.5, 2.75)
        val stats = MusicPlayStats("mix/track.mp3", 7, "2026-12-20T12:00:00Z")
        val details = buildFallbackSongDetails(target, root, vote, stats)
        val entry = toBrowserEntry(target, details)
        assertEquals("root-1", details.sourceId)
        assertEquals("Root Music", details.sourceName)
        assertEquals("MP3", details.formatName)
        assertEquals(2, entry.likeCount)
        assertEquals(7, entry.playCount)
        assertEquals(2.75, entry.effectiveWeight, 0.001)
    }
}
