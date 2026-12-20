package com.fhorschig.radioprogram.playback

import android.content.Context
import android.net.Uri
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

data class SongPreviewState(
    val sourceId: String = "",
    val filePath: String? = null,
    val title: String = "",
    val isPlaying: Boolean = false,
    val positionMs: Long = 0L,
    val durationMs: Long = 0L,
    val error: String? = null,
)

class SongPreviewPlayer(
    private val context: Context,
    private val onPauseRadio: () -> Boolean,
    private val onResumeRadio: () -> Unit,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var exoPlayer: ExoPlayer? = null
    private var pollJob: Job? = null
    private var pausedRadio: Boolean = false

    private val _state = MutableStateFlow(SongPreviewState())
    val state: StateFlow<SongPreviewState> = _state.asStateFlow()

    private fun ensurePlayer(): ExoPlayer {
        exoPlayer?.let { return it }
        return ExoPlayer.Builder(context).build().also { player ->
            player.addListener(object : Player.Listener {
                override fun onIsPlayingChanged(isPlaying: Boolean) {
                    val cur = _state.value
                    if (cur.filePath != null) {
                        _state.value = cur.copy(
                            isPlaying = isPlaying,
                            durationMs = player.duration.coerceAtLeast(0L),
                        )
                    }
                    if (isPlaying) startPolling() else stopPolling()
                }

                override fun onPlaybackStateChanged(playbackState: Int) {
                    val cur = _state.value
                    if (cur.filePath == null) return
                    val dur = player.duration.coerceAtLeast(0L)
                    if (playbackState == Player.STATE_ENDED) {
                        stopPolling()
                        player.seekTo(0L)
                        player.playWhenReady = false
                        _state.value = cur.copy(
                            isPlaying = false,
                            positionMs = 0L,
                            durationMs = dur,
                        )
                    } else if (dur > 0L) {
                        _state.value = cur.copy(durationMs = dur)
                    }
                }

                override fun onPlayerError(error: PlaybackException) {
                    stopPolling()
                    _state.value = _state.value.copy(
                        isPlaying = false,
                        error = error.message ?: "error",
                    )
                }
            })
            exoPlayer = player
        }
    }

    private fun startPolling() {
        if (pollJob?.isActive == true) return
        pollJob = scope.launch {
            while (isActive) {
                exoPlayer?.let { player ->
                    val cur = _state.value
                    if (cur.filePath != null) {
                        _state.value = cur.copy(
                            positionMs = player.currentPosition.coerceAtLeast(0L),
                            durationMs = player.duration.coerceAtLeast(0L),
                        )
                    }
                }
                delay(250L)
            }
        }
    }

    private fun stopPolling() {
        pollJob?.cancel()
        pollJob = null
    }

    fun playOrToggle(sourceId: String, filePath: String, title: String, uri: Uri) {
        val cur = _state.value
        val player = ensurePlayer()
        if (cur.sourceId == sourceId && cur.filePath == filePath) {
            if (player.isPlaying) {
                player.pause()
            } else {
                if (onPauseRadio()) pausedRadio = true
                if (player.playbackState == Player.STATE_ENDED) {
                    player.seekTo(0L)
                }
                player.play()
            }
            return
        }
        if (onPauseRadio()) pausedRadio = true
        _state.value = SongPreviewState(
            sourceId = sourceId,
            filePath = filePath,
            title = title,
            isPlaying = true,
        )
        player.setMediaItem(MediaItem.fromUri(uri))
        player.prepare()
        player.play()
    }

    fun seekTo(positionMs: Long) {
        val clamped = positionMs.coerceAtLeast(0L)
        exoPlayer?.seekTo(clamped)
        _state.value = _state.value.copy(positionMs = clamped)
    }

    fun stop(restoreRadio: Boolean = true) {
        stopPolling()
        val shouldResume = restoreRadio && pausedRadio
        pausedRadio = false
        exoPlayer?.let { player ->
            player.stop()
            player.clearMediaItems()
        }
        _state.value = SongPreviewState()
        if (shouldResume) {
            onResumeRadio()
        }
    }

    fun release() {
        stopPolling()
        pausedRadio = false
        exoPlayer?.release()
        exoPlayer = null
        scope.cancel()
    }
}
