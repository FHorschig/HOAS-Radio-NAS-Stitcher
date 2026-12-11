package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.playback.TransitionCoordinator
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.PlaybackItem
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

class TransitionCoordinatorTest {
    private fun mkItem(title: String = "Track A"): PlaybackItem = PlaybackItem(
        source = Source(
            id = "nas_default",
            name = "Music",
            sourceType = SourceType.FILE,
            url = null,
            path = "tree/music",
            podcastOrder = PodcastOrder.NEWEST_FIRST,
            podcastAgeFilter = PodcastAgeFilter.ALL,
            parentSourceId = null,
            contentConfig = null,
            createdAt = "2026-01-01T00:00:00Z",
            updatedAt = "2026-01-01T00:00:00Z",
        ),
        mediaTarget = "$title.mp3",
        isHttp = false,
        title = title,
        filePath = "$title.mp3",
        episode = null,
        slotMatch = null,
        onFallback = false,
        isManual = false,
        durationSec = 180.0,
        resumePositionSec = 0.0,
    )

    @Test
    fun happyPathPreTriggerIgnoresStateEndedUntilActivated() {
        val coord = TransitionCoordinator()
        val cur = mkItem("A")
        assertTrue(coord.canPreTrigger(cur))

        val tok = coord.beginPreTrigger(cur)
        assertEquals(0L, tok)
        assertFalse(coord.canPreTrigger(cur))
        assertTrue(coord.shouldIgnoreStateEnded(cur))

        coord.onItemActivated()
        val next = mkItem("B")
        assertTrue(coord.canPreTrigger(next))
        assertFalse(coord.shouldIgnoreStateEnded(next))
    }

    @Test
    fun pauseDuringPreTriggerAbortsAndReEnablesStateEndedAndReTrigger() {
        val coord = TransitionCoordinator()
        val cur = mkItem("Paused Mid-PreTrigger")
        val prepTok = coord.beginPreTrigger(cur)
        assertTrue(coord.shouldIgnoreStateEnded(cur))

        val pausedTok = coord.onPaused()
        assertFalse(coord.isTokenCurrent(prepTok))
        assertTrue(coord.isTokenCurrent(pausedTok))
        assertFalse(coord.shouldIgnoreStateEnded(cur))
        assertTrue(coord.canPreTrigger(cur))
    }

    @Test
    fun exhaustedPrepareFailureClearsInFlightSoStateEndedStillFires() {
        val coord = TransitionCoordinator()
        val cur = mkItem("Track With Broken Fallback")
        coord.beginPreTrigger(cur)
        assertTrue(coord.shouldIgnoreStateEnded(cur))

        coord.onPreTriggerFailed()
        assertFalse(coord.shouldIgnoreStateEnded(cur))
        assertFalse(coord.canPreTrigger(cur))

        coord.finishPreTriggerAttempt(cur)
        assertFalse(coord.shouldIgnoreStateEnded(cur))
    }

    @Test
    fun finishPreTriggerAttemptResetsOnlyMatchingInFlightItem() {
        val coord = TransitionCoordinator()
        val a = mkItem("A")
        val b = mkItem("B")
        coord.beginPreTrigger(a)
        coord.finishPreTriggerAttempt(b)
        assertTrue(coord.shouldIgnoreStateEnded(a))

        coord.finishPreTriggerAttempt(a)
        assertFalse(coord.shouldIgnoreStateEnded(a))
        assertFalse(coord.canPreTrigger(a))
    }

    @Test
    fun stopBumpsTokenAndResetsAllPreTriggerState() {
        val coord = TransitionCoordinator()
        val cur = mkItem("Stopped")
        val tok0 = coord.beginPreTrigger(cur)
        val tok1 = coord.onStopped()

        assertFalse(coord.isTokenCurrent(tok0))
        assertTrue(coord.isTokenCurrent(tok1))
        assertFalse(coord.shouldIgnoreStateEnded(cur))
        assertTrue(coord.canPreTrigger(cur))
    }
}
