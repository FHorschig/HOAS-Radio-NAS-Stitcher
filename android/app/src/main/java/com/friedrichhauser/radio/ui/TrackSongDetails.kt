package com.friedrichhauser.radio.ui

import android.content.Context
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import com.friedrichhauser.radio.i18n.AppStrings
import com.friedrichhauser.radio.media.LocalAudioFile
import com.friedrichhauser.radio.media.SafMediaLibrary
import com.friedrichhauser.radio.media.SongRichDetails
import com.friedrichhauser.radio.media.loadSongDetails
import com.friedrichhauser.radio.playback.MAX_MANUAL_QUEUE
import com.friedrichhauser.radio.playback.ManualQueueCatalog
import com.friedrichhauser.radio.playback.PlaybackEngine
import com.friedrichhauser.radio.playback.QueueCatalogItem
import com.friedrichhauser.radio.playback.SongPreviewPlayer
import com.friedrichhauser.radio.playback.SongPreviewState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import uniffi.radio_core.CoreException
import uniffi.radio_core.MusicPlayStats
import uniffi.radio_core.RadioCore
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import uniffi.radio_core.TrackVoteState
import uniffi.radio_core.UpcomingEntry
import java.util.Locale

data class TrackSongTarget(
    val sourceId: String,
    val sourceName: String,
    val filePath: String,
    val title: String,
    val durationSec: Double? = null,
)

fun normalizeTrackFilePath(raw: String): String =
    raw.replace('\\', '/').trim('/')

fun isTrackSongDetailsSupported(sourceType: SourceType, filePath: String?): Boolean =
    sourceType == SourceType.FILE && !filePath.isNullOrBlank()

fun trackSongTargetFromUpcoming(entry: UpcomingEntry): TrackSongTarget? {
    if (!isTrackSongDetailsSupported(entry.sourceType, entry.filePath)) return null
    val normPath = normalizeTrackFilePath(entry.filePath.orEmpty())
    return TrackSongTarget(
        sourceId = entry.sourceId,
        sourceName = entry.sourceName,
        filePath = normPath,
        title = entry.title.ifBlank { ManualQueueCatalog.fileStem(normPath) },
        durationSec = entry.durationSec,
    )
}

fun trackSongTargetFromQueueItem(item: QueueCatalogItem): TrackSongTarget? {
    if (!isTrackSongDetailsSupported(item.sourceType, item.filePath)) return null
    val normPath = normalizeTrackFilePath(item.filePath.orEmpty())
    return TrackSongTarget(
        sourceId = item.sourceId,
        sourceName = item.sourceName,
        filePath = normPath,
        title = item.title.ifBlank { ManualQueueCatalog.fileStem(normPath) },
        durationSec = item.durationSec,
    )
}

fun resolveFileRootSource(sources: List<Source>, sourceId: String): Source? {
    val found = sources.firstOrNull { it.id == sourceId } ?: return null
    val parentId = found.parentSourceId?.takeIf { it.isNotBlank() } ?: return found
    return sources.firstOrNull { it.id == parentId } ?: found
}

fun buildFallbackSongDetails(
    target: TrackSongTarget,
    rootSource: Source?,
    voteState: TrackVoteState,
    playStats: MusicPlayStats,
): SongRichDetails {
    val fileName = target.filePath.substringAfterLast('/')
    val ext = fileName.substringAfterLast('.', "").uppercase().ifBlank { "AUDIO" }
    val fallbackTitle = target.title.ifBlank { ManualQueueCatalog.fileStem(target.filePath) }
    return SongRichDetails(
        sourceId = rootSource?.id ?: target.sourceId,
        sourceName = rootSource?.name ?: target.sourceName,
        filePath = target.filePath,
        fileName = fileName,
        title = fallbackTitle,
        artist = null,
        album = null,
        year = null,
        genre = null,
        formatName = ext,
        bitrateKbps = null,
        durationSec = target.durationSec,
        fileSizeBytes = 0L,
        voteState = voteState,
        playStats = playStats,
    )
}

