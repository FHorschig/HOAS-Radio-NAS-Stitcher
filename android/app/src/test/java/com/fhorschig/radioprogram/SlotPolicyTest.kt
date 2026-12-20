package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.playback.SlotEofAction
import com.fhorschig.radioprogram.playback.SlotPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.FadeSettings
import uniffi.radio_core.PlaybackItem
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastFillMode
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramSlot
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.SlotMatch
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import java.time.ZonedDateTime

class SlotPolicyTest {
    private val fade = FadeSettings(crossfadeMs = 1500, sameSourceCrossfadeMs = 500)

    private fun mkSource(id: String, type: SourceType): Source = Source(
        id = id,
        name = id,
        sourceType = type,
        url = if (type == SourceType.FILE) null else "https://example.com/$id",
        path = if (type == SourceType.FILE) "/music" else null,
        podcastOrder = PodcastOrder.NEWEST_FIRST,
        podcastAgeFilter = PodcastAgeFilter.ALL,
        parentSourceId = null,
        contentConfig = null,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
    )

    private fun mkItem(
        source: Source,
        softEnd: Boolean = true,
        fillModes: Map<String, PodcastFillMode> = emptyMap(),
        onFallback: Boolean = false,
        isManual: Boolean = false,
    ): PlaybackItem {
        val slot = ProgramSlot(
            id = "s1",
            name = "Morning",
            enabled = true,
            selectionMode = SelectionMode.QUEUE,
            startMinute = 8 * 60,
            endMinute = 8 * 60 + 15,
            repeatHourly = false,
            repeatUntilMinute = null,
            weekdays = listOf(0),
            softEnd = softEnd,
            sourceFillModes = fillModes,
            sortOrder = 0,
            sourceIds = listOf(source.id),
        )
        val match = SlotMatch(
            slot = slot,
            windowStart = "2026-03-02T08:00:00+01:00",
            windowEnd = "2026-03-02T08:15:00+01:00",
            isHourly = false,
        )
        return PlaybackItem(
            source = source,
            mediaTarget = "/x",
            isHttp = source.sourceType != SourceType.FILE,
            title = "Item",
            filePath = if (source.sourceType == SourceType.FILE) "song.mp3" else null,
            episode = null,
            slotMatch = match,
            onFallback = onFallback,
            isManual = isManual,
            durationSec = 180.0,
            resumePositionSec = 0.0,
        )
    }

    @Test
    fun isOverrunningSlotCoversFilePodcastRadioSoftEndAndCap() {
        val fileItem = mkItem(mkSource("m1", SourceType.FILE), softEnd = true)
        val podItem = mkItem(mkSource("p1", SourceType.PODCAST), softEnd = true)
        val radItem = mkItem(mkSource("r1", SourceType.RADIO), softEnd = true)
        val hardFile = mkItem(mkSource("m2", SourceType.FILE), softEnd = false)
        val after = ZonedDateTime.parse("2026-03-02T08:15:30+01:00")
        val before = ZonedDateTime.parse("2026-03-02T08:14:30+01:00")

        assertEquals(true to 1000L, SlotPolicy.isOverrunningSlot(fileItem, after, 1000L, null))
        assertEquals(true to 1000L, SlotPolicy.isOverrunningSlot(podItem, after, 1000L, null))
        assertEquals(false to null, SlotPolicy.isOverrunningSlot(radItem, after, 1000L, null))
        assertEquals(false to null, SlotPolicy.isOverrunningSlot(hardFile, after, 1000L, null))
        assertEquals(false to null, SlotPolicy.isOverrunningSlot(fileItem, before, 1000L, null))

        val capped = SlotPolicy.isOverrunningSlot(fileItem, after, 3_601_000L, 1000L)
        assertFalse(capped.first)
        assertEquals(1000L, capped.second)
        assertNull(SlotPolicy.isOverrunningSlot(fileItem, before, 1000L, 500L).second)
    }

    @Test
    fun slotWindowEndedAtEofAccountsForRemainingTailMs() {
        val item = mkItem(mkSource("m1", SourceType.FILE), softEnd = true)
        val preEof = ZonedDateTime.parse("2026-03-02T08:14:59+01:00")
        assertFalse(SlotPolicy.slotWindowEndedAtEof(item, preEof, 500L))
        assertTrue(SlotPolicy.slotWindowEndedAtEof(item, preEof, 1500L))
    }

    @Test
    fun decideSlotEofActionHonorsOverrunAndAllPodcastFillModes() {
        val before = ZonedDateTime.parse("2026-03-02T08:05:00+01:00")
        val after = ZonedDateTime.parse("2026-03-02T08:15:00+01:00")
        val podNext = mkItem(mkSource("p", SourceType.PODCAST), fillModes = mapOf("p" to PodcastFillMode.NEXT_SOURCE))
        val podAnother = mkItem(mkSource("p", SourceType.PODCAST), fillModes = mapOf("p" to PodcastFillMode.PLAY_ANOTHER))
        val podEnd = mkItem(mkSource("p", SourceType.PODCAST), fillModes = mapOf("p" to PodcastFillMode.END_EARLY))
        val fileItem = mkItem(mkSource("m", SourceType.FILE))

        assertEquals(SlotEofAction.CONSUME_SOURCE, SlotPolicy.decideSlotEofAction(podNext, before, 0L))
        assertEquals(SlotEofAction.NONE, SlotPolicy.decideSlotEofAction(podAnother, before, 0L))
        assertEquals(SlotEofAction.COMPLETE_SLOT, SlotPolicy.decideSlotEofAction(podEnd, before, 0L))
        assertEquals(SlotEofAction.COMPLETE_SLOT, SlotPolicy.decideSlotEofAction(fileItem, after, 0L))
        assertEquals(SlotEofAction.NONE, SlotPolicy.decideSlotEofAction(fileItem, before, 0L))
    }

    @Test
    fun eofLeadFadeMsRaisesToGlobalFadeWhenExitingSlot() {
        val fileItem = mkItem(mkSource("m", SourceType.FILE))
        val podItem = mkItem(mkSource("p", SourceType.PODCAST))
        val before = ZonedDateTime.parse("2026-03-02T08:10:00+01:00")
        val preExit = ZonedDateTime.parse("2026-03-02T08:14:59+01:00")

        assertEquals(500, SlotPolicy.eofLeadFadeMs(fileItem, null, fade, before, 500L))
        assertEquals(1500, SlotPolicy.eofLeadFadeMs(fileItem, null, fade, preExit, 2000L))
        assertEquals(0, SlotPolicy.eofLeadFadeMs(podItem, null, fade, before, 0L))
    }
}
