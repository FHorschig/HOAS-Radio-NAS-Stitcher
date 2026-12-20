package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.i18n.Strings
import com.fhorschig.radioprogram.media.SafMediaLibrary
import com.fhorschig.radioprogram.playback.CrossfadeMath
import com.fhorschig.radioprogram.playback.PlaybackEngine
import com.fhorschig.radioprogram.playback.PlaybackUiState
import com.fhorschig.radioprogram.playback.RadioPlaybackService
import com.fhorschig.radioprogram.playback.UiStreamState
import com.fhorschig.radioprogram.playback.VoteVisuals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramSlot
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.SlotMatch
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

class PlaybackUiStateTest {
    private fun mkSource(type: SourceType, name: String = "Src"): Source = Source(
        id = "s1",
        name = name,
        sourceType = type,
        url = "https://example.com/stream",
        path = "",
        podcastOrder = PodcastOrder.NEWEST_FIRST,
        podcastAgeFilter = PodcastAgeFilter.ALL,
        parentSourceId = null,
        contentConfig = null,
        createdAt = "2026-01-01T00:00:00Z",
        updatedAt = "2026-01-01T00:00:00Z",
    )

    private fun mkSlotMatch(name: String = "Morning News"): SlotMatch = SlotMatch(
        slot = ProgramSlot(
            id = "slot1",
            name = name,
            enabled = true,
            selectionMode = SelectionMode.QUEUE,
            startMinute = 480,
            endMinute = 495,
            repeatHourly = false,
            repeatUntilMinute = null,
            weekdays = listOf(0, 1, 2, 3, 4),
            softEnd = true,
            sourceFillModes = emptyMap(),
            sortOrder = 0,
            sourceIds = listOf("s1"),
        ),
        windowStart = "2026-04-06T08:00:00+02:00",
        windowEnd = "2026-04-06T08:15:00+02:00",
        isHourly = false,
    )

    @Test
    fun idleStateDisablesSkipAndVote() {
        val idle = PlaybackUiState(state = UiStreamState.IDLE)
        assertFalse(idle.isActive)
        assertFalse(idle.isPaused)
        assertFalse(idle.canSkip)
        assertFalse(idle.canVote)
    }

    @Test
    fun localFileStateEnablesSkipAndVoteAndPause() {
        val playing = PlaybackUiState(
            state = UiStreamState.PLAYING,
            activeProgramName = "Standardprogramm",
            title = "My Song",
            source = mkSource(SourceType.FILE, "Local Music"),
            filePath = "album/song.mp3",
        )
        assertTrue(playing.isActive)
        assertFalse(playing.isPaused)
        assertTrue(playing.canSkipSong)
        assertTrue(playing.canSkip)
        assertTrue(playing.canVote)

        val paused = playing.copy(state = UiStreamState.PAUSED)
        assertTrue(paused.isActive)
        assertTrue(paused.isPaused)
        assertTrue(paused.canSkip)
        assertTrue(paused.canVote)

        val (title, subtitle) = RadioPlaybackService.formatNotificationText(paused)
        assertEquals("My Song", title)
        assertEquals("Local Music · Paused", subtitle)
    }

    @Test
    fun radioAndPodcastSlotCapabilitiesAndNotificationText() {
        val radioNoSlot = PlaybackUiState(
            state = UiStreamState.PLAYING,
            title = "Bayern 3",
            source = mkSource(SourceType.RADIO, "Bayern 3"),
            onFallback = true,
        )
        assertFalse(radioNoSlot.canSkip)
        assertFalse(radioNoSlot.canVote)
        val (rTitle, rSub) = RadioPlaybackService.formatNotificationText(radioNoSlot)
        assertEquals("Bayern 3", rTitle)
        assertEquals("Bayern 3 · Fallback", rSub)

        val radioInSlot = radioNoSlot.copy(slotMatch = mkSlotMatch("News"), onFallback = false)
        assertTrue(radioInSlot.canSkipSlot)
        assertTrue(radioInSlot.canSkip)
        assertFalse(radioInSlot.canVote)
        val (_, slotSub) = RadioPlaybackService.formatNotificationText(radioInSlot)
        assertEquals("Bayern 3 · News", slotSub)

        val podcast = PlaybackUiState(
            state = UiStreamState.PLAYING,
            title = "0630 - Today",
            source = mkSource(SourceType.PODCAST, "0630"),
        )
        assertTrue(podcast.canSkip)
        assertFalse(podcast.canVote)
    }

