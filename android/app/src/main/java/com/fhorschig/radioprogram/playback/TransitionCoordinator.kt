package com.fhorschig.radioprogram.playback

import uniffi.radio_core.PlaybackItem

/**
 * Pure state machine coordinating transition cancellation tokens and EOF
 * pre-trigger lifecycle so paused, aborted, or failed pre-triggers never leave
 * [PlaybackEngine] silently ignoring `STATE_ENDED`.
 */
class TransitionCoordinator {
    var transitionToken: Long = 0L
        private set

    private var preTriggerInFlightFor: PlaybackItem? = null
    private var preTriggerAttemptedFor: PlaybackItem? = null

    fun nextToken(): Long {
        transitionToken += 1L
        return transitionToken
    }

    fun isTokenCurrent(token: Long): Boolean = transitionToken == token

    fun canPreTrigger(item: PlaybackItem): Boolean =
        preTriggerInFlightFor !== item && preTriggerAttemptedFor !== item

    fun beginPreTrigger(item: PlaybackItem): Long {
        preTriggerInFlightFor = item
        preTriggerAttemptedFor = item
        return transitionToken
    }

    fun shouldIgnoreStateEnded(item: PlaybackItem): Boolean =
        preTriggerInFlightFor === item

    fun finishPreTriggerAttempt(item: PlaybackItem) {
        if (preTriggerInFlightFor === item) {
            preTriggerInFlightFor = null
        }
    }

    fun onPreTriggerFailed() {
        preTriggerInFlightFor = null
    }

    fun onItemActivated() {
        preTriggerInFlightFor = null
        preTriggerAttemptedFor = null
    }

    fun onPaused(): Long {
        preTriggerInFlightFor = null
        preTriggerAttemptedFor = null
        return nextToken()
    }

    fun onStopped(): Long {
        preTriggerInFlightFor = null
        preTriggerAttemptedFor = null
        return nextToken()
    }
}