fun toBrowserEntry(target: TrackSongTarget, details: SongRichDetails?): SongBrowserEntry {
    val vote = details?.voteState
    val stats = details?.playStats
    return SongBrowserEntry(
        filePath = target.filePath,
        title = details?.title ?: target.title,
        vote = vote?.vote ?: 0,
        likeCount = vote?.likeCount ?: 0,
        hotness = vote?.effectiveHotness ?: 0.0,
        effectiveWeight = vote?.effectiveWeight ?: 1.0,
        playCount = stats?.totalPlayCount ?: 0,
        lastPlayedAt = stats?.lastPlayedAt,
        durationSec = details?.durationSec ?: target.durationSec,
    )
}

private fun defaultVoteState(filePath: String): TrackVoteState = TrackVoteState(
    filePath = filePath,
    vote = 0,
    likeCount = 0,
    hotness = 0.0,
    hotnessUpdatedAt = null,
    effectiveHotness = 0.0,
    effectiveWeight = 1.0,
)

private fun defaultPlayStats(filePath: String): MusicPlayStats = MusicPlayStats(
    filePath = filePath,
    totalPlayCount = 0,
    lastPlayedAt = null,
)

@Stable
class TrackSongDetailsController(
    private val context: Context,
    private val core: RadioCore,
    private val library: SafMediaLibrary,
    private val engine: PlaybackEngine,
    private val previewPlayer: SongPreviewPlayer,
    private val snackbar: SnackbarHostState,
    private val scope: CoroutineScope,
    private val getStrings: () -> AppStrings,
    private val getSources: () -> List<Source>,
) {
    var target by mutableStateOf<TrackSongTarget?>(null)
        private set
    var rootSource by mutableStateOf<Source?>(null)
        private set
    var audioFile by mutableStateOf<LocalAudioFile?>(null)
        private set
    var details by mutableStateOf<SongRichDetails?>(null)
        private set
    var loading by mutableStateOf(false)
        private set
    var busy by mutableStateOf(false)
        private set

    private var loadJob: Job? = null

    fun open(newTarget: TrackSongTarget) {
        loadJob?.cancel()
        target = newTarget
        details = null
        audioFile = null
        loading = true
        val resolvedRoot = resolveFileRootSource(getSources(), newTarget.sourceId)
        rootSource = resolvedRoot
        loadJob = scope.launch {
            try {
                val rootPath = resolvedRoot?.path
                val matched = if (!rootPath.isNullOrBlank()) {
                    val files = runCatching {
                        library.scanFolder(rootPath, forceRefresh = false)
                    }.getOrDefault(emptyList())
                    files.firstOrNull { normalizeTrackFilePath(it.relPath) == newTarget.filePath }
                } else {
                    null
                }
                audioFile = matched
                val loaded = if (resolvedRoot != null && matched != null) {
                    loadSongDetails(context, core, resolvedRoot, matched)
                } else {
                    loadFallbackDetails(newTarget, resolvedRoot)
                }
                details = loaded
                loading = false
            } catch (exc: CancellationException) {
                throw exc
            }
        }
    }

    private suspend fun loadFallbackDetails(
        t: TrackSongTarget,
        root: Source?,
    ): SongRichDetails = withContext(Dispatchers.IO) {
        val voteState = runCatching { core.getVoteState(t.filePath) }
            .getOrDefault(defaultVoteState(t.filePath))
        val playStats = runCatching { core.getMusicPlayStats(t.filePath) }
            .getOrDefault(defaultPlayStats(t.filePath))
        buildFallbackSongDetails(t, root, voteState, playStats)
    }

    fun togglePreview() {
        val root = rootSource ?: return
        val file = audioFile ?: return
        val title = details?.title ?: target?.title.orEmpty()
        previewPlayer.playOrToggle(root.id, file.relPath, title, file.contentUri)
    }

    fun queueCurrent() {
        val t = target ?: return
        val d = details
        val item = QueueCatalogItem(
            sourceId = rootSource?.id ?: t.sourceId,
            sourceName = rootSource?.name ?: t.sourceName,
            sourceType = SourceType.FILE,
            title = d?.title ?: t.title,
            subtitle = t.filePath,
            filePath = t.filePath,
            durationSec = d?.durationSec ?: t.durationSec,
        )
        scope.launch {
            val strings = getStrings()
            engine.enqueueManualItem(item)
                .onSuccess {
                    snackbar.showSnackbar(
                        String.format(Locale.ROOT, strings.queueNowAddedFmt, item.title),
                    )
                }
                .onFailure { err ->
                    val msg = if (err is CoreException.Conflict) {
                        strings.queueNowFull
                    } else {
                        err.message ?: strings.statusError
                    }
                    snackbar.showSnackbar(msg)
                }
        }
    }

    fun rate(level: Int) {
        val t = target ?: return
        val sourceId = rootSource?.id ?: t.sourceId
        scope.launch {
            busy = true
            val result = withContext(Dispatchers.IO) {
                runCatching { core.setVoteLevel(t.filePath, sourceId, level) }
            }
            val strings = getStrings()
            result
                .onSuccess { st ->
                    details = details?.copy(voteState = st)
                    engine.syncCurrentVoteFromCore()
                    snackbar.showSnackbar(strings.savedMsg)
                }
                .onFailure { err ->
                    snackbar.showSnackbar(err.message ?: strings.statusError)
                }
            busy = false
        }
    }

    fun dismiss() {
        loadJob?.cancel()
        loadJob = null
        val closingPath = target?.filePath
        val previewPath = previewPlayer.state.value.filePath?.let(::normalizeTrackFilePath)
        if (closingPath != null && previewPath == closingPath) {
            previewPlayer.stop(restoreRadio = true)
        }
        target = null
        rootSource = null
        audioFile = null
        details = null
        loading = false
        busy = false
    }
}