    @Test
    fun stringsContainPauseAndSkipLabelsInBothLanguages() {
        assertEquals("Pause", Strings.de.pause)
        assertEquals("Pausiert", Strings.de.statusPaused)
        assertEquals("Überspringen", Strings.de.skip)
        assertEquals("Pause", Strings.en.pause)
        assertEquals("Paused", Strings.en.statusPaused)
        assertEquals("Skip", Strings.en.skip)
    }

    @Test
    fun fallbackRetryDelayUsesLongerIntervalForEmptyPodcast() {
        assertEquals(
            PlaybackEngine.EMPTY_PRIMARY_RETRY_MS,
            PlaybackEngine.fallbackRetryDelayMs("no_eligible_episodes", null),
        )
        assertEquals(
            PlaybackEngine.FALLBACK_RETRY_MS,
            PlaybackEngine.fallbackRetryDelayMs(null, "rss_fetch_failed", 0),
        )
        assertEquals(
            PlaybackEngine.FALLBACK_RETRY_MS * 2,
            PlaybackEngine.fallbackRetryDelayMs(null, "decode_failed", 1),
        )
        assertEquals(
            PlaybackEngine.MAX_FALLBACK_RETRY_MS,
            PlaybackEngine.fallbackRetryDelayMs(null, "decode_failed", 10),
        )
        assertEquals(
            PlaybackEngine.FALLBACK_RETRY_MS,
            PlaybackEngine.fallbackRetryDelayMs("no_eligible_episodes", "rss_fetch_failed"),
        )
    }

    @Test
    fun folderCacheFreshnessRespectsTtlAndNonEmpty() {
        assertTrue(SafMediaLibrary.isCacheFresh(expiresAtMs = 10_000L, nowMs = 9_999L, fileCount = 3))
        assertFalse(SafMediaLibrary.isCacheFresh(expiresAtMs = 10_000L, nowMs = 10_000L, fileCount = 3))
        assertFalse(SafMediaLibrary.isCacheFresh(expiresAtMs = 10_000L, nowMs = 5_000L, fileCount = 0))
        assertEquals("Ordner neu scannen", Strings.de.rescanFolder)
        assertEquals("Rescan folder", Strings.en.rescanFolder)
    }

    @Test
    fun audioFilenameDetectionIncludesOpusAndExcludesNonAudio() {
        assertTrue(SafMediaLibrary.isAudioFilename("song.opus"))
        assertTrue(SafMediaLibrary.isAudioFilename("Podcast_01.OPUS"))
        assertTrue(SafMediaLibrary.isAudioFilename("track.m4a"))
        assertTrue(SafMediaLibrary.isAudioFilename("track.aac"))
        assertTrue(SafMediaLibrary.isAudioFilename("track.oga"))
        assertTrue(SafMediaLibrary.isAudioFilename("track.weba"))
        assertFalse(SafMediaLibrary.isAudioFilename(".hidden.opus"))
        assertFalse(SafMediaLibrary.isAudioFilename("cover.jpg"))
        assertFalse(SafMediaLibrary.isAudioFilename("notes.txt"))
    }

    @Test
    fun equalPowerGainsClampsAndPreservesConstantPower() {
        val (out0, in0) = CrossfadeMath.equalPowerGains(-0.2f)
        assertEquals(1f, out0, 0.0001f)
        assertEquals(0f, in0, 0.0001f)

        val (outMid, inMid) = CrossfadeMath.equalPowerGains(0.5f)
        assertEquals(0.7071f, outMid, 0.01f)
        assertEquals(0.7071f, inMid, 0.01f)
        assertEquals(1.0f, outMid * outMid + inMid * inMid, 0.001f)

        val (out1, in1) = CrossfadeMath.equalPowerGains(1.5f)
        assertEquals(0f, out1, 0.0001f)
        assertEquals(1f, in1, 0.0001f)
    }

