package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.media.HttpFetcher
import com.fhorschig.radioprogram.media.PodcastEpisodeCache
import com.fhorschig.radioprogram.playback.PodcastCacheCoordinator
import com.fhorschig.radioprogram.ui.decodeCacheKey
import com.fhorschig.radioprogram.ui.encodeCacheKey
import com.fhorschig.radioprogram.ui.reconcileClearCacheSelection
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.CachedPodcastEpisode
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.CoreException
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastCacheKey
import uniffi.radio_core.PodcastContentMode
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramCreateInput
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
                downloader = { url, dest, _ ->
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

    @Test
    fun clearCacheSelectionRoundTripAndRotationPreservesChanges() {
        val colonKey = encodeCacheKey("src:1", "urn:uuid:abc:123")
        val decoded = decodeCacheKey(colonKey)
        assertNotNull(decoded)
        assertEquals("src:1", decoded!!.sourceId)
        assertEquals("urn:uuid:abc:123", decoded.episodeGuid)
        assertNull(decodeCacheKey("malformed"))

        val epA = CachedPodcastEpisode(
            sourceId = "s1",
            sourceName = "Feed",
            episodeGuid = "urn:ep:1",
            fileName = "1.mp3",
            episodeTitle = "Ep 1",
            episodeUrl = "https://example.com/1.mp3",
            publishedAt = null,
            durationSec = 100.0,
            fileSizeBytes = 100L,
            downloadedAt = "2026-12-10T00:00:00Z",
            isPlayed = false,
        )
        val epB = epA.copy(episodeGuid = "urn:ep:2", fileName = "2.mp3", episodeTitle = "Ep 2")
        val epC = epA.copy(episodeGuid = "urn:ep:3", fileName = "3.mp3", episodeTitle = "Ep 3")

        val (init1, sel1) = reconcileClearCacheSelection(
            episodes = listOf(epA, epB, epC),
            hasInitializedSelection = false,
            savedSelection = emptyList(),
        )
        assertTrue(init1)
        assertEquals(
            setOf(
                encodeCacheKey("s1", "urn:ep:1"),
                encodeCacheKey("s1", "urn:ep:2"),
                encodeCacheKey("s1", "urn:ep:3"),
            ),
            sel1,
        )

        // Simulate user unchecking epB + epC having been deleted before rotation.
        val (init2, sel2) = reconcileClearCacheSelection(
            episodes = listOf(epA, epB),
            hasInitializedSelection = true,
            savedSelection = listOf(
                encodeCacheKey("s1", "urn:ep:1"),
                encodeCacheKey("s1", "urn:ep:3"),
            ),
        )
        assertTrue(init2)
        assertEquals(setOf(encodeCacheKey("s1", "urn:ep:1")), sel2)

        // Simulate "Select none" surviving rotation.
        val (_, sel3) = reconcileClearCacheSelection(
            episodes = listOf(epA, epB),
            hasInitializedSelection = true,
            savedSelection = emptyList(),
        )
        assertTrue(sel3.isEmpty())
    }

    @Test
    fun crossProgramPlayedGuidExclusionSkipsEpisodesPlayedInOtherPrograms() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_xprog_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 11u)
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
                    name = "All Eps",
                    sourceType = SourceType.PODCAST,
                    url = null,
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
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
            val otherProgram = core.createProgram(
                ProgramCreateInput(name = "Evening", sourceIds = listOf(content.id), crossfadeMs = 0),
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            core.recordPodcastPlayed(
                otherProgram.id,
                parent.id,
                "ep-played",
                "Played Elsewhere",
                "https://cdn.example.com/played.mp3",
                todayIso,
            )

            val downloadedUrls = mutableListOf<String>()
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { url, dest, _ ->
                    downloadedUrls.add(url)
                    val data = "AUDIO-$url".toByteArray()
                    dest.writeBytes(data)
                    data.size.toLong()
                },
            )
            val res = cache.syncContent(
                content,
                parent,
                listOf(
                    EpisodeInfo("ep-played", "Played", "https://cdn.example.com/played.mp3", todayIso, 300.0),
                    EpisodeInfo("ep-fresh", "Fresh", "https://cdn.example.com/fresh.mp3", todayIso, 300.0),
                ),
            )
            assertEquals(1, res.downloadedCount)
            assertEquals(listOf("https://cdn.example.com/fresh.mp3"), downloadedUrls)
            assertNull(cache.resolveLocalFile(parent.id, "ep-played"))
            assertNotNull(cache.resolveLocalFile(parent.id, "ep-fresh"))
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun syncContentRespectsEpisodeCountAndByteCaps() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_caps_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)

            // Count cap = 2
            val core1 = RadioCore.open(File(tmpDir, "r1.db").absolutePath, 12u)
            val p1 = core1.createSource(
                SourceInput("P1", SourceType.PODCAST, "https://e.org/1.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val c1 = core1.createSource(
                SourceInput("C1", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, p1.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            val countCache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "c1"),
                core = core1,
                downloader = { url, dest, _ ->
                    val b = "123456".toByteArray()
                    dest.writeBytes(b)
                    b.size.toLong()
                },
                maxEpisodesPerContent = 2,
            )
            val countRes = countCache.syncContent(
                c1,
                p1,
                listOf(
                    EpisodeInfo("g1", "E1", "https://e.org/1.mp3", todayIso, 60.0),
                    EpisodeInfo("g2", "E2", "https://e.org/2.mp3", todayIso, 60.0),
                    EpisodeInfo("g3", "E3", "https://e.org/3.mp3", todayIso, 60.0),
                ),
            )
            assertEquals(2, countRes.downloadedCount)
            assertEquals(2, core1.listCachedPodcastEpisodes().size)

            // Total & per-episode byte caps
            val core2 = RadioCore.open(File(tmpDir, "r2.db").absolutePath, 13u)
            val p2 = core2.createSource(
                SourceInput("P2", SourceType.PODCAST, "https://e.org/2.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val c2 = core2.createSource(
                SourceInput("C2", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, p2.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            val payloads = mapOf(
                "https://e.org/big.mp3" to ByteArray(10) { 1 },
                "https://e.org/a.mp3" to ByteArray(6) { 2 },
                "https://e.org/b.mp3" to ByteArray(6) { 3 },
                "https://e.org/c.mp3" to ByteArray(6) { 4 },
            )
            val attempted = mutableListOf<String>()
            val byteCache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "c2"),
                core = core2,
                downloader = { url, dest, maxBytes ->
                    attempted.add(url)
                    val data = payloads.getValue(url)
                    if (data.size.toLong() > maxBytes) {
                        throw IllegalStateException("exceeds $maxBytes")
                    }
                    dest.writeBytes(data)
                    data.size.toLong()
                },
                maxEpisodesPerContent = 10,
                maxTotalBytes = 12L,
                maxEpisodeBytes = 8L,
            )
            val byteRes = byteCache.syncContent(
                c2,
                p2,
                listOf(
                    EpisodeInfo("gb", "Big", "https://e.org/big.mp3", todayIso, 60.0),
                    EpisodeInfo("ga", "A", "https://e.org/a.mp3", todayIso, 60.0),
                    EpisodeInfo("gb2", "B", "https://e.org/b.mp3", todayIso, 60.0),
                    EpisodeInfo("gc", "C", "https://e.org/c.mp3", todayIso, 60.0),
                ),
            )
            assertEquals(2, byteRes.downloadedCount)
            assertEquals(1, byteRes.failedCount)
            assertFalse("https://e.org/c.mp3" in attempted)
            assertEquals(12L, core2.listCachedPodcastEpisodes().sumOf { it.fileSizeBytes })
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun sweepPlayedIfEnabledPurgesPlayedExceptExcludedActive() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_sweep_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 14u)
            val parent = core.createSource(
                SourceInput("Feed", SourceType.PODCAST, "https://e.org/f.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val content = core.createSource(
                SourceInput("C", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, parent.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { url, dest, _ ->
                    val b = "AUDIO-$url".toByteArray()
                    dest.writeBytes(b)
                    b.size.toLong()
                },
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            cache.syncContent(
                content,
                parent,
                listOf(
                    EpisodeInfo("ep-active", "Active", "https://e.org/active.mp3", todayIso, 120.0),
                    EpisodeInfo("ep-done", "Done", "https://e.org/done.mp3", todayIso, 120.0),
                    EpisodeInfo("ep-fresh", "Fresh", "https://e.org/fresh.mp3", todayIso, 120.0),
                ),
            )
            val progId = core.listPrograms().activeProgramId!!
            core.recordPodcastPlayed(progId, parent.id, "ep-active", "Active", null, todayIso)
            core.recordPodcastPlayed(progId, parent.id, "ep-done", "Done", null, todayIso)

            // Disabled -> nothing swept
            assertEquals(0 to 0L, cache.sweepPlayedIfEnabled(exclude = null))

            core.setAutoDeletePlayedEpisodes(true)
            val (swept1, _) = cache.sweepPlayedIfEnabled(exclude = parent.id to "ep-active")
            assertEquals(1, swept1)
            assertNull(cache.resolveLocalFile(parent.id, "ep-done"))
            assertNotNull(cache.resolveLocalFile(parent.id, "ep-active"))
            assertNotNull(cache.resolveLocalFile(parent.id, "ep-fresh"))

            val (swept2, _) = cache.sweepPlayedIfEnabled(exclude = null)
            assertEquals(1, swept2)
            assertNull(cache.resolveLocalFile(parent.id, "ep-active"))
            assertNotNull(cache.resolveLocalFile(parent.id, "ep-fresh"))
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun coordinatorSkipsWarmAllDownloadsOnMeteredNetwork() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_metered_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 15u)
            val parent = core.createSource(
                SourceInput("Feed", SourceType.PODCAST, "http://127.0.0.1:1/feed.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            core.createSource(
                SourceInput("C", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, parent.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            var downloads = 0
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { _, dest, _ ->
                    downloads += 1
                    dest.writeBytes(byteArrayOf(1, 2, 3))
                    3L
                },
            )
            val coordinator = PodcastCacheCoordinator(
                context = null,
                core = core,
                fetcher = HttpFetcher(),
                cache = cache,
                scope = this,
                isMeteredNetwork = { true },
            )
            coordinator.warmAll()
            assertEquals(0, downloads)
            assertTrue(core.listCachedPodcastEpisodes().isEmpty())
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun syncContentPropagatesCancellationException() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_cancel_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 16u)
            val parent = core.createSource(
                SourceInput("Feed", SourceType.PODCAST, "https://e.org/f.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val content = core.createSource(
                SourceInput("C", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, parent.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            var attempts = 0
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { _, _, _ ->
                    attempts += 1
                    throw CancellationException("cancelled")
                },
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            var cancelled = false
            try {
                cache.syncContent(
                    content,
                    parent,
                    listOf(
                        EpisodeInfo("ep-1", "E1", "https://e.org/1.mp3", todayIso, 60.0),
                        EpisodeInfo("ep-2", "E2", "https://e.org/2.mp3", todayIso, 60.0),
                    ),
                )
            } catch (_: CancellationException) {
                cancelled = true
            }
            assertTrue(cancelled)
            assertEquals(1, attempts)
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun coordinatorPendingAutoDeleteFlushDeletesCachedEpisode() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_flush_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 17u)
            val parent = core.createSource(
                SourceInput("Feed", SourceType.PODCAST, "https://e.org/f.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val content = core.createSource(
                SourceInput("C", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, parent.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { _, dest, _ ->
                    val bytes = "AUDIO-DATA".toByteArray()
                    dest.writeBytes(bytes)
                    bytes.size.toLong()
                },
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            val ep = EpisodeInfo("ep-flush", "Flush Ep", "https://e.org/flush.mp3", todayIso, 120.0)
            cache.syncContent(content, parent, listOf(ep))
            assertNotNull(cache.resolveLocalFile(parent.id, ep.guid))

            core.setAutoDeletePlayedEpisodes(true)
            val coordinator = PodcastCacheCoordinator(
                context = null,
                core = core,
                fetcher = HttpFetcher(),
                cache = cache,
                scope = this,
            )
            coordinator.markPendingAutoDelete(content, ep)
            coordinator.markPendingAutoDelete(content, ep)
            coordinator.flushPendingAutoDeletes()
            assertNull(cache.resolveLocalFile(parent.id, ep.guid))
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun deleteSourceWithCacheRemovesFilesAndPreservesOnInUseError() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_srcdel_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 18u)
            val parent = core.createSource(
                SourceInput("Feed", SourceType.PODCAST, "https://e.org/f.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { _, dest, _ ->
                    val b = "AUDIO-DATA".toByteArray()
                    dest.writeBytes(b)
                    b.size.toLong()
                },
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            val ep = EpisodeInfo("ep-src", "Ep", "https://e.org/s.mp3", todayIso, 120.0)
            val content = core.createSource(
                SourceInput("C", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, parent.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            cache.syncContent(content, parent, listOf(ep))
            val cachedFile = cache.resolveLocalFile(parent.id, ep.guid)!!
            assertTrue(cachedFile.exists())

            val prog = core.createProgram(ProgramCreateInput("UsesFeed", listOf(parent.id), 0))
            var blocked = false
            try {
                cache.deleteSourceWithCache(parent.id)
            } catch (_: CoreException.InUse) {
                blocked = true
            }
            assertTrue(blocked)
            assertTrue(cachedFile.exists())
            assertNotNull(core.getCachedPodcastEpisode(parent.id, ep.guid))

            core.deleteProgram(prog.id)
            assertEquals(0, cache.deleteSourceWithCache(content.id))
            val removed = cache.deleteSourceWithCache(parent.id)
            assertEquals(1, removed)
            assertFalse(cachedFile.exists())
            assertTrue(core.listCachedPodcastEpisodes().isEmpty())
        } finally {
            tmpDir.deleteRecursively()
        }
    }

    @Test
    fun concurrentDeleteSelectedWaitsForActiveSyncLock() = runBlocking {
        val tmpDir = File.createTempFile("podcast_cache_mutex_", "")
        tmpDir.delete()
        tmpDir.mkdirs()
        try {
            val core = RadioCore.open(File(tmpDir, "radio.db").absolutePath, 19u)
            val parent = core.createSource(
                SourceInput("Feed", SourceType.PODCAST, "https://e.org/f.rss", null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null),
            )
            val content = core.createSource(
                SourceInput("C", SourceType.PODCAST, null, null,
                    PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, parent.id,
                    ContentConfig(null, PodcastContentMode.FILTER, emptyList(), emptyList(),
                        emptyList(), emptyList(), precacheEpisodes = true)),
            )
            val started = CompletableDeferred<Unit>()
            val gate = CompletableDeferred<Unit>()
            val cache = PodcastEpisodeCache(
                cacheDir = File(tmpDir, "cache"),
                core = core,
                downloader = { _, dest, _ ->
                    started.complete(Unit)
                    gate.await()
                    val b = "LOCKED-AUDIO".toByteArray()
                    dest.writeBytes(b)
                    b.size.toLong()
                },
            )
            val todayIso = ZonedDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            val ep = EpisodeInfo("ep-lock", "Ep", "https://e.org/l.mp3", todayIso, 120.0)
            val syncDeferred = async { cache.syncContent(content, parent, listOf(ep)) }
            started.await()
            val delDeferred = async {
                cache.deleteSelected(listOf(PodcastCacheKey(parent.id, ep.guid)))
            }
            delay(25)
            assertFalse(delDeferred.isCompleted)
            gate.complete(Unit)
            val syncRes = syncDeferred.await()
            val (delCount, freed) = delDeferred.await()
            assertEquals(1, syncRes.downloadedCount)
            assertEquals(1, delCount)
            assertTrue(freed > 0L)
            assertTrue(core.listCachedPodcastEpisodes().isEmpty())
            assertTrue((File(tmpDir, "cache").listFiles() ?: emptyArray()).isEmpty())
        } finally {
            tmpDir.deleteRecursively()
        }
    }
}
