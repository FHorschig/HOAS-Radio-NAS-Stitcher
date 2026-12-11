package com.fhorschig.radioprogram.media

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.parseM3uText
import uniffi.radio_core.parsePlsText
import uniffi.radio_core.parseRssXml
import java.io.IOException
import java.time.ZoneId
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

class HttpFetcher {
    companion object {
        const val USER_AGENT = "RadioProgramAndroid/1.0 (+https://home-assistant.io)"
        private const val RSS_CACHE_TTL_MS = 120_000L
        const val DEFAULT_MAX_EPISODE_BYTES = 250L * 1024L * 1024L
        private const val DOWNLOAD_BUF_BYTES = 16_384
    }

    private data class CacheEntry(
        val expiresAtMs: Long,
        val episodes: List<EpisodeInfo>,
    )

    private val client by lazy {
        OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(12, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
            .build()
    }

    private val downloadClient by lazy {
        client.newBuilder()
            .readTimeout(60, TimeUnit.SECONDS)
            .build()
    }

    private val rssCache = ConcurrentHashMap<String, CacheEntry>()

    suspend fun fetchPodcastEpisodes(
        url: String,
        bypassCache: Boolean = false,
    ): List<EpisodeInfo> = withContext(Dispatchers.IO) {
        val nowMs = System.currentTimeMillis()
        if (!bypassCache) {
            rssCache[url]?.let { entry ->
                if (nowMs < entry.expiresAtMs) return@withContext entry.episodes
            }
        }
        val body = fetchText(url)
        val tzName = ZoneId.systemDefault().id
        val parsed = parseRssXml(body, tzName)
        rssCache[url] = CacheEntry(nowMs + RSS_CACHE_TTL_MS, parsed)
        parsed
    }

    suspend fun resolveRadioUrl(rawUrl: String): String = withContext(Dispatchers.IO) {
        val lower = rawUrl.lowercase()
        val isPls = lower.endsWith(".pls") || lower.contains(".pls?")
        val isM3u = lower.endsWith(".m3u") || lower.contains(".m3u?")
        if (!isPls && !isM3u) {
            return@withContext rawUrl
        }
        val text = fetchText(rawUrl)
        val resolved = if (isPls) {
            parsePlsText(text)
        } else {
            parseM3uText(text, rawUrl)
        }
        resolved ?: rawUrl
    }

    suspend fun checkReachable(url: String): Boolean = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder()
                .url(url)
                .header("User-Agent", USER_AGENT)
                .get()
                .build()
            client.newCall(req).execute().use { resp ->
                resp.isSuccessful
            }
        } catch (_: Exception) {
            false
        }
    }

    suspend fun downloadToFile(
        url: String,
        destFile: java.io.File,
        maxBytes: Long = DEFAULT_MAX_EPISODE_BYTES,
    ): Long = withContext(Dispatchers.IO) {
        destFile.parentFile?.mkdirs()
        val partFile = java.io.File(destFile.parentFile, "${destFile.name}.part")
        val req = Request.Builder()
            .url(url)
            .header("User-Agent", USER_AGENT)
            .get()
            .build()
        try {
            downloadClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    throw IOException("HTTP ${resp.code} for $url")
                }
                val body = resp.body ?: throw IOException("Empty response for $url")
                java.io.FileOutputStream(partFile).use { out ->
                    val buf = ByteArray(DOWNLOAD_BUF_BYTES)
                    var total = 0L
                    body.byteStream().use { stream ->
                        while (true) {
                            val n = stream.read(buf)
                            if (n < 0) break
                            total += n
                            if (total > maxBytes) {
                                throw IOException("Episode exceeds cache limit ($maxBytes bytes)")
                            }
                            out.write(buf, 0, n)
                        }
                    }
                    if (total <= 0L) {
                        throw IOException("Empty podcast audio response for $url")
                    }
                }
            }
            if (destFile.exists()) {
                destFile.delete()
            }
            if (!partFile.renameTo(destFile)) {
                throw IOException("Failed to rename ${partFile.name} to ${destFile.name}")
            }
            destFile.length()
        } catch (t: Throwable) {
            partFile.delete()
            throw t
        }
    }

    private fun fetchText(url: String): String {
        val req = Request.Builder()
            .url(url)
            .header("User-Agent", USER_AGENT)
            .get()
            .build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw IOException("HTTP ${resp.code} for $url")
            }
            return resp.body?.string() ?: ""
        }
    }
}
