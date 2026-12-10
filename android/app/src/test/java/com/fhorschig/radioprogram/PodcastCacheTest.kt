package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.media.PodcastEpisodeCache
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastCacheKey
import uniffi.radio_core.PodcastContentMode
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.RadioCore
import uniffi.radio_core.SourceInput
import uniffi.radio_core.SourceType
import uniffi.radio_core.shouldCompletePodcast
import java.io.File
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

class PodcastCacheTest {
    @Test
    fun syncContentDownloadsWindowSelectiveDeleteAndAutoDelete() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_unit_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        val dbFile = File(tmpDir, "radio.db")
        val cacheDir = File(tmpDir, "podcast_cache")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 42u)
            val parent = core.createSource(
                SourceInput(
                    name = "Feed",
                    sourceType = SourceType.PODCAST,
                    url = "https://example.com/feed.rss",
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = null,
                    contentConfig = null,
                )
            )
            val content = core.createSource(
                SourceInput(
                    name = "Today Window",
                    sourceType = SourceType.PODCAST,
                    url = null,
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.TODAY,
                    parentSourceId = parent.id,
                    contentConfig = ContentConfig(
                        radioWindow = null,
                        podcastMode = PodcastContentMode.FILTER,
                        episodeGuids = emptyList(),
                        selectedDirs = emptyList(),
                        selectedFiles = emptyList(),
                        excludedFiles = emptyList(),
                        precacheEpisodes = true,
                    ),
                )
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            val episodes = listOf(
                EpisodeInfo(
                    guid = "ep-today",
                    title = "Today",
                    url = "https://cdn.example.com/today.mp3",
                    publishedAt = todayIso,
                    durationSec = 600.0,
                ),
                EpisodeInfo(
                    guid = "ep-old",
                    title = "Old",
                    url = "https://cdn.example.com/old.mp3",
                    publishedAt = "2020-01-01T08:00:00Z",
                    durationSec = 600.0,
                ),
            )
            val downloadedUrls = mutableListOf<String>()
            val cache = PodcastEpisodeCache(
                cacheDir = cacheDir,
                core = core,
                downloader = { url, dest ->
                    downloadedUrls.add(url)
                    val data = "AUDIO-$url".toByteArray()
                    dest.writeBytes(data)
                    data.size.toLong()
                },
            )
            val res = cache.syncContent(content, parent, episodes)
            assertEquals(1, res.downloadedCount)
            assertEquals(0, res.failedCount)
            assertEquals(listOf("https://cdn.example.com/today.mp3"), downloadedUrls)

            val localFile = cache.resolveLocalFile(parent.id, "ep-today")
            assertNotNull(localFile)
            assertTrue(localFile!!.exists())
            assertNull(cache.resolveLocalFile(parent.id, "ep-old"))

            // Auto-delete off preserves cached file even when completed
            assertFalse(core.getAutoDeletePlayedEpisodes())
            assertFalse(cache.deleteIfAutoEnabled(parent.id, "ep-today"))
            assertNotNull(cache.resolveLocalFile(parent.id, "ep-today"))

            // Auto-delete on + completion threshold removes only once threshold met
            assertTrue(core.setAutoDeletePlayedEpisodes(true))
            assertFalse(shouldCompletePodcast(100.0, 600.0, false))
            assertTrue(shouldCompletePodcast(590.0, 600.0, false))
            assertTrue(cache.deleteIfAutoEnabled(parent.id, "ep-today"))
            assertNull(cache.resolveLocalFile(parent.id, "ep-today"))
            assertFalse(localFile.exists())

            // Selective deletion keeps unchecked episode and deletes checked one
            val manual = core.createSource(
                SourceInput(
                    name = "Picked",
                    sourceType = SourceType.PODCAST,
                    url = null,
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = parent.id,
                    contentConfig = ContentConfig(
                        radioWindow = null,
                        podcastMode = PodcastContentMode.EPISODES,
                        episodeGuids = listOf("ep-today", "ep-old"),
                        selectedDirs = emptyList(),
                        selectedFiles = emptyList(),
                        excludedFiles = emptyList(),
                        precacheEpisodes = true,
                    ),
                )
            )
            val res2 = cache.syncContent(manual, parent, episodes)
            assertEquals(2, res2.downloadedCount)
            val (delCount, freed) = cache.deleteSelected(
                listOf(PodcastCacheKey(sourceId = parent.id, episodeGuid = "ep-old"))
            )
            assertEquals(1, delCount)
            assertTrue(freed > 0L)
            assertNull(cache.resolveLocalFile(parent.id, "ep-old"))
            assertNotNull(cache.resolveLocalFile(parent.id, "ep-today"))
        } finally {
            tmpDir.deleteRecursively()
        }
    }
}
