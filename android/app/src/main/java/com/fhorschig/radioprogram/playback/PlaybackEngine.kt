package com.fhorschig.radioprogram.playback

import android.content.Context
import android.content.Intent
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
import com.fhorschig.radioprogram.media.SafMediaLibrary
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
import uniffi.radio_core.ActiveSnapshot
import uniffi.radio_core.EpisodeInfo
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
    val currentVote: Int = 0,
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
        get() = isActive && source?.sourceType == SourceType.FILE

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
) {
    companion object {
        private const val TAG = "PlaybackEngine"
        private const val OVERRUN_CAP_SEC = 1800.0
        internal const val FALLBACK_RETRY_MS = 30_000L
        internal const val MAX_FALLBACK_RETRY_MS = 300_000L
        internal const val EMPTY_PRIMARY_RETRY_MS = 120_000L
        private const val SILENT_RETRY_MS = 5_000L
        private const val RADIO_HEARTBEAT_SEC = 30.0
        private const val PODCAST_PROGRESS_FLUSH_SEC = 5.0
        private const val MAX_FILE_ERRORS = 3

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

    private val httpFactory = DefaultHttpDataSource.Factory()
        .setUserAgent(HttpFetcher.USER_AGENT)
        .setAllowCrossProtocolRedirects(true)
        .setConnectTimeoutMs(10_000)
        .setReadTimeoutMs(15_000)

    val player: ExoPlayer = ExoPlayer.Builder(context)
        .setMediaSourceFactory(
            DefaultMediaSourceFactory(DefaultDataSource.Factory(context, httpFactory))
        )
        .setAudioAttributes(
            AudioAttributes.Builder()
                .setUsage(C.USAGE_MEDIA)
                .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                .build(),
            true,
        )
        .setHandleAudioBecomingNoisy(true)
        .setWakeMode(C.WAKE_MODE_NETWORK)
        .build()

    private var activeItem: PlaybackItem? = null
    private var activeProgram: ProgramDetail? = null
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
    private var switchLock: Boolean = false

    init {
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_READY -> {
                        val cur = activeItem
                        if (cur != null) {
                            consecutiveFileErrors = 0
                            if (!cur.onFallback) {
                                consecutiveRecoveryFailures = 0
                                failedMediaTargets.remove(cur.mediaTarget)
                            }
                            val clearErr = !cur.onFallback
                            _uiState.value = _uiState.value.copy(
                                state = if (player.playWhenReady) UiStreamState.PLAYING else UiStreamState.PAUSED,
                                errorCode = if (clearErr) null else _uiState.value.errorCode,
                                errorDetail = if (clearErr) null else _uiState.value.errorDetail,
                            )
                        }
                    }

                    Player.STATE_ENDED -> {
                        Log.i(TAG, "Player reached STATE_ENDED for ${activeItem?.title}")
                        scope.launch { handleCleanEof() }
                    }

                    else -> Unit
                }
            }

            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                if (activeItem == null) return
                Log.i(TAG, "playWhenReady=$playWhenReady reason=$reason for ${activeItem?.title}")
                val curState = _uiState.value.state
                if (curState == UiStreamState.IDLE || curState == UiStreamState.ERROR) return
                _uiState.value = _uiState.value.copy(
                    state = if (playWhenReady) {
                        if (player.playbackState == Player.STATE_READY) UiStreamState.PLAYING else UiStreamState.CONNECTING
                    } else {
                        UiStreamState.PAUSED
                    },
                )
            }

            override fun onPlayerError(error: PlaybackException) {
                Log.w(TAG, "Player error for ${activeItem?.title}: ${error.errorCodeName}", error)
                scope.launch {
                    handlePlaybackFailure("decode_failed", error.localizedMessage ?: error.errorCodeName)
                }
            }
        })
        scope.launch { syncActiveProgramMeta() }
    }

    private fun nowIso(): String =
        ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)

    suspend fun syncActiveProgramMeta() {
        val prog = withContext(Dispatchers.IO) {
            runCatching { core.getActiveProgram() }.getOrNull()
        } ?: return
        activeProgram = prog
        _uiState.value = _uiState.value.copy(
            activeProgramId = prog.id,
            activeProgramName = prog.name,
        )
    }

    fun startPlayback() {
        val startIntent = Intent(context, RadioPlaybackService::class.java).apply {
            action = RadioPlaybackService.ACTION_START
        }
        runCatching { ContextCompat.startForegroundService(context, startIntent) }
            .onFailure { Log.w(TAG, "Failed to start foreground service", it) }
        scope.launch {
            consecutiveRecoveryFailures = 0
            consecutiveFileErrors = 0
            failedMediaTargets.clear()
            withContext(Dispatchers.IO) { runCatching { core.clearFailedSources() } }
            switchToPlanned(crossfade = false)
            startTickLoop()
        }
    }

    fun togglePause() {
        when (_uiState.value.state) {
            UiStreamState.IDLE, UiStreamState.ERROR -> startPlayback()
            UiStreamState.PAUSED -> {
                player.playWhenReady = true
                _uiState.value = _uiState.value.copy(
                    state = if (player.playbackState == Player.STATE_READY) {
                        UiStreamState.PLAYING
                    } else {
                        UiStreamState.CONNECTING
                    },
                )
            }

            UiStreamState.PLAYING, UiStreamState.CONNECTING -> {
                player.playWhenReady = false
                _uiState.value = _uiState.value.copy(state = UiStreamState.PAUSED)
                scope.launch { flushActivePodcastProgressNow() }
            }
        }
    }

    fun stopPlayback(notifyService: Boolean = true) {
        tickJob?.cancel()
        tickJob = null
        if (notifyService) {
            val stopIntent = Intent(context, RadioPlaybackService::class.java).apply {
                action = RadioPlaybackService.ACTION_STOP
            }
            runCatching { context.startService(stopIntent) }
        }
        scope.launch {
            finalizeHistory(cleanEof = false)
            player.stop()
            player.clearMediaItems()
            activeItem = null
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
        if (cur.source.sourceType != SourceType.FILE) return
        scope.launch {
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
        val prog = activeProgram ?: return
        scope.launch {
            withContext(Dispatchers.IO) {
                core.upsertVote(prog.id, filePath, cur.source.id, vote)
            }
            _uiState.value = _uiState.value.copy(currentVote = vote)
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
            refreshUpcoming()
        }
    }

    private fun startTickLoop() {
        tickJob?.cancel()
        tickJob = scope.launch {
            while (isActive) {
                delay(1_000L)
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

        val prog = withContext(Dispatchers.IO) {
            runCatching { core.getActiveProgram() }.getOrNull()
        } ?: return
        activeProgram = prog

        if (isOverrunningPodcast(cur, nowMs)) {
            return
        }

        val needsSwitch = withContext(Dispatchers.IO) {
            runCatching {
                core.needsScheduleSwitch(
                    programId = prog.id,
                    activeSlotId = cur.slotMatch?.slot?.id,
                    activeWindowStart = cur.slotMatch?.windowStart,
                    activeSourceId = cur.source.id,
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
        val posMs = player.currentPosition
        if (posMs > 0L) return posMs / 1000.0
        if (cur.source.sourceType == SourceType.PODCAST && cur.resumePositionSec > 0.0) {
            return cur.resumePositionSec
        }
        return ((System.currentTimeMillis() - startedAtMs).coerceAtLeast(0L)) / 1000.0
    }

    private fun playerDurationSec(): Double? {
        val d = player.duration
        return if (d != C.TIME_UNSET && d > 0L) d / 1000.0 else null
    }

    private fun isOverrunningPodcast(cur: PlaybackItem, nowMs: Long): Boolean {
        val sm = cur.slotMatch ?: return false
        if (cur.onFallback || cur.source.sourceType != SourceType.PODCAST || !sm.slot.endOnEpisodeConclude) {
            return false
        }
        val winEnd = runCatching { ZonedDateTime.parse(sm.windowEnd) }.getOrNull() ?: return false
        if (ZonedDateTime.now().isBefore(winEnd)) {
            return false
        }
        val start = overrunStartMs ?: nowMs.also { overrunStartMs = it }
        return (nowMs - start) / 1000.0 < OVERRUN_CAP_SEC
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
            if (historyRecorded) return
            if (shouldCompletePodcast(elapsed, dur, cleanEof)) {
                historyRecorded = true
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

    private suspend fun handleCleanEof() {
        val cur = activeItem ?: return
        val prog = activeProgram ?: return
        finalizeHistory(cleanEof = true)
        if (cur.source.sourceType == SourceType.FILE) {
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
                applyDecision(dec, crossfade = true)
            } finally {
                switchLock = false
            }
            return
        }
        cur.slotMatch?.let { sm ->
            if (!cur.onFallback && cur.source.sourceType == SourceType.PODCAST && sm.slot.endOnEpisodeConclude) {
                withContext(Dispatchers.IO) {
                    core.markSlotCompleted(prog.id, sm.slot.id, sm.windowStart)
                }
            }
        }
        switchToPlanned(crossfade = true)
    }

    private suspend fun handlePlaybackFailure(code: String, detail: String) {
        val cur = activeItem
        _uiState.value = _uiState.value.copy(
            errorCode = code,
            errorDetail = detail,
        )
        if (cur != null) {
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

    private suspend fun switchToPlanned(crossfade: Boolean) {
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
            applyDecision(dec, crossfade = crossfade)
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

    private suspend fun applyDecision(
        dec: uniffi.radio_core.NextPlayDecision,
        crossfade: Boolean,
    ) {
        val item = dec.item
        if (item == null) {
            finalizeHistory(cleanEof = false)
            player.stop()
            player.clearMediaItems()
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
            core.markSourceFailed(item.source.id)
            nextRetryAtMs = System.currentTimeMillis() + SILENT_RETRY_MS
            _uiState.value = _uiState.value.copy(
                state = UiStreamState.ERROR,
                errorCode = "source_unavailable",
                errorDetail = item.title,
            )
            return
        }

        val prog = activeProgram
        val fadeMs = if (crossfade && activeItem != null) (prog?.crossfadeMs ?: 500).coerceIn(0, 3000) else 0
        if (fadeMs > 0 && player.isPlaying) {
            fadeVolume(1f, 0f, fadeMs / 2L)
        }
        finalizeHistory(cleanEof = false)

        activeItem = item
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

        val vote = if (item.filePath != null && prog != null) {
            withContext(Dispatchers.IO) {
                runCatching { core.getVote(prog.id, item.filePath!!) }.getOrDefault(0)
            }
        } else {
            0
        }

        val mediaItem = MediaItem.Builder()
            .setUri(resolvedUri)
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle(item.title)
                    .setArtist(item.source.name)
                    .build()
            )
            .build()

        val startPosMs = if (item.source.sourceType == SourceType.PODCAST && item.resumePositionSec > 0.0) {
            (item.resumePositionSec * 1000.0).toLong()
        } else {
            0L
        }
        player.volume = if (fadeMs > 0) 0f else 1f
        if (startPosMs > 0L) {
            player.setMediaItem(mediaItem, startPosMs)
        } else {
            player.setMediaItem(mediaItem)
        }
        player.prepare()
        player.playWhenReady = true
        if (fadeMs > 0) {
            fadeVolume(0f, 1f, fadeMs / 2L)
        }

        val currentUiState = when {
            !player.playWhenReady -> UiStreamState.PAUSED
            player.playbackState == Player.STATE_READY -> UiStreamState.PLAYING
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
            currentVote = vote,
            errorCode = dec.errorCode,
            errorDetail = dec.errorDetail,
            statusNoteCode = dec.statusNoteCode,
            elapsedSec = item.resumePositionSec,
            durationSec = item.durationSec,
        )
        refreshUpcoming()
    }

    private suspend fun fadeVolume(from: Float, to: Float, durationMs: Long) {
        if (durationMs <= 20L) {
            player.volume = to
            return
        }
        val steps = 8
        val stepDelay = (durationMs / steps).coerceAtLeast(10L)
        for (i in 1..steps) {
            val frac = i.toFloat() / steps.toFloat()
            player.volume = from + (to - from) * frac
            delay(stepDelay)
        }
    }

    private suspend fun resolvePlayableUri(item: PlaybackItem): Uri? {
        return when (item.source.sourceType) {
            SourceType.FILE -> item.filePath?.let { library.resolveContentUri(it) }
            SourceType.PODCAST -> Uri.parse(item.mediaTarget)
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
            buildSet {
                addAll(prog.sourceIds)
                add(prog.defaultSourceId)
                add(prog.fallbackSourceId)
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
}
