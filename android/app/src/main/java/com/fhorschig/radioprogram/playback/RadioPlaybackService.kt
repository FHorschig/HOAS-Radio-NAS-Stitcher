package com.fhorschig.radioprogram.playback

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaStyleNotificationHelper
import com.fhorschig.radioprogram.MainActivity
import com.fhorschig.radioprogram.RadioApplication
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

@androidx.annotation.OptIn(UnstableApi::class)
class RadioPlaybackService : Service() {
    companion object {
        const val ACTION_START = "com.fhorschig.radioprogram.action.START"
        const val ACTION_TOGGLE_PAUSE = "com.fhorschig.radioprogram.action.TOGGLE_PAUSE"
        const val ACTION_SKIP = "com.fhorschig.radioprogram.action.SKIP"
        const val ACTION_STOP = "com.fhorschig.radioprogram.action.STOP"
        private const val CHANNEL_ID = "radio_playback_channel"
        private const val NOTIFICATION_ID = 1001
        private const val REQ_CONTENT = 0
        private const val REQ_PAUSE = 1
        private const val REQ_SKIP = 2
        private const val REQ_STOP = 3

        fun formatNotificationText(state: PlaybackUiState): Pair<String, String> {
            val title = state.title.ifBlank {
                state.activeProgramName.ifBlank { "Radio Program" }
            }
            val parts = mutableListOf<String>()
            state.source?.name?.takeIf { it.isNotBlank() }?.let { parts.add(it) }
            state.slotMatch?.slot?.name?.takeIf { it.isNotBlank() }?.let { parts.add(it) }
            if (state.onFallback) parts.add("Fallback")
            if (state.isPaused) parts.add("Paused")
            val subtitle = parts.joinToString(" · ").ifBlank { state.activeProgramName }
            return title to subtitle
        }
    }

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var mediaSession: MediaSession? = null
    private var observeJob: Job? = null
    private var deckObserveJob: Job? = null

    private fun wrapSessionPlayer(engine: PlaybackEngine, deck: ExoPlayer): ForwardingPlayer =
        object : ForwardingPlayer(deck) {
            override fun getAvailableCommands(): Player.Commands {
                return super.getAvailableCommands()
                    .buildUpon()
                    .add(COMMAND_SEEK_TO_NEXT)
                    .add(COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                    .build()
            }

            override fun isCommandAvailable(command: Int): Boolean {
                if (command == COMMAND_SEEK_TO_NEXT || command == COMMAND_SEEK_TO_NEXT_MEDIA_ITEM) {
                    return engine.uiState.value.canSkip
                }
                return super.isCommandAvailable(command)
            }

            override fun seekToNext() {
                engine.skipCurrent()
            }

            override fun seekToNextMediaItem() {
                engine.skipCurrent()
            }

            override fun play() {
                engine.setPlayWhenReady(true)
            }

            override fun pause() {
                engine.setPlayWhenReady(false)
            }

            override fun setPlayWhenReady(playWhenReady: Boolean) {
                engine.setPlayWhenReady(playWhenReady)
            }

            override fun stop() {
                engine.stopPlayback(notifyService = true)
            }
        }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        val app = application as RadioApplication
        val engine = app.container.playbackEngine
        mediaSession = MediaSession.Builder(
            this,
            wrapSessionPlayer(engine, engine.activeDeckFlow.value),
        ).build()
        deckObserveJob = serviceScope.launch {
            var currentDeck = engine.activeDeckFlow.value
            engine.activeDeckFlow.collectLatest { deck ->
                if (deck !== currentDeck) {
                    currentDeck = deck
                    mediaSession?.setPlayer(wrapSessionPlayer(engine, deck))
                }
            }
        }
        var lastPostedKey: String? = null
        observeJob = serviceScope.launch {
            engine.uiState.collectLatest { state ->
                if (state.isActive) {
                    val (title, subtitle) = formatNotificationText(state)
                    val key = "$title|$subtitle|${state.activeProgramName}|${state.isPaused}"
                    if (key != lastPostedKey) {
                        lastPostedKey = key
                        runCatching {
                            val nm = getSystemService(NotificationManager::class.java)
                            nm?.notify(NOTIFICATION_ID, buildNotification(state))
                        }
                    }
                } else {
                    lastPostedKey = null
                }
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val app = application as RadioApplication
        val engine = app.container.playbackEngine
        when (intent?.action) {
            ACTION_STOP -> {
                engine.stopPlayback(notifyService = false)
                ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_TOGGLE_PAUSE -> {
                engine.togglePause()
                updateNotificationNow(engine.uiState.value)
                return START_STICKY
            }

            ACTION_SKIP -> {
                engine.skipCurrent()
                updateNotificationNow(engine.uiState.value)
                return START_STICKY
            }
        }

        val state = engine.uiState.value
        val notification = buildNotification(state)
        val fgType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
        } else {
            0
        }
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, fgType)
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onTaskRemoved(rootIntent: Intent?) {
        val app = application as RadioApplication
        if (!app.container.playbackEngine.isActivelyPlaying) {
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    override fun onDestroy() {
        deckObserveJob?.cancel()
        observeJob?.cancel()
        serviceScope.cancel()
        mediaSession?.release()
        mediaSession = null
        super.onDestroy()
    }

    private fun updateNotificationNow(state: PlaybackUiState) {
        if (!state.isActive) return
        runCatching {
            val nm = getSystemService(NotificationManager::class.java)
            nm?.notify(NOTIFICATION_ID, buildNotification(state))
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Radio Playback",
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = "Ongoing playback controls for Radio Program"
                setShowBadge(false)
            }
            getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
        }
    }

    private fun serviceActionPendingIntent(action: String, reqCode: Int): PendingIntent {
        val intent = Intent(this, RadioPlaybackService::class.java).apply {
            this.action = action
        }
        return PendingIntent.getService(
            this,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun buildNotification(state: PlaybackUiState): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val contentPending = PendingIntent.getActivity(
            this,
            REQ_CONTENT,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val (title, subtitle) = formatNotificationText(state)
        val pauseIcon = if (state.isPaused) {
            android.R.drawable.ic_media_play
        } else {
            android.R.drawable.ic_media_pause
        }
        val pauseLabel = if (state.isPaused) "Play" else "Pause"

        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(pauseIcon)
            .setContentTitle(title)
            .setContentText(subtitle)
            .setSubText(state.activeProgramName.takeIf { it.isNotBlank() })
            .setContentIntent(contentPending)
            .setOngoing(!state.isPaused)
            .setOnlyAlertOnce(true)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .addAction(pauseIcon, pauseLabel, serviceActionPendingIntent(ACTION_TOGGLE_PAUSE, REQ_PAUSE))
            .addAction(
                android.R.drawable.ic_media_next,
                "Skip",
                serviceActionPendingIntent(ACTION_SKIP, REQ_SKIP),
            )
            .addAction(
                android.R.drawable.ic_menu_close_clear_cancel,
                "Stop",
                serviceActionPendingIntent(ACTION_STOP, REQ_STOP),
            )

        mediaSession?.let { session ->
            builder.setStyle(
                MediaStyleNotificationHelper.MediaStyle(session)
                    .setShowActionsInCompactView(0, 1, 2)
            )
        }
        return builder.build()
    }
}
