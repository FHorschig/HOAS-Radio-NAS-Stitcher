package com.fhorschig.radioprogram.playback

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes as PlatformAudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.net.Uri
import android.util.Log
import androidx.core.content.ContextCompat
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import com.fhorschig.radioprogram.media.HttpFetcher
import com.fhorschig.radioprogram.media.PodcastEpisodeCache
import com.fhorschig.radioprogram.media.PodcastPrecacheResult
import com.fhorschig.radioprogram.media.SafMediaLibrary
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import uniffi.radio_core.ActiveSnapshot
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.FadeSettings
import uniffi.radio_core.ManualQueueInput
import uniffi.radio_core.PlaybackItem
import uniffi.radio_core.ProgramDetail
import uniffi.radio_core.ProjectionResult
import uniffi.radio_core.RadioCore
import uniffi.radio_core.SlotMatch
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import uniffi.radio_core.filterMusicFiles
import uniffi.radio_core.shouldCompletePodcast
import uniffi.radio_core.shouldRecordPlayed
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import kotlin.math.abs

enum class UiStreamState {
    IDLE,
    CONNECTING,
    PLAYING,
    PAUSED,
    ERROR,
}

data class PlaybackUiState(
    val state: UiStreamState = UiStreamState.IDLE,
    val activeProgramId: String = "",
    val activeProgramName: String = "",
    val title: String = "",
    val source: Source? = null,
    val filePath: String? = null,
    val episode: EpisodeInfo? = null,
    val slotMatch: SlotMatch? = null,
    val onFallback: Boolean = false,
    val isManual: Boolean = false,
    val currentVote: Int = 0,
    val currentHotness: Double = 0.0,
    val currentLikeCount: Int = 0,
    val errorCode: String? = null,
    val errorDetail: String? = null,
    val statusNoteCode: String? = null,
    val elapsedSec: Double = 0.0,
    val durationSec: Double? = null,
) {
    val isActive: Boolean
        get() = state != UiStreamState.IDLE

    val isPaused: Boolean
        get() = state == UiStreamState.PAUSED

    val canSkipSong: Boolean
        get() = isActive && (source?.sourceType == SourceType.FILE || isManual)

    val canSkipSlot: Boolean
        get() = isActive && slotMatch != null

    val canSkip: Boolean
        get() = isActive && (
            source?.sourceType == SourceType.FILE ||
                slotMatch != null ||
                source?.sourceType == SourceType.PODCAST
            )

    val canVote: Boolean
        get() = isActive && source?.sourceType == SourceType.FILE && filePath != null
}

private data class ResolvedEnv(
    val filesBySource: Map<String, List<String>>,
    val episodesBySource: Map<String, List<EpisodeInfo>>,
    val durations: Map<String, Double>,
    val sourceErrors: Map<String, String>,
)

