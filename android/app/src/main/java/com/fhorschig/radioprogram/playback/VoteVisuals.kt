package com.fhorschig.radioprogram.playback

object VoteVisuals {
    const val MAX_HOTNESS = 4.0

    fun thumbUpScale(vote: Int, effectiveHotness: Double): Float {
        if (vote != 1) return 1.0f
        val hot = effectiveHotness.coerceIn(0.0, MAX_HOTNESS)
        return (1.08 + 0.10 * hot).toFloat()
    }

    fun nextLikeVote(): Int = 1

    fun nextDislikeVote(currentVote: Int): Int = if (currentVote == -1) 0 else -1
}
