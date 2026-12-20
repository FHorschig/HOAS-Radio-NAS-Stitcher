package com.fhorschig.radioprogram.playback

import uniffi.radio_core.FadeSettings
import uniffi.radio_core.ManualQueueEntry
import uniffi.radio_core.PlaybackItem
import uniffi.radio_core.PodcastFillMode
import uniffi.radio_core.SourceType
import java.time.ZonedDateTime

enum class SlotEofAction {
    NONE,
    COMPLETE_SLOT,
    CONSUME_SOURCE,
}

/** Pure policy helpers for slot soft_end overrun, per-source podcast fill modes, and EOF fade timing. */
object SlotPolicy {
    const val OVERRUN_CAP_SEC: Double = 3600.0

    fun isOverrunningSlot(
        item: PlaybackItem,
        now: ZonedDateTime,
        nowMs: Long,
        overrunStartMs: Long?,
    ): Pair<Boolean, Long?> {
        val sm = item.slotMatch ?: return false to null
        if (item.onFallback || item.isManual || !sm.slot.softEnd) {
            return false to null
        }
        if (item.source.sourceType != SourceType.FILE && item.source.sourceType != SourceType.PODCAST) {
            return false to null
        }
        val winEnd = runCatching { ZonedDateTime.parse(sm.windowEnd) }.getOrNull() ?: return false to null
        if (now.isBefore(winEnd)) {
            return false to null
        }
        val start = overrunStartMs ?: nowMs
        return ((nowMs - start) / 1000.0 < OVERRUN_CAP_SEC) to start
    }

    fun slotWindowEndedAtEof(
        item: PlaybackItem,
        now: ZonedDateTime,
        remainingMs: Long,
    ): Boolean {
        val sm = item.slotMatch ?: return false
        val winEnd = runCatching { ZonedDateTime.parse(sm.windowEnd) }.getOrNull() ?: return false
        val effectiveEnd = now.plusNanos(remainingMs.coerceAtLeast(0L) * 1_000_000L)
        return !effectiveEnd.isBefore(winEnd)
    }

    fun decideSlotEofAction(
        item: PlaybackItem,
        now: ZonedDateTime,
        remainingMs: Long,
    ): SlotEofAction {
        val sm = item.slotMatch ?: return SlotEofAction.NONE
        if (item.onFallback || item.isManual) return SlotEofAction.NONE
        if (slotWindowEndedAtEof(item, now, remainingMs)) {
            return SlotEofAction.COMPLETE_SLOT
        }
        if (item.source.sourceType != SourceType.PODCAST) {
            return SlotEofAction.NONE
        }
        return when (sm.slot.sourceFillModes[item.source.id] ?: PodcastFillMode.NEXT_SOURCE) {
            PodcastFillMode.END_EARLY -> SlotEofAction.COMPLETE_SLOT
            PodcastFillMode.NEXT_SOURCE -> SlotEofAction.CONSUME_SOURCE
            PodcastFillMode.PLAY_ANOTHER -> SlotEofAction.NONE
        }
    }

    fun eofLeadFadeMs(
        item: PlaybackItem,
        nextManual: ManualQueueEntry?,
        fadeSettings: FadeSettings,
        now: ZonedDateTime,
        remainingMs: Long,
    ): Int {
        if (nextManual != null) {
            return ManualQueuePolicy.eofLeadFadeMs(item.source, nextManual, fadeSettings)
        }
        if (item.source.sourceType != SourceType.FILE) return 0
        return if (item.isManual || slotWindowEndedAtEof(item, now, remainingMs)) {
            maxOf(fadeSettings.crossfadeMs, fadeSettings.sameSourceCrossfadeMs)
        } else {
            fadeSettings.sameSourceCrossfadeMs
        }
    }
}
