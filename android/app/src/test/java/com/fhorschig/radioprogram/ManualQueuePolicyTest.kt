package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.playback.ManualQueuePolicy
import com.fhorschig.radioprogram.playback.UiStreamState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.FadeSettings
import uniffi.radio_core.ManualQueueEntry
import uniffi.radio_core.ManualQueueInput
import uniffi.radio_core.PlaybackItem
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramCreateInput
import uniffi.radio_core.RadioCore
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import java.io.File

class ManualQueuePolicyTest {
    private fun mkSource(id: String, type: SourceType = SourceType.FILE): Source = Source(
        id = id,
        name = id,
        sourceType = type,
        url = if (type == SourceType.FILE) null else "https://example.com/$id",
        path = if (type == SourceType.FILE) "" else null,
        podcastOrder = PodcastOrder.NEWEST_FIRST,
        podcastAgeFilter = PodcastAgeFilter.ALL,
        parentSourceId = null,
        contentConfig = null,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
    )

    private fun mkItem(isManual: Boolean): PlaybackItem = PlaybackItem(
        source = mkSource("nas_default", SourceType.FILE),
        mediaTarget = "track.mp3",
        isHttp = false,
        title = "track",
        filePath = "track.mp3",
        episode = null,
        slotMatch = null,
        onFallback = false,
        isManual = isManual,
        durationSec = 120.0,
        resumePositionSec = 0.0,
    )

    private fun mkManual(sourceId: String, type: SourceType): ManualQueueEntry = ManualQueueEntry(
        id = "m1",
        sourceId = sourceId,
        sourceName = sourceId,
        sourceType = type,
        title = "Manual",
        filePath = if (type == SourceType.FILE) "x.mp3" else null,
        episode = null,
        durationSec = 100.0,
    )

    @Test
    fun shouldPreemptLiveRadioChecksStateSourceTypeAndQueue() {
        assertTrue(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.PLAYING, SourceType.RADIO, true))
        assertTrue(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.CONNECTING, SourceType.RADIO, true))
        assertFalse(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.PAUSED, SourceType.RADIO, true))
        assertFalse(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.IDLE, SourceType.RADIO, true))
        assertFalse(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.PLAYING, SourceType.RADIO, false))
        assertFalse(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.PLAYING, SourceType.FILE, true))
        assertFalse(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.PLAYING, SourceType.PODCAST, true))
        assertFalse(ManualQueuePolicy.shouldPreemptLiveRadio(UiStreamState.PLAYING, null, true))
    }

    @Test
    fun eofLeadFadeMsRespectsManualEntryTypeAndSourceDifference() {
        val cur = mkSource("nas_default", SourceType.FILE)
        val fades = FadeSettings(crossfadeMs = 1500, sameSourceCrossfadeMs = 400)
        assertEquals(400, ManualQueuePolicy.eofLeadFadeMs(cur, null, fades))
        assertEquals(0, ManualQueuePolicy.eofLeadFadeMs(cur, mkManual("pod", SourceType.PODCAST), fades))
        assertEquals(1500, ManualQueuePolicy.eofLeadFadeMs(cur, mkManual("nas_2", SourceType.FILE), fades))
        assertEquals(400, ManualQueuePolicy.eofLeadFadeMs(cur, mkManual("nas_default", SourceType.FILE), fades))
    }

    @Test
    fun shouldMarkSourceFailedIsolatesManualItems() {
        assertFalse(ManualQueuePolicy.shouldMarkSourceFailed(mkItem(isManual = true)))
        assertTrue(ManualQueuePolicy.shouldMarkSourceFailed(mkItem(isManual = false)))
    }

    @Test
    fun inMemoryManualQueueAccessorsIsolateProgramsAndCleanOnDelete() {
        val tmp = File.createTempFile("manual_policy_", ".db")
        try {
            val core = RadioCore.open(tmp.absolutePath, 7u)
            val p2 = core.createProgram(ProgramCreateInput("Alt", listOf("nas_default"), 500))
            core.setActiveProgramId(p2.id)

            assertFalse(core.hasManualQueueFor(p2.id))
            assertEquals(0, core.manualQueueCountFor(p2.id))
            assertNull(core.peekManualQueueFor(p2.id))

            val added = core.enqueueManualItem(ManualQueueInput("nas_default", "song.mp3", null, 90.0))
            assertTrue(core.hasManualQueueFor(p2.id))
            assertEquals(1, core.manualQueueCountFor(p2.id))
            assertEquals(added.id, core.peekManualQueueFor(p2.id)?.id)
            assertFalse(core.hasManualQueueFor("standardprogramm"))
            assertEquals(0, core.manualQueueCountFor("standardprogramm"))

            assertTrue(core.removeManualItem(added.id))
            assertFalse(core.hasManualQueueFor(p2.id))
            assertEquals(0, core.manualQueueCountFor(p2.id))

            core.enqueueManualItem(ManualQueueInput("nas_default", "b.mp3", null, 90.0))
            assertEquals(1, core.manualQueueCountFor(p2.id))
            core.deleteProgram(p2.id)
            assertEquals(0, core.manualQueueCountFor(p2.id))
            assertNull(core.peekManualQueueFor(p2.id))
        } finally {
            tmp.delete()
        }
    }
}
