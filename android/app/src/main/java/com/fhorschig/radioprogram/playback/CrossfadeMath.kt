package com.fhorschig.radioprogram.playback

import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

object CrossfadeMath {
    const val DEFAULT_CROSSFADE_MS = 500
    const val MAX_CROSSFADE_MS = 5_000
    const val EOF_PREROLL_MS = 500L

    fun equalPowerGains(fraction: Float): Pair<Float, Float> {
        val f = fraction.coerceIn(0f, 1f)
        if (f <= 0f) return 1f to 0f
        if (f >= 1f) return 0f to 1f
        val angle = f * (PI / 2.0)
        return cos(angle).toFloat() to sin(angle).toFloat()
    }

    fun resolveCrossfadeMs(
        oldSource: Source?,
        newSource: Source,
        globalCrossfadeMs: Int,
        sameSourceCrossfadeMs: Int,
    ): Int {
        if (oldSource == null) return 0
        if (oldSource.sourceType == SourceType.PODCAST ||
            newSource.sourceType == SourceType.PODCAST
        ) {
            return 0
        }
        val raw = if (
            oldSource.sourceType == SourceType.FILE &&
            newSource.sourceType == SourceType.FILE &&
            oldSource.id == newSource.id
        ) {
            sameSourceCrossfadeMs
        } else {
            globalCrossfadeMs
        }
        return raw.coerceIn(0, MAX_CROSSFADE_MS)
    }

    fun shouldPreTriggerEof(
        sourceType: SourceType,
        durationMs: Long,
        positionMs: Long,
        crossfadeMs: Int,
    ): Boolean {
        if (sourceType != SourceType.FILE) return false
        if (crossfadeMs <= 0 || durationMs <= 0L || positionMs < 0L) return false
        val leadMs = crossfadeMs.coerceIn(0, MAX_CROSSFADE_MS).toLong() + EOF_PREROLL_MS
        val minDurationMs = leadMs + 2_000L
        if (durationMs < minDurationMs) return false
        val remainingMs = durationMs - positionMs
        return remainingMs in 1L..leadMs
    }
}