@androidx.annotation.OptIn(UnstableApi::class)
class PlaybackEngine(
    private val context: Context,
    val core: RadioCore,
    val library: SafMediaLibrary,
    val fetcher: HttpFetcher,
    val podcastCache: PodcastEpisodeCache? = null,
) {
    companion object {
        private const val TAG = "PlaybackEngine"
        internal const val FALLBACK_RETRY_MS = 30_000L
        internal const val MAX_FALLBACK_RETRY_MS = 300_000L
        internal const val EMPTY_PRIMARY_RETRY_MS = 120_000L
        private const val SILENT_RETRY_MS = 5_000L
        private const val RADIO_HEARTBEAT_SEC = 30.0
        private const val PODCAST_PROGRESS_FLUSH_SEC = 5.0
        private const val MAX_FILE_ERRORS = 3
        private const val TICK_INTERVAL_MS = 250L
        private const val SCHEDULE_CHECK_INTERVAL_MS = 1_000L
        private const val PREPARE_TIMEOUT_MS = 12_000L
        private const val FADE_STEP_MS = 20L
        private const val DUCK_VOLUME_SCALE = 0.25f

        internal fun fallbackRetryDelayMs(
            statusNoteCode: String?,
            errorCode: String?,
            consecutiveFailures: Int = 0,
        ): Long {
            if (statusNoteCode == "no_eligible_episodes" && errorCode == null) {
                return EMPTY_PRIMARY_RETRY_MS
            }
            val shift = consecutiveFailures.coerceIn(0, 4)
            return (FALLBACK_RETRY_MS shl shift).coerceAtMost(MAX_FALLBACK_RETRY_MS)
        }
    }

    private val _uiState = MutableStateFlow(PlaybackUiState())
    val uiState: StateFlow<PlaybackUiState> = _uiState.asStateFlow()

    private val exceptionHandler = CoroutineExceptionHandler { _, throwable ->
        Log.e(TAG, "Unhandled playback coroutine error", throwable)
        _uiState.value = _uiState.value.copy(
            state = UiStreamState.ERROR,
            errorCode = "playback_error",
            errorDetail = throwable.message ?: throwable.javaClass.simpleName,
        )
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate + exceptionHandler)

    private val _upcoming = MutableStateFlow<ProjectionResult?>(null)
    val upcoming: StateFlow<ProjectionResult?> = _upcoming.asStateFlow()

    private val _manualQueueCount = MutableStateFlow(0)
    val manualQueueCount: StateFlow<Int> = _manualQueueCount.asStateFlow()

    private val httpFactory = DefaultHttpDataSource.Factory()
        .setUserAgent(HttpFetcher.USER_AGENT)
        .setAllowCrossProtocolRedirects(true)
        .setConnectTimeoutMs(10_000)
        .setReadTimeoutMs(15_000)

    private val exoAudioAttrs = AudioAttributes.Builder()
        .setUsage(C.USAGE_MEDIA)
        .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
        .build()

    private fun buildDeck(): ExoPlayer = ExoPlayer.Builder(context)
        .setMediaSourceFactory(
            DefaultMediaSourceFactory(DefaultDataSource.Factory(context, httpFactory))
        )
        .setAudioAttributes(exoAudioAttrs, false)
        .setHandleAudioBecomingNoisy(false)
        .setWakeMode(C.WAKE_MODE_NETWORK)
        .build()

    private val deckA: ExoPlayer = buildDeck()
    private val deckB: ExoPlayer = buildDeck()
    private var activeDeck: ExoPlayer = deckA
    private var standbyDeck: ExoPlayer = deckB

    private val _activeDeckFlow = MutableStateFlow(activeDeck)
    val activeDeckFlow: StateFlow<ExoPlayer> = _activeDeckFlow.asStateFlow()

    val player: ExoPlayer
        get() = activeDeck

    val isActivelyPlaying: Boolean
        get() = activeDeck.playWhenReady

    private val audioManager = context.getSystemService(AudioManager::class.java)
    private var hasAudioFocus: Boolean = false
    private var resumeOnFocusGain: Boolean = false
    private var focusVolumeScale: Float = 1f
    private var activeBaseVolume: Float = 1f
    private var outgoingBaseVolume: Float = 0f

    private var noisyRegistered: Boolean = false
    private val noisyReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context?, intent: Intent?) {
            if (intent?.action == AudioManager.ACTION_AUDIO_BECOMING_NOISY &&
                _uiState.value.state.let {
                    it == UiStreamState.PLAYING || it == UiStreamState.CONNECTING
                }
            ) {
                pausePlaybackInternal()
            }
        }
    }

    private val focusListener = AudioManager.OnAudioFocusChangeListener { focusChange ->
        scope.launch {
            when (focusChange) {
                AudioManager.AUDIOFOCUS_GAIN -> {
                    focusVolumeScale = 1f
                    applyDeckVolumes()
                    if (resumeOnFocusGain && _uiState.value.isPaused) {
                        resumeOnFocusGain = false
                        resumePlaybackInternal()
                    }
                }

                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> {
                    focusVolumeScale = DUCK_VOLUME_SCALE
                    applyDeckVolumes()
                }

                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT -> {
                    if (_uiState.value.state == UiStreamState.PLAYING ||
                        _uiState.value.state == UiStreamState.CONNECTING
                    ) {
                        resumeOnFocusGain = true
                        pausePlaybackInternal()
                    }
                }

                AudioManager.AUDIOFOCUS_LOSS -> {
                    resumeOnFocusGain = false
                    hasAudioFocus = false
                    if (_uiState.value.isActive && !_uiState.value.isPaused) {
                        pausePlaybackInternal()
                    }
                }
            }
        }
    }

    private val focusRequest: AudioFocusRequest = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
        .setAudioAttributes(
            PlatformAudioAttributes.Builder()
                .setUsage(PlatformAudioAttributes.USAGE_MEDIA)
                .setContentType(PlatformAudioAttributes.CONTENT_TYPE_MUSIC)
                .build()
        )
        .setAcceptsDelayedFocusGain(false)
        .setOnAudioFocusChangeListener(focusListener)
        .build()

    private var activeItem: PlaybackItem? = null
    private var activeProgram: ProgramDetail? = null
    private var fadeSettings: FadeSettings = FadeSettings(
        crossfadeMs = CrossfadeMath.DEFAULT_CROSSFADE_MS,
        sameSourceCrossfadeMs = CrossfadeMath.DEFAULT_CROSSFADE_MS,
    )
    private var startedAtMs: Long = 0L
    private var overrunStartMs: Long? = null
    private var historyRecorded: Boolean = false
    private var radioHistoryRowId: Long? = null
    private var lastRadioHeartbeatSec: Double = 0.0
    private var lastPodcastProgressFlushSec: Double = 0.0
    private var nextRetryAtMs: Long = 0L
    private var consecutiveRecoveryFailures: Int = 0
    private var consecutiveFileErrors: Int = 0
    private val failedMediaTargets = mutableSetOf<String>()
    private var tickJob: Job? = null
    private var fadeJob: Job? = null
    private var switchLock: Boolean = false
    private val transitions = TransitionCoordinator()
    private var lastScheduleCheckMs: Long = 0L
    private val cacheCoordinator: PodcastCacheCoordinator? = podcastCache?.let {
        PodcastCacheCoordinator(context, core, fetcher, it, scope)
    }

    init {
        attachDeckListener(deckA)
        attachDeckListener(deckB)
        scope.launch {
            syncActiveProgramMeta()
        }
        cacheCoordinator?.start { activePodcastKey() }
    }

    fun activePodcastKey(): Pair<String, String>? {
        val cur = activeItem ?: return null
        if (cur.source.sourceType != SourceType.PODCAST) return null
        val ep = cur.episode ?: return null
        return historySourceId(cur.source) to ep.guid
    }

    private fun attachDeckListener(deck: ExoPlayer) {
        deck.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                if (deck !== activeDeck) return
                when (playbackState) {
                    Player.STATE_READY -> {
                        val cur = activeItem ?: return
                        consecutiveFileErrors = 0
                        if (!cur.onFallback) {
                            consecutiveRecoveryFailures = 0
                            failedMediaTargets.remove(cur.mediaTarget)
                        }
                        val clearErr = !cur.onFallback
                        _uiState.value = _uiState.value.copy(
                            state = if (deck.playWhenReady) UiStreamState.PLAYING else UiStreamState.PAUSED,
                            errorCode = if (clearErr) null else _uiState.value.errorCode,
                            errorDetail = if (clearErr) null else _uiState.value.errorDetail,
                        )
                    }

                    Player.STATE_ENDED -> {
                        val cur = activeItem ?: return
                        if (transitions.shouldIgnoreStateEnded(cur)) return
                        Log.i(TAG, "Player reached STATE_ENDED for ${cur.title}")
                        scope.launch { handleCleanEof(preTriggered = false) }
                    }

                    else -> Unit
                }
            }

            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                if (deck !== activeDeck || activeItem == null) return
                Log.i(TAG, "playWhenReady=$playWhenReady reason=$reason for ${activeItem?.title}")
                val curState = _uiState.value.state
                if (curState == UiStreamState.IDLE || curState == UiStreamState.ERROR) return
                _uiState.value = _uiState.value.copy(
                    state = if (playWhenReady) {
                        if (deck.playbackState == Player.STATE_READY) UiStreamState.PLAYING else UiStreamState.CONNECTING
                    } else {
                        UiStreamState.PAUSED
                    },
                )
            }

            override fun onPlayerError(error: PlaybackException) {
                if (deck !== activeDeck) return
                Log.w(TAG, "Player error for ${activeItem?.title}: ${error.errorCodeName}", error)
                scope.launch {
                    handlePlaybackFailure("decode_failed", error.localizedMessage ?: error.errorCodeName)
                }
            }
        })
    }

    private fun applyDeckVolumes() {
        activeDeck.volume = (activeBaseVolume * focusVolumeScale).coerceIn(0f, 1f)
        standbyDeck.volume = (outgoingBaseVolume * focusVolumeScale).coerceIn(0f, 1f)
    }

    private fun cancelActiveFadeAndStandby() {
        fadeJob?.cancel()
        fadeJob = null
        standbyDeck.stop()
        standbyDeck.clearMediaItems()
        activeBaseVolume = 1f
        outgoingBaseVolume = 0f
        applyDeckVolumes()
    }

    private fun ensureAudioFocusAndNoisyReceiver(): Boolean {
        if (!noisyRegistered) {
            val filter = IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY)
            ContextCompat.registerReceiver(
                context,
                noisyReceiver,
                filter,
                ContextCompat.RECEIVER_NOT_EXPORTED,
            )
            noisyRegistered = true
        }
        if (hasAudioFocus) return true
        val res = audioManager?.requestAudioFocus(focusRequest)
            ?: AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        hasAudioFocus = res == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        if (hasAudioFocus) {
            focusVolumeScale = 1f
            applyDeckVolumes()
        }
        return hasAudioFocus
    }

    private fun releaseAudioFocusAndNoisyReceiver() {
        resumeOnFocusGain = false
        if (hasAudioFocus) {
            audioManager?.abandonAudioFocusRequest(focusRequest)
            hasAudioFocus = false
        }
        if (noisyRegistered) {
            runCatching { context.unregisterReceiver(noisyReceiver) }
            noisyRegistered = false
        }
    }

    private fun nowIso(): String =
        ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)

    fun onFadeSettingsChanged(updated: FadeSettings) {
        fadeSettings = updated
    }

    private fun applyManualQueueCount(count: Int) {
        val safe = count.coerceAtLeast(0)
        _manualQueueCount.value = safe
        _upcoming.value?.let { cur ->
            if (cur.manualQueueCount != safe) {
                _upcoming.value = cur.copy(manualQueueCount = safe)
            }
        }
    }

    private fun syncManualQueueCountFromCore(progId: String? = activeProgram?.id) {
        if (progId == null) return
        val count = runCatching { core.manualQueueCountFor(progId) }.getOrDefault(0)
        applyManualQueueCount(count)
    }

    suspend fun syncActiveProgramMeta() {
        val (prog, fades) = withContext(Dispatchers.IO) {
            runCatching { core.getActiveProgram() }.getOrNull() to
                runCatching { core.getFadeSettings() }.getOrNull()
        }
        if (fades != null) fadeSettings = fades
        val activeProg = prog ?: return
        activeProgram = activeProg
        syncManualQueueCountFromCore(activeProg.id)
        _uiState.value = _uiState.value.copy(
            activeProgramId = activeProg.id,
            activeProgramName = activeProg.name,
        )
    }

    fun startPlayback() {
        val startIntent = Intent(context, RadioPlaybackService::class.java).apply {
            action = RadioPlaybackService.ACTION_START
        }
        runCatching { ContextCompat.startForegroundService(context, startIntent) }
            .onFailure { Log.w(TAG, "Failed to start foreground service", it) }
        ensureAudioFocusAndNoisyReceiver()
        scope.launch {
            consecutiveRecoveryFailures = 0
            consecutiveFileErrors = 0
            failedMediaTargets.clear()
            withContext(Dispatchers.IO) { runCatching { core.clearFailedSources() } }
            switchToPlanned(crossfade = false)
            startTickLoop()
        }
    }

    fun setPlayWhenReady(play: Boolean) {
        if (play) {
            when (_uiState.value.state) {
                UiStreamState.IDLE, UiStreamState.ERROR -> startPlayback()
                UiStreamState.PAUSED -> resumePlaybackInternal()
                UiStreamState.PLAYING, UiStreamState.CONNECTING -> Unit
            }
        } else {
            if (_uiState.value.state == UiStreamState.PLAYING ||
                _uiState.value.state == UiStreamState.CONNECTING
            ) {
                resumeOnFocusGain = false
                pausePlaybackInternal()
            }
        }
    }

    fun togglePause() {
        when (_uiState.value.state) {
            UiStreamState.IDLE, UiStreamState.ERROR -> startPlayback()
            UiStreamState.PAUSED -> resumePlaybackInternal()
            UiStreamState.PLAYING, UiStreamState.CONNECTING -> {
                resumeOnFocusGain = false
                pausePlaybackInternal()
            }
        }
    }

    private fun resumePlaybackInternal() {
        ensureAudioFocusAndNoisyReceiver()
        if (activeItem != null && activeDeck.playbackState == Player.STATE_ENDED) {
            scope.launch { handleCleanEof(preTriggered = false) }
            return
        }
        activeDeck.playWhenReady = true
        _uiState.value = _uiState.value.copy(
            state = if (activeDeck.playbackState == Player.STATE_READY) {
                UiStreamState.PLAYING
            } else {
                UiStreamState.CONNECTING
            },
        )
    }

    private fun pausePlaybackInternal() {
        transitions.onPaused()
        cancelActiveFadeAndStandby()
        activeDeck.playWhenReady = false
        _uiState.value = _uiState.value.copy(state = UiStreamState.PAUSED)
        scope.launch { flushActivePodcastProgressNow() }
    }

    fun stopPlayback(notifyService: Boolean = true) {
        transitions.onStopped()
        tickJob?.cancel()
        tickJob = null
        cancelActiveFadeAndStandby()
        releaseAudioFocusAndNoisyReceiver()
        if (notifyService) {
            val stopIntent = Intent(context, RadioPlaybackService::class.java).apply {
                action = RadioPlaybackService.ACTION_STOP
            }
            runCatching { context.startService(stopIntent) }
        }
        scope.launch {
            finalizeHistory(cleanEof = false)
            deckA.stop()
            deckA.clearMediaItems()
            deckB.stop()
            deckB.clearMediaItems()
            cacheCoordinator?.flushPendingAutoDeletes()
            activeItem = null
            transitions.onStopped()
            overrunStartMs = null
            val prog = activeProgram
            _uiState.value = PlaybackUiState(
                state = UiStreamState.IDLE,
                activeProgramId = prog?.id.orEmpty(),
                activeProgramName = prog?.name.orEmpty(),
            )
            refreshUpcoming()
        }
    }

    fun skipCurrent() {
        val cur = activeItem ?: return
        when {
            cur.source.sourceType == SourceType.FILE -> skipSong()
            cur.slotMatch != null -> skipSlot()
            cur.source.sourceType == SourceType.PODCAST -> skipPodcastEpisode()
            else -> Unit
        }
    }

    private fun historySourceId(source: Source): String =
        source.parentSourceId ?: source.id

    private fun applyMusicContentFilter(source: Source, files: List<String>): List<String> {
        val cfg = source.contentConfig
        return if (source.parentSourceId != null && cfg != null) {
            filterMusicFiles(files, cfg)
        } else {
            files
        }
    }

    private fun skipPodcastEpisode() {
        val cur = activeItem ?: return
        val prog = activeProgram ?: return
        val ep = cur.episode ?: return
        historyRecorded = true
        cacheCoordinator?.markPendingAutoDelete(cur.source, cur.episode)
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    core.recordPodcastPlayed(
                        programId = prog.id,
                        sourceId = historySourceId(cur.source),
                        episodeGuid = ep.guid,
                        episodeTitle = ep.title,
                        episodeUrl = ep.url,
                        publishedAt = ep.publishedAt,
                    )
                }
            }
            switchToPlanned(crossfade = true)
        }
    }

    fun skipSong() {
        val cur = activeItem ?: return
        if (cur.isManual && cur.source.sourceType == SourceType.PODCAST) {
            skipPodcastEpisode()
            return
        }
        if (cur.source.sourceType != SourceType.FILE && !cur.isManual) return
        scope.launch {
            val expiredSlot = if (!cur.isManual) {
                cur.slotMatch?.takeIf { SlotPolicy.slotWindowEndedAtEof(cur, ZonedDateTime.now(), 0L) }
            } else {
                null
            }
            if (expiredSlot != null) {
                val progId = activeProgram?.id
                if (progId != null) {
                    withContext(Dispatchers.IO) {
                        core.markSlotCompleted(progId, expiredSlot.slot.id, expiredSlot.windowStart)
                    }
                }
                switchToPlanned(crossfade = true)
                return@launch
            }
            val usePlanned = cur.isManual || (
                activeProgram?.id?.let { core.hasManualQueueFor(it) }
                    ?: withContext(Dispatchers.IO) {
                        runCatching { core.hasManualQueue() }.getOrDefault(false)
                    }
                )
            if (usePlanned) {
                switchToPlanned(crossfade = true)
                return@launch
            }
            if (switchLock) return@launch
            switchLock = true
            try {
                val env = gatherEnv(includeAllSources = false)
                val dec = withContext(Dispatchers.IO) {
                    core.resolveSourceItem(
                        sourceId = cur.source.id,
                        onFallback = cur.onFallback,
                        slotMatch = cur.slotMatch,
                        nowIso = nowIso(),
                        filesBySource = env.filesBySource,
                        episodesBySource = env.episodesBySource,
                        durations = env.durations,
                        sourceErrors = env.sourceErrors,
                    )
                }
                applyDecision(dec, crossfade = true)
            } finally {
                switchLock = false
            }
        }
    }

    fun skipSlot() {
        val cur = activeItem ?: return
        val slotMatch = cur.slotMatch ?: return
        val prog = activeProgram ?: return
        val skippedEp = if (cur.source.sourceType == SourceType.PODCAST) cur.episode else null
        if (skippedEp != null) {
            historyRecorded = true
            cacheCoordinator?.markPendingAutoDelete(cur.source, cur.episode)
        }
        scope.launch {
            withContext(Dispatchers.IO) {
                if (skippedEp != null) {
                    runCatching {
                        core.recordPodcastPlayed(
                            programId = prog.id,
                            sourceId = historySourceId(cur.source),
                            episodeGuid = skippedEp.guid,
                            episodeTitle = skippedEp.title,
                            episodeUrl = skippedEp.url,
                            publishedAt = skippedEp.publishedAt,
                        )
                    }
                }
                core.skipActiveAndOverlappingSlots(
                    programId = prog.id,
                    activeSlotId = slotMatch.slot.id,
                    activeWindowStart = slotMatch.windowStart,
                    nowIso = nowIso(),
                )
            }
            switchToPlanned(crossfade = true)
        }
    }

    fun voteCurrent(vote: Int) {
        val cur = activeItem ?: return
        val filePath = cur.filePath ?: return
        scope.launch {
            val st = withContext(Dispatchers.IO) {
                core.upsertVote(filePath, cur.source.id, vote)
            }
            _uiState.value = _uiState.value.copy(
                currentVote = st.vote,
                currentHotness = st.effectiveHotness,
                currentLikeCount = st.likeCount,
            )
            refreshUpcoming()
        }
    }

    fun pauseForPreview(): Boolean {
        val st = _uiState.value.state
        if (st == UiStreamState.PLAYING || st == UiStreamState.CONNECTING) {
            resumeOnFocusGain = false
            pausePlaybackInternal()
            return true
        }
        return false
    }

    fun resumeAfterPreview() {
        if (_uiState.value.state == UiStreamState.PAUSED) {
            resumePlaybackInternal()
        }
    }

    fun syncCurrentVoteFromCore() {
        val fp = activeItem?.filePath ?: return
        scope.launch {
            val st = withContext(Dispatchers.IO) {
                runCatching { core.getVoteState(fp) }.getOrNull()
            } ?: return@launch
            if (activeItem?.filePath == fp) {
                _uiState.value = _uiState.value.copy(
                    currentVote = st.vote,
                    currentHotness = st.effectiveHotness,
                    currentLikeCount = st.likeCount,
                )
            }
            refreshUpcoming()
        }
    }

    fun onProgramOrConfigChanged() {
        scope.launch {
            consecutiveRecoveryFailures = 0
            consecutiveFileErrors = 0
            failedMediaTargets.clear()
            syncActiveProgramMeta()
            if (_uiState.value.state != UiStreamState.IDLE) {
                core.onProgramChanged()
                switchToPlanned(crossfade = true)
            }
            syncManualQueueCountFromCore()
            refreshUpcoming()
        }
    }

    private fun startTickLoop() {
        tickJob?.cancel()
        lastScheduleCheckMs = 0L
        tickJob = scope.launch {
            while (isActive) {
                delay(TICK_INTERVAL_MS)
                tickOnce()
            }
        }
    }

    private suspend fun tickOnce() {
        if (switchLock || _uiState.value.isPaused) return
        val nowMs = System.currentTimeMillis()
        val cur = activeItem
        if (cur == null) {
            if (_uiState.value.state == UiStreamState.ERROR && nextRetryAtMs > 0L && nowMs >= nextRetryAtMs) {
                core.clearFailedSources()
                switchToPlanned(crossfade = false)
            }
            return
        }

        val elapsed = computeElapsedSec(cur)
        val dur = cur.durationSec ?: playerDurationSec()
        _uiState.value = _uiState.value.copy(elapsedSec = elapsed, durationSec = dur)

        maybeRecordHistoryOnTick(cur, elapsed, dur)

        val progId = activeProgram?.id
        val hasManualRadio = progId != null && core.hasManualQueueFor(progId)
        if (ManualQueuePolicy.shouldPreemptLiveRadio(_uiState.value.state, cur.source.sourceType, hasManualRadio)) {
            switchToPlanned(crossfade = true)
            return
        }

        val deckDurMs = activeDeck.duration
        val deckPosMs = activeDeck.currentPosition
        val maxFadeMs = maxOf(fadeSettings.crossfadeMs, fadeSettings.sameSourceCrossfadeMs)
        if (transitions.canPreTrigger(cur) &&
            activeDeck.playbackState == Player.STATE_READY &&
            deckDurMs != C.TIME_UNSET &&
            CrossfadeMath.shouldPreTriggerEof(
                cur.source.sourceType,
                deckDurMs,
                deckPosMs,
                maxFadeMs,
            )
        ) {
            val nextManual = progId?.let { core.peekManualQueueFor(it) }
            val remainingMs = (deckDurMs - deckPosMs).coerceAtLeast(0L)
            val leadFadeMs = SlotPolicy.eofLeadFadeMs(
                cur,
                nextManual,
                fadeSettings,
                ZonedDateTime.now(),
                remainingMs,
            )
            if (leadFadeMs > 0 && CrossfadeMath.shouldPreTriggerEof(
                    cur.source.sourceType,
                    deckDurMs,
                    deckPosMs,
                    leadFadeMs,
                )
            ) {
                transitions.beginPreTrigger(cur)
                handleCleanEof(preTriggered = true)
                return
            }
        }

        if (nowMs - lastScheduleCheckMs < SCHEDULE_CHECK_INTERVAL_MS) {
            return
        }
        lastScheduleCheckMs = nowMs

        val loadedProg = withContext(Dispatchers.IO) {
            runCatching { core.getActiveProgram() }.getOrNull()
        }
        val prog = loadedProg ?: return
        activeProgram = prog

        val (overrunning, updatedStart) = SlotPolicy.isOverrunningSlot(
            cur,
            ZonedDateTime.now(),
            nowMs,
            overrunStartMs,
        )
        overrunStartMs = updatedStart
        if (overrunning) {
            return
        }

        val needsSwitch = withContext(Dispatchers.IO) {
            runCatching {
                core.needsScheduleSwitch(
                    programId = prog.id,
                    activeSlotId = cur.slotMatch?.slot?.id,
                    activeWindowStart = cur.slotMatch?.windowStart,
                    activeSourceId = cur.source.id,
                    activeIsManual = cur.isManual,
                    nowIso = nowIso(),
                )
            }.getOrDefault(false)
        }

        val retryDue = cur.onFallback && nextRetryAtMs > 0L && nowMs >= nextRetryAtMs
        if (needsSwitch) {
            core.clearFailedSources()
            switchToPlanned(crossfade = true)
        } else if (retryDue) {
            tryRecoverFromFallback()
        }
    }

    private fun computeElapsedSec(cur: PlaybackItem): Double {
        if (cur.source.sourceType == SourceType.RADIO) {
            return ((System.currentTimeMillis() - startedAtMs).coerceAtLeast(0L)) / 1000.0
        }
        val posMs = activeDeck.currentPosition
        if (posMs > 0L) return posMs / 1000.0
        if (cur.source.sourceType == SourceType.PODCAST && cur.resumePositionSec > 0.0) {
            return cur.resumePositionSec
        }
        return ((System.currentTimeMillis() - startedAtMs).coerceAtLeast(0L)) / 1000.0
    }

    private fun playerDurationSec(): Double? {
        val d = activeDeck.duration
        return if (d != C.TIME_UNSET && d > 0L) d / 1000.0 else null
    }

    private suspend fun flushActivePodcastProgressNow() {
        val cur = activeItem ?: return
        val prog = activeProgram ?: return
        if (cur.source.sourceType != SourceType.PODCAST || historyRecorded) return
        val ep = cur.episode ?: return
        val elapsed = computeElapsedSec(cur)
        val dur = cur.durationSec ?: playerDurationSec()
        if (elapsed < 2.0) return
        lastPodcastProgressFlushSec = elapsed
        withContext(Dispatchers.IO) {
            runCatching {
                core.upsertPodcastProgress(prog.id, historySourceId(cur.source), ep.guid, elapsed, dur)
            }
        }
    }

    private suspend fun maybeRecordHistoryOnTick(
        cur: PlaybackItem,
        elapsed: Double,
        duration: Double?,
    ) {
        val prog = activeProgram ?: return
        if (cur.source.sourceType == SourceType.RADIO) {
            val rowId = radioHistoryRowId
            if (rowId != null && elapsed - lastRadioHeartbeatSec >= RADIO_HEARTBEAT_SEC) {
                lastRadioHeartbeatSec = elapsed
                withContext(Dispatchers.IO) {
                    runCatching { core.updateRadioHistory(rowId) }
                }
            }
            return
        }
        if (cur.source.sourceType == SourceType.PODCAST) {
            if (historyRecorded) return
            if (shouldCompletePodcast(elapsed, duration, false)) {
                historyRecorded = true
                cacheCoordinator?.markPendingAutoDelete(cur.source, cur.episode)
                persistPlayedItem(prog.id, cur)
            } else if (elapsed >= 2.0 && abs(elapsed - lastPodcastProgressFlushSec) >= PODCAST_PROGRESS_FLUSH_SEC) {
                val ep = cur.episode ?: return
                lastPodcastProgressFlushSec = elapsed
                withContext(Dispatchers.IO) {
                    runCatching {
                        core.upsertPodcastProgress(prog.id, historySourceId(cur.source), ep.guid, elapsed, duration)
                    }
                }
            }
            return
        }
        if (!historyRecorded && shouldRecordPlayed(elapsed, duration, false)) {
            historyRecorded = true
            persistPlayedItem(prog.id, cur)
        }
    }

    private suspend fun finalizeHistory(cleanEof: Boolean) {
        val cur = activeItem ?: return
        val prog = activeProgram ?: return
        if (cur.source.sourceType == SourceType.RADIO) {
            radioHistoryRowId?.let { id ->
                withContext(Dispatchers.IO) { runCatching { core.updateRadioHistory(id) } }
            }
            radioHistoryRowId = null
            return
        }
        val elapsed = computeElapsedSec(cur)
        val dur = cur.durationSec ?: playerDurationSec()
        if (cur.source.sourceType == SourceType.PODCAST) {
            if (historyRecorded) {
                cacheCoordinator?.markPendingAutoDelete(cur.source, cur.episode)
                return
            }
            if (shouldCompletePodcast(elapsed, dur, cleanEof)) {
                historyRecorded = true
                cacheCoordinator?.markPendingAutoDelete(cur.source, cur.episode)
                persistPlayedItem(prog.id, cur)
            } else if (elapsed >= 2.0) {
                val ep = cur.episode ?: return
                lastPodcastProgressFlushSec = elapsed
                withContext(Dispatchers.IO) {
                    runCatching {
                        core.upsertPodcastProgress(prog.id, historySourceId(cur.source), ep.guid, elapsed, dur)
                    }
                }
            }
            return
        }
        if (!historyRecorded && shouldRecordPlayed(elapsed, dur, cleanEof)) {
            historyRecorded = true
            persistPlayedItem(prog.id, cur)
        }
    }

    private suspend fun persistPlayedItem(programId: String, item: PlaybackItem) {
        withContext(Dispatchers.IO) {
            runCatching {
                when (item.source.sourceType) {
                    SourceType.FILE -> item.filePath?.let { fp ->
                        core.incrementMusicPlay(programId, item.source.id, fp)
                    }

                    SourceType.PODCAST -> item.episode?.let { ep ->
                        core.recordPodcastPlayed(
                            programId = programId,
                            sourceId = historySourceId(item.source),
                            episodeGuid = ep.guid,
                            episodeTitle = ep.title,
                            episodeUrl = ep.url,
                            publishedAt = ep.publishedAt,
                        )
                    }

                    SourceType.RADIO -> Unit
                }
            }
        }
    }

    private suspend fun handleCleanEof(preTriggered: Boolean = false) {
        val cur = activeItem ?: return
        val prog = activeProgram ?: return
        val startToken = transitions.transitionToken
        try {
            if (preTriggered && cur.source.sourceType == SourceType.PODCAST) {
                historyRecorded = true
                cacheCoordinator?.markPendingAutoDelete(cur.source, cur.episode)
                persistPlayedItem(prog.id, cur)
            } else if (!preTriggered) {
                finalizeHistory(cleanEof = true)
            }
            val remainingMs = if (preTriggered && activeDeck.duration != C.TIME_UNSET) {
                (activeDeck.duration - activeDeck.currentPosition).coerceAtLeast(0L)
            } else {
                0L
            }
            val eofAction = SlotPolicy.decideSlotEofAction(cur, ZonedDateTime.now(), remainingMs)
            cur.slotMatch?.let { sm ->
                when (eofAction) {
                    SlotEofAction.COMPLETE_SLOT -> withContext(Dispatchers.IO) {
                        core.markSlotCompleted(prog.id, sm.slot.id, sm.windowStart)
                    }
                    SlotEofAction.CONSUME_SOURCE -> withContext(Dispatchers.IO) {
                        core.markSlotSourceConsumed(prog.id, sm.slot.id, sm.windowStart, cur.source.id)
                    }
                    SlotEofAction.NONE -> Unit
                }
            }
            if (cur.source.sourceType == SourceType.FILE) {
                val usePlanned = cur.isManual ||
                    eofAction == SlotEofAction.COMPLETE_SLOT ||
                    core.hasManualQueueFor(prog.id)
                if (!usePlanned) {
                    if (switchLock) return
                    switchLock = true
                    try {
                        val env = gatherEnv(includeAllSources = false)
                        val dec = withContext(Dispatchers.IO) {
                            core.resolveSourceItem(
                                sourceId = cur.source.id,
                                onFallback = cur.onFallback,
                                slotMatch = cur.slotMatch,
                                nowIso = nowIso(),
                                filesBySource = env.filesBySource,
                                episodesBySource = env.episodesBySource,
                                durations = env.durations,
                                sourceErrors = env.sourceErrors,
                            )
                        }
                        if (!transitions.isTokenCurrent(startToken)) return
                        applyDecision(dec, crossfade = true, oldCleanEof = true)
                    } finally {
                        switchLock = false
                    }
                    return
                }
            }
            if (!transitions.isTokenCurrent(startToken)) return
            switchToPlanned(crossfade = true, oldCleanEof = true)
        } finally {
            if (preTriggered) transitions.finishPreTriggerAttempt(cur)
        }
    }

    private suspend fun handlePlaybackFailure(code: String, detail: String) {
        val cur = activeItem
        _uiState.value = _uiState.value.copy(
            errorCode = code,
            errorDetail = detail,
        )
        if (cur != null && ManualQueuePolicy.shouldMarkSourceFailed(cur)) {
            failedMediaTargets.add(cur.mediaTarget)
            if (cur.source.sourceType == SourceType.FILE) {
                consecutiveFileErrors += 1
                if (consecutiveFileErrors < MAX_FILE_ERRORS) {
                    if (!switchLock) {
                        switchLock = true
                        try {
                            val env = gatherEnv(includeAllSources = false)
                            val dec = withContext(Dispatchers.IO) {
                                core.resolveSourceItem(
                                    sourceId = cur.source.id,
                                    onFallback = cur.onFallback,
                                    slotMatch = cur.slotMatch,
                                    nowIso = nowIso(),
                                    filesBySource = env.filesBySource,
                                    episodesBySource = env.episodesBySource,
                                    durations = env.durations,
                                    sourceErrors = env.sourceErrors,
                                )
                            }
                            applyDecision(dec, crossfade = false)
                        } finally {
                            switchLock = false
                        }
                    }
                    return
                }
            }
            if (!cur.onFallback) {
                consecutiveRecoveryFailures += 1
            }
            core.markSourceFailed(cur.source.id)
        }
        switchToPlanned(crossfade = false)
    }

    private suspend fun switchToPlanned(
        crossfade: Boolean,
        oldCleanEof: Boolean = false,
    ) {
        if (switchLock) return
        switchLock = true
        try {
            syncActiveProgramMeta()
            val env = gatherEnv(includeAllSources = false)
            val dec = withContext(Dispatchers.IO) {
                core.resolveNextItem(
                    nowIso = nowIso(),
                    filesBySource = env.filesBySource,
                    episodesBySource = env.episodesBySource,
                    durations = env.durations,
                    sourceErrors = env.sourceErrors,
                )
            }
            applyDecision(dec, crossfade = crossfade, oldCleanEof = oldCleanEof)
        } finally {
            switchLock = false
        }
    }

    private suspend fun tryRecoverFromFallback() {
        if (switchLock) return
        switchLock = true
        try {
            syncActiveProgramMeta()
            val env = gatherEnv(includeAllSources = false)
            val dec = withContext(Dispatchers.IO) {
                core.resolvePrimaryRecovery(
                    nowIso = nowIso(),
                    filesBySource = env.filesBySource,
                    episodesBySource = env.episodesBySource,
                    durations = env.durations,
                    sourceErrors = env.sourceErrors,
                )
            }
            val candidate = dec.item
            if (candidate != null && shouldSwitchToRecovered(candidate)) {
                Log.i(TAG, "Recovering from fallback to ${candidate.source.name}: ${candidate.title}")
                applyDecision(dec, crossfade = true)
            } else {
                if (candidate != null || dec.errorCode != null) {
                    consecutiveRecoveryFailures += 1
                }
                nextRetryAtMs = System.currentTimeMillis() + fallbackRetryDelayMs(
                    dec.statusNoteCode,
                    dec.errorCode ?: if (candidate != null) "decode_failed" else null,
                    consecutiveRecoveryFailures,
                )
                _uiState.value = _uiState.value.copy(
                    statusNoteCode = dec.statusNoteCode ?: _uiState.value.statusNoteCode,
                    errorCode = dec.errorCode ?: _uiState.value.errorCode,
                    errorDetail = dec.errorDetail ?: _uiState.value.errorDetail,
                )
            }
        } finally {
            switchLock = false
        }
    }

    private suspend fun shouldSwitchToRecovered(candidate: PlaybackItem): Boolean {
        if (candidate.mediaTarget !in failedMediaTargets) {
            return true
        }
        return when (candidate.source.sourceType) {
            SourceType.RADIO -> {
                val resolved = runCatching { fetcher.resolveRadioUrl(candidate.mediaTarget) }
                    .getOrDefault(candidate.mediaTarget)
                fetcher.checkReachable(resolved)
            }

            SourceType.PODCAST -> false
            SourceType.FILE -> true
        }
    }

    private suspend fun awaitDeckReady(
        deck: ExoPlayer,
        timeoutMs: Long,
        token: Long,
    ): Boolean {
        if (!transitions.isTokenCurrent(token)) return false
        if (deck.playbackState == Player.STATE_READY) return true
        val deferred = CompletableDeferred<Boolean>()
        val listener = object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                if (!transitions.isTokenCurrent(token)) {
                    deferred.complete(false)
                    return
                }
                when (playbackState) {
                    Player.STATE_READY -> deferred.complete(true)
                    Player.STATE_IDLE -> deferred.complete(false)
                    else -> Unit
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                Log.w(TAG, "Standby deck prepare error: ${error.errorCodeName}", error)
                deferred.complete(false)
            }
        }
        deck.addListener(listener)
        return try {
            withTimeoutOrNull(timeoutMs) { deferred.await() } == true && transitions.isTokenCurrent(token)
        } finally {
            deck.removeListener(listener)
        }
    }

    private suspend fun prepareAndSwapOverlapping(
        item: PlaybackItem,
        dec: uniffi.radio_core.NextPlayDecision,
        resolvedUri: Uri,
        fadeMs: Int,
        oldCleanEof: Boolean,
        fallbackDepth: Int,
    ) {
        val myToken = transitions.nextToken()
        cancelActiveFadeAndStandby()
        ensureAudioFocusAndNoisyReceiver()

        val incoming = standbyDeck
        val mediaItem = buildMediaItem(item, resolvedUri)
        val startPosMs = podcastResumePosMs(item)
        incoming.playWhenReady = false
        if (startPosMs > 0L) {
            incoming.setMediaItem(mediaItem, startPosMs)
        } else {
            incoming.setMediaItem(mediaItem)
        }
        incoming.prepare()

        val ready = awaitDeckReady(incoming, PREPARE_TIMEOUT_MS, myToken)
        if (!transitions.isTokenCurrent(myToken)) {
            transitions.onPreTriggerFailed()
            incoming.stop()
            incoming.clearMediaItems()
            return
        }
        if (!ready) {
            incoming.stop()
            incoming.clearMediaItems()
            handleIncomingPrepareFailure(item, crossfade = true, oldCleanEof, fallbackDepth)
            return
        }

        finalizeHistory(cleanEof = oldCleanEof)
        if (!transitions.isTokenCurrent(myToken)) {
            transitions.onPreTriggerFailed()
            incoming.stop()
            incoming.clearMediaItems()
            return
        }
        val outgoing = activeDeck
        val doOverlapFade = fadeMs > 0 && outgoing.isPlaying
        activeDeck = incoming
        standbyDeck = outgoing
        activeBaseVolume = if (doOverlapFade) 0f else 1f
        outgoingBaseVolume = if (doOverlapFade) 1f else 0f
        applyDeckVolumes()
        activeDeck.playWhenReady = true
        _activeDeckFlow.value = activeDeck

        if (doOverlapFade) {
            fadeJob = scope.launch {
                try {
                    val steps = (fadeMs / FADE_STEP_MS.toInt()).coerceAtLeast(1)
                    for (step in 1..steps) {
                        if (!transitions.isTokenCurrent(myToken)) break
                        val (outGain, inGain) = CrossfadeMath.equalPowerGains(step.toFloat() / steps.toFloat())
                        outgoingBaseVolume = outGain
                        activeBaseVolume = inGain
                        applyDeckVolumes()
                        delay(FADE_STEP_MS)
                    }
                } finally {
                    if (transitions.isTokenCurrent(myToken)) {
                        activeBaseVolume = 1f
                        outgoingBaseVolume = 0f
                        applyDeckVolumes()
                        outgoing.stop()
                        outgoing.clearMediaItems()
                        scope.launch { cacheCoordinator?.flushPendingAutoDeletes() }
                        fadeJob = null
                    }
                }
            }
        } else {
            outgoing.stop()
            outgoing.clearMediaItems()
            cacheCoordinator?.flushPendingAutoDeletes()
        }

        updateStateForActivatedItem(item, dec)
        scope.launch { refreshUpcoming() }
    }

    private suspend fun handleIncomingPrepareFailure(
        failedItem: PlaybackItem,
        crossfade: Boolean,
        oldCleanEof: Boolean,
        fallbackDepth: Int,
    ) {
        if (ManualQueuePolicy.shouldMarkSourceFailed(failedItem)) {
            failedMediaTargets.add(failedItem.mediaTarget)
            core.markSourceFailed(failedItem.source.id)
            consecutiveRecoveryFailures += 1
        }
        if (fallbackDepth < MAX_FILE_ERRORS) {
            val env = gatherEnv(includeAllSources = false)
            val fallbackDec = withContext(Dispatchers.IO) {
                core.resolveNextItem(
                    nowIso = nowIso(),
                    filesBySource = env.filesBySource,
                    episodesBySource = env.episodesBySource,
                    durations = env.durations,
                    sourceErrors = env.sourceErrors,
                )
            }
            applyDecision(
                dec = fallbackDec,
                crossfade = crossfade,
                oldCleanEof = oldCleanEof,
                fallbackDepth = fallbackDepth + 1,
            )
            return
        }
        transitions.onPreTriggerFailed()
        val staleEnded = !activeDeck.isPlaying && activeDeck.playbackState == Player.STATE_ENDED
        if (staleEnded) {
            activeItem = null
            transitions.onItemActivated()
        }
        nextRetryAtMs = System.currentTimeMillis() + SILENT_RETRY_MS
        _uiState.value = _uiState.value.copy(
            state = if (staleEnded) UiStreamState.ERROR else _uiState.value.state,
            errorCode = "source_unavailable",
            errorDetail = failedItem.title,
        )
    }

    private suspend fun applyDecision(
        dec: uniffi.radio_core.NextPlayDecision,
        crossfade: Boolean,
        oldCleanEof: Boolean = false,
        fallbackDepth: Int = 0,
    ) {
        val item = dec.item
        if (item == null) {
            transitions.onStopped()
            cancelActiveFadeAndStandby()
            finalizeHistory(cleanEof = oldCleanEof)
            activeDeck.stop()
            activeDeck.clearMediaItems()
            cacheCoordinator?.flushPendingAutoDeletes()
            activeItem = null
            nextRetryAtMs = System.currentTimeMillis() + SILENT_RETRY_MS
            _uiState.value = _uiState.value.copy(
                state = UiStreamState.ERROR,
                errorCode = dec.errorCode ?: "playback_error",
                errorDetail = dec.errorDetail,
                statusNoteCode = dec.statusNoteCode,
            )
            return
        }

        val resolvedUri = resolvePlayableUri(item)
        if (resolvedUri == null) {
            handleIncomingPrepareFailure(item, crossfade, oldCleanEof, fallbackDepth)
            return
        }

        val fadeMs = if (crossfade && activeItem != null) {
            CrossfadeMath.resolveCrossfadeMs(
                oldSource = activeItem?.source,
                newSource = item.source,
                globalCrossfadeMs = fadeSettings.crossfadeMs,
                sameSourceCrossfadeMs = fadeSettings.sameSourceCrossfadeMs,
            )
        } else {
            0
        }
        val canOverlap = crossfade && activeItem != null && activeDeck.isPlaying
        if (canOverlap) {
            prepareAndSwapOverlapping(item, dec, resolvedUri, fadeMs, oldCleanEof, fallbackDepth)
            return
        }

        transitions.nextToken()
        cancelActiveFadeAndStandby()
        ensureAudioFocusAndNoisyReceiver()
        finalizeHistory(cleanEof = oldCleanEof)
        activeDeck.stop()
        activeDeck.clearMediaItems()
        cacheCoordinator?.flushPendingAutoDeletes()

        updateStateForActivatedItem(item, dec)

        val mediaItem = buildMediaItem(item, resolvedUri)
        val startPosMs = podcastResumePosMs(item)
        activeBaseVolume = 1f
        outgoingBaseVolume = 0f
        applyDeckVolumes()
        if (startPosMs > 0L) {
            activeDeck.setMediaItem(mediaItem, startPosMs)
        } else {
            activeDeck.setMediaItem(mediaItem)
        }
        activeDeck.prepare()
        activeDeck.playWhenReady = true
        scope.launch { refreshUpcoming() }
    }

    private fun buildMediaItem(item: PlaybackItem, resolvedUri: Uri): MediaItem =
        MediaItem.Builder()
            .setUri(resolvedUri)
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle(item.title)
                    .setArtist(item.source.name)
                    .build()
            )
            .build()

    private fun podcastResumePosMs(item: PlaybackItem): Long =
        if (item.source.sourceType == SourceType.PODCAST && item.resumePositionSec > 0.0) {
            (item.resumePositionSec * 1000.0).toLong()
        } else {
            0L
        }

    private suspend fun updateStateForActivatedItem(
        item: PlaybackItem,
        dec: uniffi.radio_core.NextPlayDecision,
    ) {
        val prog = activeProgram
        activeItem = item
        transitions.onItemActivated()
        syncManualQueueCountFromCore(prog?.id)
        startedAtMs = System.currentTimeMillis()
        overrunStartMs = null
        historyRecorded = false
        lastRadioHeartbeatSec = 0.0
        lastPodcastProgressFlushSec = item.resumePositionSec
        nextRetryAtMs = if (item.onFallback) {
            System.currentTimeMillis() + fallbackRetryDelayMs(
                dec.statusNoteCode,
                dec.errorCode,
                consecutiveRecoveryFailures,
            )
        } else {
            0L
        }

        if (item.source.sourceType == SourceType.RADIO && prog != null) {
            radioHistoryRowId = withContext(Dispatchers.IO) {
                runCatching { core.startRadioHistory(prog.id, item.source.id) }.getOrNull()
            }
        } else {
            radioHistoryRowId = null
        }

        val voteState = item.filePath?.let { path ->
            withContext(Dispatchers.IO) {
                runCatching { core.getVoteState(path) }.getOrNull()
            }
        }

        val currentUiState = when {
            !activeDeck.playWhenReady -> UiStreamState.PAUSED
            activeDeck.playbackState == Player.STATE_READY -> UiStreamState.PLAYING
            else -> UiStreamState.CONNECTING
        }
        _uiState.value = PlaybackUiState(
            state = currentUiState,
            activeProgramId = prog?.id.orEmpty(),
            activeProgramName = prog?.name.orEmpty(),
            title = item.title,
            source = item.source,
            filePath = item.filePath,
            episode = item.episode,
            slotMatch = item.slotMatch,
            onFallback = item.onFallback,
            isManual = item.isManual,
            currentVote = voteState?.vote ?: 0,
            currentHotness = voteState?.effectiveHotness ?: 0.0,
            currentLikeCount = voteState?.likeCount ?: 0,
            errorCode = dec.errorCode,
            errorDetail = dec.errorDetail,
            statusNoteCode = dec.statusNoteCode,
            elapsedSec = item.resumePositionSec,
            durationSec = item.durationSec,
        )
    }

    private suspend fun resolvePlayableUri(item: PlaybackItem): Uri? {
        return when (item.source.sourceType) {
            SourceType.FILE -> item.filePath?.let {
                library.resolveContentUri(it, item.source.path)
            }
            SourceType.PODCAST -> {
                val ep = item.episode
                val localFile = if (ep != null) {
                    withContext(Dispatchers.IO) {
                        cacheCoordinator?.resolveLocalFile(item.source, ep)
                    }
                } else {
                    null
                }
                if (localFile != null) Uri.fromFile(localFile) else Uri.parse(item.mediaTarget)
            }
            SourceType.RADIO -> {
                val resolved = runCatching { fetcher.resolveRadioUrl(item.mediaTarget) }
                    .getOrDefault(item.mediaTarget)
                Uri.parse(resolved)
            }
        }
    }

    private suspend fun gatherEnv(includeAllSources: Boolean): ResolvedEnv {
        val sources = withContext(Dispatchers.IO) { core.listSources() }
        val prog = activeProgram ?: withContext(Dispatchers.IO) { core.getActiveProgram() }
        val neededIds = if (includeAllSources) {
            sources.map { it.id }.toSet()
        } else {
            val manualIds = withContext(Dispatchers.IO) {
                runCatching { core.listManualQueue().map { it.sourceId } }.getOrDefault(emptyList())
            }
            buildSet {
                addAll(prog.sourceIds)
                add(prog.defaultSourceId)
                add(prog.fallbackSourceId)
                addAll(manualIds)
                prog.slots.filter { it.enabled }.forEach { addAll(it.sourceIds) }
            }
        }

        val filesBySource = mutableMapOf<String, List<String>>()
        val episodesBySource = mutableMapOf<String, List<EpisodeInfo>>()
        val durations = mutableMapOf<String, Double>()
        val sourceErrors = mutableMapOf<String, String>()
        val scannedByPath = mutableMapOf<String, List<String>>()
        val fetchedByUrl = mutableMapOf<String, Result<List<EpisodeInfo>>>()

        for (src in sources) {
            if (src.id !in neededIds) continue
            when (src.sourceType) {
                SourceType.FILE -> {
                    val pathKey = src.path.orEmpty()
                    val allRel = scannedByPath.getOrPut(pathKey) {
                        val scanned = library.scanFolder(src.path)
                        if (scanned.isNotEmpty()) {
                            durations.putAll(library.getDurations(scanned, probeMissingLimit = 35))
                        }
                        scanned.map { it.relPath }
                    }
                    filesBySource[src.id] = applyMusicContentFilter(src, allRel)
                }

                SourceType.PODCAST -> {
                    val url = src.url.orEmpty()
                    if (url.isNotBlank()) {
                        val res = fetchedByUrl.getOrPut(url) {
                            runCatching { fetcher.fetchPodcastEpisodes(url) }
                        }
                        res.onSuccess { episodesBySource[src.id] = it }
                            .onFailure { sourceErrors[src.id] = it.message ?: "RSS fetch failed" }
                    }
                }

                SourceType.RADIO -> Unit
            }
        }
        return ResolvedEnv(filesBySource, episodesBySource, durations, sourceErrors)
    }

    suspend fun fetchEpisodesForSource(
        source: Source,
        bypassCache: Boolean = false,
    ): List<EpisodeInfo> {
        val url = source.url.orEmpty()
        if (url.isBlank()) return emptyList()
        return fetcher.fetchPodcastEpisodes(url, bypassCache = bypassCache)
    }

    suspend fun listFilesForSource(
        source: Source,
        forceRefresh: Boolean = false,
    ): List<String> {
        if (source.sourceType != SourceType.FILE) return emptyList()
        return library.scanFolder(source.path, forceRefresh = forceRefresh).map { it.relPath }
    }

    suspend fun refreshUpcoming(limit: UInt = 30u): ProjectionResult? {
        val env = gatherEnv(includeAllSources = false)
        val snap = activeItem?.let { cur ->
            val overrunElapsed = overrunStartMs?.let {
                ((System.currentTimeMillis() - it).coerceAtLeast(0L)) / 1000.0
            } ?: 0.0
            ActiveSnapshot(
                source = cur.source,
                title = cur.title,
                filePath = cur.filePath,
                episode = cur.episode,
                slotMatch = cur.slotMatch,
                onFallback = cur.onFallback,
                isManual = cur.isManual,
                elapsedSec = computeElapsedSec(cur),
                durationSec = cur.durationSec ?: playerDurationSec(),
                overrunElapsedSec = overrunElapsed,
            )
        }
        val result = withContext(Dispatchers.IO) {
            runCatching {
                core.projectUpcomingItems(
                    nowIso = nowIso(),
                    limit = limit,
                    filesBySource = env.filesBySource,
                    episodesBySource = env.episodesBySource,
                    durations = env.durations,
                    active = snap,
                )
            }.getOrNull()
        }
        _upcoming.value = result
        if (result != null) {
            _manualQueueCount.value = result.manualQueueCount
        }
        return result
    }

    fun moveUpcoming(sourceId: String, filePath: String, fromIndex: Int, toIndex: Int) {
        scope.launch {
            val src = withContext(Dispatchers.IO) { core.getSource(sourceId) } ?: return@launch
            val files = applyMusicContentFilter(src, library.scanFolder(src.path).map { it.relPath })
            withContext(Dispatchers.IO) {
                core.moveUpcoming(sourceId, files, filePath, fromIndex.toUInt(), toIndex.toUInt())
            }
            refreshUpcoming()
        }
    }

    fun removeUpcoming(sourceId: String, filePath: String, deckIndex: Int) {
        scope.launch {
            val src = withContext(Dispatchers.IO) { core.getSource(sourceId) } ?: return@launch
            val files = applyMusicContentFilter(src, library.scanFolder(src.path).map { it.relPath })
            withContext(Dispatchers.IO) {
                core.removeUpcoming(sourceId, files, filePath, deckIndex.toUInt())
            }
            refreshUpcoming()
        }
    }

    fun reshuffleUpcoming() {
        scope.launch {
            val sm = activeItem?.slotMatch
            withContext(Dispatchers.IO) {
                core.reshuffleUpcoming(null, sm?.slot?.id, sm?.windowStart)
            }
            refreshUpcoming()
        }
    }

    fun skipFutureSlot(slotId: String, windowStart: String) {
        scope.launch {
            withContext(Dispatchers.IO) { core.skipFutureSlot(slotId, windowStart) }
            refreshUpcoming()
        }
    }

    fun restoreSkippedSlots() {
        scope.launch {
            withContext(Dispatchers.IO) { core.restoreSkippedSlots(nowIso()) }
            refreshUpcoming()
        }
    }

    fun refreshManualQueueCount() {
        scope.launch {
            val count = withContext(Dispatchers.IO) {
                val progId = activeProgram?.id
                if (progId != null) {
                    runCatching { core.manualQueueCountFor(progId) }.getOrDefault(0)
                } else {
                    runCatching { core.listManualQueue().size }.getOrDefault(0)
                }
            }
            applyManualQueueCount(count)
        }
    }

    suspend fun loadQueueCatalog(bypassCache: Boolean = false): List<QueueCatalogItem> =
        ManualQueueCatalog.loadCatalog(core, library, fetcher, bypassCache)

    suspend fun enqueueManualItem(item: QueueCatalogItem): Result<Unit> {
        var newCount: Int? = null
        val result = withContext(Dispatchers.IO) {
            runCatching {
                core.enqueueManualItem(
                    ManualQueueInput(
                        sourceId = item.sourceId,
                        filePath = item.filePath,
                        episode = item.episode,
                        durationSec = item.durationSec,
                    )
                )
            }.onSuccess {
                val progId = activeProgram?.id
                newCount = if (progId != null) {
                    runCatching { core.manualQueueCountFor(progId) }.getOrNull()
                } else {
                    runCatching { core.listManualQueue().size }.getOrNull()
                }
            }.map { Unit }
        }
        newCount?.let(::applyManualQueueCount)
        if (result.isSuccess) {
            scope.launch {
                val cur = activeItem
                val st = _uiState.value.state
                if (ManualQueuePolicy.shouldPreemptLiveRadio(st, cur?.source?.sourceType, true)) {
                    switchToPlanned(crossfade = true)
                }
                refreshUpcoming()
            }
        }
        return result
    }

    fun removeManualItem(manualId: String) {
        scope.launch {
            val newCount = withContext(Dispatchers.IO) {
                runCatching { core.removeManualItem(manualId) }
                activeProgram?.id?.let { core.manualQueueCountFor(it) }
                    ?: runCatching { core.listManualQueue().size }.getOrNull()
            }
            newCount?.let(::applyManualQueueCount)
            refreshUpcoming()
        }
    }

    suspend fun rescanFolderSource(source: Source): Pair<Boolean, Int> {
        if (source.sourceType != SourceType.FILE) {
            return false to 0
        }
        val files = library.scanFolder(source.path, forceRefresh = true)
        if (files.isNotEmpty()) {
            library.getDurations(files, probeMissingLimit = 50)
        }
        val sm = activeItem?.slotMatch
        withContext(Dispatchers.IO) {
            runCatching {
                core.reshuffleUpcoming(source.id, sm?.slot?.id, sm?.windowStart)
            }
        }
        refreshUpcoming()
        if (files.isNotEmpty()) {
            val cur = activeItem
            if (_uiState.value.state == UiStreamState.ERROR && cur == null) {
                withContext(Dispatchers.IO) { runCatching { core.clearFailedSources() } }
                switchToPlanned(crossfade = false)
            } else if (cur != null && cur.onFallback) {
                tryRecoverFromFallback()
            }
        }
        return files.isNotEmpty() to files.size
    }

    suspend fun testSource(source: Source): Pair<Boolean, String> {
        return when (source.sourceType) {
            SourceType.FILE -> {
                val scanned = library.scanFolder(source.path, forceRefresh = true)
                val filtered = applyMusicContentFilter(source, scanned.map { it.relPath })
                if (filtered.isNotEmpty()) {
                    library.getDurations(scanned, probeMissingLimit = 50)
                    refreshUpcoming()
                    true to "${filtered.size} audio files"
                } else {
                    false to "0 files"
                }
            }

            SourceType.PODCAST -> {
                val url = source.url.orEmpty()
                runCatching { fetcher.fetchPodcastEpisodes(url, bypassCache = true) }
                    .fold(
                        onSuccess = { eps ->
                            if (eps.isNotEmpty()) true to "${eps.size} episodes (${eps.first().title})"
                            else false to "0 episodes"
                        },
                        onFailure = { false to (it.message ?: "RSS error") },
                    )
            }

            SourceType.RADIO -> {
                val url = source.url.orEmpty()
                runCatching {
                    val resolved = fetcher.resolveRadioUrl(url)
                    val ok = fetcher.checkReachable(resolved)
                    ok to resolved
                }.getOrElse { false to (it.message ?: "Stream error") }
            }
        }
    }

    suspend fun syncPodcastContentCache(
        content: Source,
        bypassCache: Boolean = true,
    ): PodcastPrecacheResult =
        cacheCoordinator?.syncContent(content, bypassCache = bypassCache, allowMetered = true)
            ?: PodcastPrecacheResult(0, 0, 0)

    fun schedulePodcastContentCache(content: Source) {
        cacheCoordinator?.scheduleContentSync(content)
    }

    suspend fun sweepPlayedPodcastCache(): Pair<Int, Long> =
        cacheCoordinator?.sweepPlayedIfEnabled(activePodcastKey()) ?: (0 to 0L)
}