    @Test
    fun resolveCrossfadeMsRespectsGlobalSameSourceAndPodcastNoFade() {
        val nas1 = mkSource(SourceType.FILE, "NAS 1").copy(id = "nas_1")
        val nas2 = mkSource(SourceType.FILE, "NAS 2").copy(id = "nas_2")
        val radio1 = mkSource(SourceType.RADIO, "Radio 1").copy(id = "rad_1")
        val radio2 = mkSource(SourceType.RADIO, "Radio 2").copy(id = "rad_2")
        val pod = mkSource(SourceType.PODCAST, "Pod").copy(id = "pod_1")

        assertEquals(0, CrossfadeMath.resolveCrossfadeMs(null, nas1, 1200, 300))
        assertEquals(300, CrossfadeMath.resolveCrossfadeMs(nas1, nas1, 1200, 300))
        assertEquals(1200, CrossfadeMath.resolveCrossfadeMs(nas1, nas2, 1200, 300))
        assertEquals(1200, CrossfadeMath.resolveCrossfadeMs(nas1, radio1, 1200, 300))
        assertEquals(1200, CrossfadeMath.resolveCrossfadeMs(radio1, radio2, 1200, 300))
        assertEquals(0, CrossfadeMath.resolveCrossfadeMs(nas1, pod, 1200, 300))
        assertEquals(0, CrossfadeMath.resolveCrossfadeMs(pod, nas1, 1200, 300))
        assertEquals(0, CrossfadeMath.resolveCrossfadeMs(pod, pod, 1200, 300))
    }

    @Test
    fun shouldPreTriggerEofRespectsSourceTypeDurationAndLeadWindow() {
        assertFalse(
            CrossfadeMath.shouldPreTriggerEof(SourceType.RADIO, 60_000L, 59_500L, 500)
        )
        assertFalse(
            CrossfadeMath.shouldPreTriggerEof(SourceType.FILE, 60_000L, 59_800L, 0)
        )
        assertFalse(
            CrossfadeMath.shouldPreTriggerEof(SourceType.FILE, 2_000L, 1_800L, 500)
        )
        assertFalse(
            CrossfadeMath.shouldPreTriggerEof(SourceType.FILE, 60_000L, 58_000L, 500)
        )
        assertTrue(
            CrossfadeMath.shouldPreTriggerEof(SourceType.FILE, 60_000L, 59_100L, 500)
        )
        assertFalse(
            CrossfadeMath.shouldPreTriggerEof(SourceType.PODCAST, 120_000L, 119_200L, 500)
        )
    }

    @Test
    fun voteVisualsScaleAndVoteActionsAndStrings() {
        assertEquals(1.0f, VoteVisuals.thumbUpScale(0, 3.0), 1e-4f)
        assertEquals(1.0f, VoteVisuals.thumbUpScale(-1, 3.0), 1e-4f)
        assertEquals(1.08f, VoteVisuals.thumbUpScale(1, 0.0), 1e-4f)
        assertEquals(1.48f, VoteVisuals.thumbUpScale(1, 4.0), 1e-4f)
        assertEquals(1.48f, VoteVisuals.thumbUpScale(1, 9.5), 1e-4f)

        assertEquals(1, VoteVisuals.nextLikeVote())
        assertEquals(-1, VoteVisuals.nextDislikeVote(0))
        assertEquals(-1, VoteVisuals.nextDislikeVote(1))
        assertEquals(0, VoteVisuals.nextDislikeVote(-1))

        val ui = PlaybackUiState()
        assertEquals(0.0, ui.currentHotness, 1e-6)
        assertEquals(0, ui.currentLikeCount)

        assertTrue(Strings.de.voteUp.isNotBlank())
        assertTrue(Strings.de.voteDown.isNotBlank())
        assertTrue(Strings.en.voteUp.isNotBlank())
        assertTrue(Strings.en.voteDown.isNotBlank())
    }
}