@Composable
fun rememberTrackSongDetailsController(
    core: RadioCore,
    library: SafMediaLibrary,
    engine: PlaybackEngine,
    previewPlayer: SongPreviewPlayer,
    snackbar: SnackbarHostState,
    scope: CoroutineScope,
    strings: AppStrings,
    sources: List<Source>,
): TrackSongDetailsController {
    val context = LocalContext.current
    val latestStrings by rememberUpdatedState(strings)
    val latestSources by rememberUpdatedState(sources)
    return remember(context, core, library, engine, previewPlayer, snackbar, scope) {
        TrackSongDetailsController(
            context = context,
            core = core,
            library = library,
            engine = engine,
            previewPlayer = previewPlayer,
            snackbar = snackbar,
            scope = scope,
            getStrings = { latestStrings },
            getSources = { latestSources },
        )
    }
}

@Composable
fun TrackSongDetailsHost(
    controller: TrackSongDetailsController,
    strings: AppStrings,
    previewState: SongPreviewState,
    manualQueueCount: Int,
) {
    val activeTarget = controller.target ?: return
    val previewPath = previewState.filePath?.let(::normalizeTrackFilePath)
    val isPlayingPreview = previewPath == activeTarget.filePath && previewState.isPlaying
    SongDetailsSheet(
        strings = strings,
        entry = toBrowserEntry(activeTarget, controller.details),
        details = controller.details,
        loading = controller.loading,
        busy = controller.busy,
        isPlayingPreview = isPlayingPreview,
        queueFull = manualQueueCount >= MAX_MANUAL_QUEUE,
        onTogglePreview = controller::togglePreview,
        onQueue = controller::queueCurrent,
        onRateLevel = controller::rate,
        onDismiss = controller::dismiss,
        previewEnabled = controller.audioFile != null,
    )
}
