package com.fhorschig.radioprogram.playback

import uniffi.radio_core.FadeSettings
import uniffi.radio_core.ManualQueueEntry
import uniffi.radio_core.PlaybackItem
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

/** Pure policy helpers for manual queue preemption, fade lead timing, and failure isolation. */
object ManualQueuePolicy {
    fun eofLeadFadeMs(
        curSource: Source,
        nextManual: ManualQueueEntry?,
        fadeSettings: FadeSettings,
    ): Int = when {
        nextManual == null -> fadeSettings.sameSourceCrossfadeMs
        nextManual.sourceType == SourceType.PODCAST -> 0
        nextManual.sourceId != curSource.id -> fadeSettings.crossfadeMs
        else -> fadeSettings.sameSourceCrossfadeMs
    }

    fun shouldPreemptLiveRadio(
        state: UiStreamState,
        activeSourceType: SourceType?,
        hasManual: Boolean,
    ): Boolean =
        (state == UiStreamState.PLAYING || state == UiStreamState.CONNECTING) &&
            activeSourceType == SourceType.RADIO &&
            hasManual

    fun shouldMarkSourceFailed(item: PlaybackItem): Boolean = !item.isManual
}
