package com.fhorschig.radioprogram.media

import android.util.Log
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import uniffi.radio_core.CachedPodcastEpisode
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.PodcastCacheKey
import uniffi.radio_core.RadioCore
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import uniffi.radio_core.filterContentEpisodes
import java.io.File
import java.net.URI
import java.security.MessageDigest
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

data class PodcastPrecacheResult(
    val downloadedCount: Int,
    val cachedCount: Int,
    val failedCount: Int,
)

fun interface EpisodeAudioDownloader {
    suspend fun downloadToFile(url: String, destFile: File, maxBytes: Long): Long
}

class PodcastEpisodeCache(
    private val cacheDir: File,
    private val core: RadioCore,
    private val downloader: EpisodeAudioDownloader,
    private val maxEpisodesPerContent: Int = DEFAULT_MAX_EPISODES_PER_CONTENT,
    private val maxTotalBytes: Long = DEFAULT_MAX_CACHE_BYTES,
    private val maxEpisodeBytes: Long = HttpFetcher.DEFAULT_MAX_EPISODE_BYTES,
) {
    companion object {
        private const val TAG = "PodcastEpisodeCache"
        const val DEFAULT_MAX_EPISODES_PER_CONTENT = 20
        const val DEFAULT_MAX_CACHE_BYTES = 1024L * 1024L * 1024L
    }

    private val syncMutex = Mutex()

    fun resolveLocalFile(sourceId: String, episodeGuid: String): File? {
        val row = core.getCachedPodcastEpisode(sourceId, episodeGuid) ?: return null
        val candidate = File(cacheDir, row.fileName)
        return if (candidate.isFile && candidate.length() > 0L) candidate else null
    }

    suspend fun syncContent(
        content: Source,
        parent: Source,
        episodes: List<EpisodeInfo>,
    ): PodcastPrecacheResult {
        if (content.sourceType != SourceType.PODCAST) {
            return PodcastPrecacheResult(0, 0, 0)
        }
        val cfg = content.contentConfig ?: return PodcastPrecacheResult(0, 0, 0)
        if (!cfg.precacheEpisodes) {
            return PodcastPrecacheResult(0, 0, 0)
        }
        val historyId = content.parentSourceId?.takeIf { it.isNotBlank() } ?: parent.id
        val playedGuids = runCatching { core.getAllPlayedGuids(historyId) }
            .onFailure { err ->
                if (err is CancellationException) throw err
                Log.w(TAG, "Failed loading played GUIDs for $historyId", err)
            }
            .getOrDefault(emptyList())
        val nowIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
        val matching = filterContentEpisodes(episodes, content, playedGuids, nowIso)
            .take(maxEpisodesPerContent)
        if (matching.isEmpty()) {
            return PodcastPrecacheResult(0, 0, 0)
        }
        return syncMutex.withLock {
            if (core.getSource(historyId) == null) {
                return@withLock PodcastPrecacheResult(0, 0, 0)
            }
            cacheDir.mkdirs()
            var usedBytes = runCatching {
                core.listCachedPodcastEpisodes().sumOf { it.fileSizeBytes.coerceAtLeast(0L) }
            }.onFailure { err ->
                if (err is CancellationException) throw err
                Log.w(TAG, "Failed calculating cached podcast bytes", err)
            }.getOrDefault(0L)
            var downloaded = 0
            var alreadyCached = 0
            var failed = 0
            for (ep in matching) {
                if (resolveLocalFile(historyId, ep.guid) != null) {
                    alreadyCached += 1
                    continue
                }
                val remaining = maxTotalBytes - usedBytes
                if (remaining <= 0L) {
                    Log.w(TAG, "Podcast cache full ($maxTotalBytes B); skipping ${ep.guid}")
                    break
                }
                val fileName = buildCacheFileName(historyId, ep)
                val dest = File(cacheDir, fileName)
                val cap = minOf(maxEpisodeBytes, remaining)
                val bytes = runCatching { downloader.downloadToFile(ep.url, dest, cap) }
                    .onFailure { err ->
                        if (err is CancellationException) throw err
                        Log.w(TAG, "Download error for ${ep.guid}: ${err.message}", err)
                    }
                    .getOrNull()
                if (bytes != null && bytes > 0L) {
                    val saved = runCatching {
                        core.upsertCachedPodcastEpisode(
                            sourceId = historyId,
                            episodeGuid = ep.guid,
                            fileName = fileName,
                            episodeTitle = ep.title,
                            episodeUrl = ep.url,
                            publishedAt = ep.publishedAt,
                            durationSec = ep.durationSec,
                            fileSizeBytes = bytes,
                        )
                    }.onFailure { err ->
                        if (err is CancellationException) throw err
                        Log.w(TAG, "Failed persisting cached episode ${ep.guid}", err)
                    }.isSuccess
                    if (saved) {
                        downloaded += 1
                        usedBytes += bytes
                    } else {
                        dest.delete()
                        failed += 1
                    }
                } else {
                    dest.delete()
                    failed += 1
                }
            }
            PodcastPrecacheResult(downloaded, alreadyCached, failed)
        }
    }

    private fun deleteSelectedLocked(keys: List<PodcastCacheKey>): Pair<Int, Long> {
        if (keys.isEmpty()) return 0 to 0L
        val byName = core.listCachedPodcastEpisodes()
            .associateBy { it.fileName }
        val deletedNames = core.deleteCachedPodcastEpisodes(keys)
        var freedBytes = 0L
        for (name in deletedNames) {
            val row: CachedPodcastEpisode? = byName[name]
            val file = File(cacheDir, name)
            if (file.exists()) {
                freedBytes += file.length()
                file.delete()
            } else if (row != null) {
                freedBytes += row.fileSizeBytes
            }
        }
        return deletedNames.size to freedBytes
    }

    suspend fun deleteSelected(keys: List<PodcastCacheKey>): Pair<Int, Long> =
        syncMutex.withLock { deleteSelectedLocked(keys) }

    suspend fun deleteIfAutoEnabled(sourceId: String, episodeGuid: String): Boolean =
        syncMutex.withLock {
            if (!core.getAutoDeletePlayedEpisodes()) return@withLock false
            val (deletedCount, _) = deleteSelectedLocked(
                listOf(PodcastCacheKey(sourceId = sourceId, episodeGuid = episodeGuid))
            )
            deletedCount > 0
        }

    suspend fun sweepPlayedIfEnabled(exclude: Pair<String, String>? = null): Pair<Int, Long> =
        syncMutex.withLock {
            if (!core.getAutoDeletePlayedEpisodes()) return@withLock 0 to 0L
            val keys = core.listCachedPodcastEpisodes()
                .filter { it.isPlayed && (it.sourceId to it.episodeGuid) != exclude }
                .map { PodcastCacheKey(sourceId = it.sourceId, episodeGuid = it.episodeGuid) }
            deleteSelectedLocked(keys)
        }

    suspend fun deleteSourceWithCache(sourceId: String): Int = syncMutex.withLock {
        val names = core.listCachedPodcastEpisodes()
            .filter { it.sourceId == sourceId }
            .map { it.fileName }
        core.deleteSource(sourceId)
        var removed = 0
        for (name in names) {
            val file = File(cacheDir, name)
            if (file.isFile && file.delete()) {
                removed += 1
            }
        }
        removed
    }

    private fun buildCacheFileName(sourceId: String, ep: EpisodeInfo): String {
        val digest = MessageDigest.getInstance("SHA-256")
            .digest("$sourceId\u0000${ep.guid}".toByteArray(Charsets.UTF_8))
        val hex = digest.joinToString("") { "%02x".format(it) }.take(32)
        val ext = guessExtension(ep.url)
        return "$hex$ext"
    }

    private fun guessExtension(url: String): String {
        val path = runCatching { URI(url).path ?: "" }.getOrDefault("").lowercase()
        return when {
            path.endsWith(".m4a") -> ".m4a"
            path.endsWith(".aac") -> ".aac"
            path.endsWith(".ogg") -> ".ogg"
            path.endsWith(".opus") -> ".opus"
            path.endsWith(".wav") -> ".wav"
            else -> ".mp3"
        }
    }
}
