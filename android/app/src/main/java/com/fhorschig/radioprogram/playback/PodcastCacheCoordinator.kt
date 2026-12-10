package com.fhorschig.radioprogram.playback

import android.content.Context
import android.net.ConnectivityManager
import android.util.Log
import com.fhorschig.radioprogram.media.HttpFetcher
import com.fhorschig.radioprogram.media.PodcastEpisodeCache
import com.fhorschig.radioprogram.media.PodcastPrecacheResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.RadioCore
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import java.io.File

internal fun isActiveNetworkMetered(context: Context): Boolean = runCatching {
    val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
    cm?.isActiveNetworkMetered == true
}.getOrDefault(false)

class PodcastCacheCoordinator(
    private val context: Context?,
    private val core: RadioCore,
    private val fetcher: HttpFetcher,
    private val cache: PodcastEpisodeCache,
    private val scope: CoroutineScope,
    private val isMeteredNetwork: () -> Boolean = { context?.let(::isActiveNetworkMetered) == true },
    private val periodicIntervalMs: Long = DEFAULT_PERIODIC_SYNC_MS,
) {
    companion object {
        private const val TAG = "PodcastCacheCoordinator"
        const val DEFAULT_PERIODIC_SYNC_MS = 30L * 60L * 1000L
    }

    private val pendingLock = Any()
    private val pendingAutoDeletes = linkedSetOf<Pair<String, String>>()
    private var periodicJob: Job? = null

    fun start(activeKeyProvider: () -> Pair<String, String>?) {
        periodicJob?.cancel()
        periodicJob = scope.launch {
            while (isActive) {
                sweepPlayedIfEnabled(activeKeyProvider())
                warmAll()
                delay(periodicIntervalMs)
            }
        }
    }

    suspend fun warmAll() {
        if (isMeteredNetwork()) {
            Log.i(TAG, "Skipping background podcast pre-cache on metered network")
            return
        }
        val contents = withContext(Dispatchers.IO) {
            runCatching {
                core.listSources().filter {
                    it.parentSourceId != null &&
                        it.sourceType == SourceType.PODCAST &&
                        it.contentConfig?.precacheEpisodes == true
                }
            }.onFailure { err ->
                if (err is CancellationException) throw err
                Log.w(TAG, "Failed listing precache podcast contents", err)
            }.getOrDefault(emptyList())
        }
        contents.forEach { content ->
            runCatching {
                syncContent(content, bypassCache = false, allowMetered = false)
            }.onFailure { err ->
                if (err is CancellationException) throw err
                Log.w(TAG, "Background podcast precache failed for ${content.name}", err)
            }
        }
    }

    suspend fun syncContent(
        content: Source,
        bypassCache: Boolean = true,
        allowMetered: Boolean = true,
    ): PodcastPrecacheResult {
        if (content.sourceType != SourceType.PODCAST || content.contentConfig?.precacheEpisodes != true) {
            return PodcastPrecacheResult(0, 0, 0)
        }
        if (!allowMetered && isMeteredNetwork()) {
            Log.i(TAG, "Deferring background precache for ${content.name} on metered network")
            return PodcastPrecacheResult(0, 0, 0)
        }
        val parent = withContext(Dispatchers.IO) {
            val pid = content.parentSourceId ?: return@withContext null
            runCatching { core.getSource(pid) }
                .onFailure { err ->
                    if (err is CancellationException) throw err
                    Log.w(TAG, "Failed loading parent source $pid", err)
                }
                .getOrNull()
        } ?: return PodcastPrecacheResult(0, 0, 0)
        val url = parent.url ?: return PodcastPrecacheResult(0, 0, 0)
        val episodes = fetcher.fetchPodcastEpisodes(url, bypassCache = bypassCache)
        return withContext(Dispatchers.IO) {
            cache.syncContent(content, parent, episodes)
        }
    }

    fun scheduleContentSync(content: Source) {
        if (content.sourceType != SourceType.PODCAST || content.contentConfig?.precacheEpisodes != true) {
            return
        }
        scope.launch {
            runCatching {
                syncContent(content, bypassCache = true, allowMetered = false)
            }.onFailure { err ->
                if (err is CancellationException) throw err
                Log.w(TAG, "Scheduled podcast precache failed for ${content.name}", err)
            }
        }
    }

    fun resolveLocalFile(source: Source, episode: EpisodeInfo): File? {
        val historyId = source.parentSourceId?.takeIf { it.isNotBlank() } ?: source.id
        return cache.resolveLocalFile(historyId, episode.guid)
    }

    fun markPendingAutoDelete(source: Source, episode: EpisodeInfo?) {
        if (source.sourceType != SourceType.PODCAST) return
        val ep = episode ?: return
        val historyId = source.parentSourceId?.takeIf { it.isNotBlank() } ?: source.id
        synchronized(pendingLock) {
            pendingAutoDeletes.add(historyId to ep.guid)
        }
    }

    suspend fun flushPendingAutoDeletes() {
        val batch = synchronized(pendingLock) {
            if (pendingAutoDeletes.isEmpty()) {
                emptyList()
            } else {
                pendingAutoDeletes.toList().also { pendingAutoDeletes.clear() }
            }
        }
        if (batch.isEmpty()) return
        withContext(Dispatchers.IO) {
            for ((sourceId, guid) in batch) {
                runCatching {
                    cache.deleteIfAutoEnabled(sourceId, guid)
                }.onFailure { err ->
                    if (err is CancellationException) throw err
                    Log.w(TAG, "Auto-delete failed for $sourceId/$guid", err)
                }
            }
        }
    }

    suspend fun sweepPlayedIfEnabled(exclude: Pair<String, String>? = null): Pair<Int, Long> =
        withContext(Dispatchers.IO) {
            runCatching {
                cache.sweepPlayedIfEnabled(exclude)
            }.onFailure { err ->
                if (err is CancellationException) throw err
                Log.w(TAG, "Played podcast cache sweep failed", err)
            }.getOrDefault(0 to 0L)
        }
}
