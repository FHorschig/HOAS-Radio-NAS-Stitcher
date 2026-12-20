package com.fhorschig.radioprogram

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import uniffi.radio_core.ContentConfig
import uniffi.radio_core.CoreException
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.FileMetadataRow
import uniffi.radio_core.PodcastAgeFilter
import uniffi.radio_core.PodcastContentMode
import uniffi.radio_core.PodcastFillMode
import uniffi.radio_core.PodcastOrder
import uniffi.radio_core.ProgramCreateInput
import uniffi.radio_core.ProgramSlotInput
import uniffi.radio_core.ProgramUpdateInput
import uniffi.radio_core.RadioCore
import uniffi.radio_core.RadioTimeWindow
import uniffi.radio_core.SelectionMode
import uniffi.radio_core.SourceInput
import uniffi.radio_core.SourceType
import uniffi.radio_core.filterMusicFiles
import uniffi.radio_core.matchingSlots
import java.io.File

class RadioCoreEngineTest {
    @Test
    fun fullCrudVotingMetadataAndUpcomingQueueFlow() {
        val dbFile = File.createTempFile("radio_engine_test_", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 7u)

            // Source CRUD + InUse guard
            val createdSrc = core.createSource(
                SourceInput(
                    name = "Test Folder",
                    sourceType = SourceType.FILE,
                    url = null,
                    path = "content://tree/music",
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = null,
                    contentConfig = null,
                )
            )
            assertEquals("Test Folder", createdSrc.name)

            try {
                core.deleteSource("nas_default")
                fail("Expected CoreException.InUse")
            } catch (_: CoreException.InUse) {
                // Expected
            }

            // Program create, update with slot, activate, and delete
            val prog = core.createProgram(
                ProgramCreateInput(
                    name = "Workday",
                    sourceIds = listOf(createdSrc.id, "br3_live"),
                    crossfadeMs = 600,
                )
            )
            val updated = core.updateProgram(
                prog.id,
                ProgramUpdateInput(
                    name = "Workday v2",
                    sourceIds = listOf(createdSrc.id, "br3_live"),
                    crossfadeMs = 600,
                    slots = listOf(
                        ProgramSlotInput(
                            id = "morning-pod",
                            name = "0630 News",
                            enabled = true,
                            selectionMode = SelectionMode.QUEUE,
                            startMinute = 480,
                            endMinute = 495,
                            repeatHourly = false,
                            repeatUntilMinute = null,
                            weekdays = listOf(0, 1, 2, 3, 4),
                            softEnd = true,
                            sourceFillModes = emptyMap(),
                            sortOrder = 0,
                            sourceIds = listOf("ard_0630"),
                        )
                    ),
                ),
            )
            assertEquals(1, updated.slots.size)
            core.setActiveProgramId(prog.id)

            // File metadata cache + song voting
            core.upsertFileMetadataMany(
                listOf(
                    FileMetadataRow("a.mp3", 10L, 1000L, 180.0),
                    FileMetadataRow("b.mp3", 10L, 1000L, 200.0),
                )
            )
            val meta = core.getFileMetadataMany(listOf("a.mp3", "b.mp3"))
            assertEquals(180.0, meta["a.mp3"]!!.durationSec!!, 0.01)

            core.upsertVote("a.mp3", createdSrc.id, 1)
            assertEquals(1, core.getVote("a.mp3"))
            core.upsertVote("a.mp3", createdSrc.id, -1)
            assertEquals(-1, core.getVote("a.mp3"))

            // Upcoming projection, move, remove, skip & restore slot
            val files = listOf("a.mp3", "b.mp3", "c.mp3")
            val ep = EpisodeInfo(
                guid = "ep-today",
                title = "0630 Morning",
                url = "https://cdn.example.com/ep.mp3",
                publishedAt = "2026-04-06T06:30:00+02:00",
                durationSec = 600.0,
            )
            val proj = core.projectUpcomingItems(
                nowIso = "2026-04-06T07:50:00+02:00",
                limit = 10u,
                filesBySource = mapOf(createdSrc.id to files),
                episodesBySource = mapOf("ard_0630" to listOf(ep)),
                durations = mapOf("a.mp3" to 180.0, "b.mp3" to 200.0, "c.mp3" to 210.0),
                active = null,
            )
            assertTrue(proj.items.size >= 5)
            val podEntry = proj.items.firstOrNull { it.slotId == "morning-pod" }
            assertNotNull(podEntry)

            val firstTrack = proj.items[0].filePath!!
            val secondTrack = proj.items[1].filePath!!
            assertTrue(core.moveUpcoming(createdSrc.id, files, secondTrack, 1u, 0u))
            val dec = core.resolveNextItem(
                nowIso = "2026-04-06T07:50:00+02:00",
                filesBySource = mapOf(createdSrc.id to files),
                episodesBySource = mapOf("ard_0630" to listOf(ep)),
                durations = mapOf("a.mp3" to 180.0, "b.mp3" to 200.0, "c.mp3" to 210.0),
                sourceErrors = emptyMap(),
            )
            assertEquals(secondTrack, dec.item!!.filePath)
            assertFalse(firstTrack == dec.item!!.filePath)

            core.skipFutureSlot("morning-pod", podEntry!!.slotWindowStart!!)
            assertEquals(1, core.countFutureSkipped("2026-04-06T07:50:00+02:00"))
            assertEquals(1, core.restoreSkippedSlots("2026-04-06T07:50:00+02:00"))

            assertTrue(core.deleteProgram(prog.id))
            core.deleteSource(createdSrc.id)
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun podcastProgressPersistsAndResumesUnlessSkipped() {
        val dbFile = File.createTempFile("radio_pod_progress_", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 11u)
            core.updateProgram(
                "standardprogramm",
                ProgramUpdateInput(
                    name = "Standardprogramm",
                    sourceIds = listOf("ard_0630", "br3_live"),
                    crossfadeMs = 500,
                    slots = emptyList(),
                ),
            )
            val ep = EpisodeInfo(
                guid = "ep-resume-1",
                title = "0630 Episode",
                url = "https://cdn.example.com/0630.mp3",
                publishedAt = "2026-04-06T06:30:00+02:00",
                durationSec = 600.0,
            )

            // Fresh episode starts at 0.0
            val first = core.resolveNextItem(
                nowIso = "2026-04-06T08:00:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf("ard_0630" to listOf(ep)),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertEquals(0.0, first.resumePositionSec, 0.01)

            // Persist mid-episode progress -> next resolve resumes at saved timestamp
            core.upsertPodcastProgress("standardprogramm", "ard_0630", ep.guid, 215.5, 600.0)
            assertEquals(215.5, core.getPodcastProgress("standardprogramm", "ard_0630", ep.guid)!!, 0.01)
            val resumed = core.resolveNextItem(
                nowIso = "2026-04-06T08:10:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf("ard_0630" to listOf(ep)),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertEquals(215.5, resumed.resumePositionSec, 0.01)

            // Skip / mark played -> clears progress and advances to fallback
            core.recordPodcastPlayed("standardprogramm", "ard_0630", ep.guid, ep.title, ep.url, ep.publishedAt)
            assertEquals(null, core.getPodcastProgress("standardprogramm", "ard_0630", ep.guid))
            val afterSkip = core.resolveNextItem(
                nowIso = "2026-04-06T08:15:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf("ard_0630" to listOf(ep)),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertTrue(afterSkip.onFallback)

            // Fallback recovery probe returns null while primary podcast stays empty
            val stillEmpty = core.resolvePrimaryRecovery(
                nowIso = "2026-04-06T08:17:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf("ard_0630" to listOf(ep)),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            )
            assertEquals(null, stillEmpty.item)
            assertEquals("no_eligible_episodes", stillEmpty.statusNoteCode)

            // Once a new episode arrives, recovery returns it with onFallback = false
            val newEp = EpisodeInfo(
                guid = "ep-resume-2",
                title = "0630 Follow-up",
                url = "https://cdn.example.com/0630-2.mp3",
                publishedAt = "2026-04-06T08:16:00+02:00",
                durationSec = 420.0,
            )
            val recovered = core.resolvePrimaryRecovery(
                nowIso = "2026-04-06T08:18:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf("ard_0630" to listOf(ep, newEp)),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertFalse(recovered.onFallback)
            assertEquals("ard_0630", recovered.source.id)
            assertEquals("https://cdn.example.com/0630-2.mp3", recovered.mediaTarget)
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun newlyAddedFilesEnterUpcomingQueueAfterRescan() {
        val dbFile = File.createTempFile("radio_rescan_queue_", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 21u)
            val initial = (1..10).map { "song_$it.mp3" }
            val before = core.projectUpcomingItems(
                nowIso = "2026-04-06T08:00:00+02:00",
                limit = 10u,
                filesBySource = mapOf("nas_default" to initial),
                episodesBySource = emptyMap(),
                durations = emptyMap(),
                active = null,
            )
            assertFalse(before.items.any { it.filePath == "new_addition.mp3" })

            val expanded = initial + "new_addition.mp3"
            val after = core.projectUpcomingItems(
                nowIso = "2026-04-06T08:00:00+02:00",
                limit = 21u,
                filesBySource = mapOf("nas_default" to expanded),
                episodesBySource = emptyMap(),
                durations = emptyMap(),
                active = null,
            )
            assertTrue(after.items.any { it.filePath == "new_addition.mp3" })
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun exportAndImportConfigJsonDeduplicatesAndSkipsLocalFolders() {
        val dbFileA = File.createTempFile("radio_export_a_", ".db")
        val dbFileB = File.createTempFile("radio_import_b_", ".db")
        try {
            val coreA = RadioCore.open(dbFileA.absolutePath, 3u)
            val coreB = RadioCore.open(dbFileB.absolutePath, 4u)

            val localSrc = coreA.createSource(
                SourceInput(
                    name = "Phone Folder",
                    sourceType = SourceType.FILE,
                    url = null,
                    path = "content://com.android.externalstorage/tree/primary%3AMusic",
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = null,
                    contentConfig = null,
                )
            )
            val radioSrc = coreA.createSource(
                SourceInput(
                    name = "Chill Radio",
                    sourceType = SourceType.RADIO,
                    url = "https://Chill.Example.com/stream/",
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = null,
                    contentConfig = null,
                )
            )
            val contentSrc = coreA.createSource(
                SourceInput(
                    name = "Phone Jazz",
                    sourceType = SourceType.FILE,
                    url = null,
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = localSrc.id,
                    contentConfig = ContentConfig(
                        radioWindow = null,
                        podcastMode = null,
                        episodeGuids = emptyList(),
                        selectedDirs = listOf("Jazz"),
                        selectedFiles = emptyList(),
                        excludedFiles = emptyList(),
                        precacheEpisodes = false,
                    ),
                )
            )
            val createdEvening = coreA.createProgram(
                ProgramCreateInput(
                    name = "Evening",
                    sourceIds = listOf(localSrc.id, radioSrc.id, "br3_live"),
                    crossfadeMs = 600,
                )
            )
            coreA.updateProgram(
                createdEvening.id,
                ProgramUpdateInput(
                    name = "Evening",
                    sourceIds = listOf(localSrc.id, radioSrc.id, "br3_live"),
                    crossfadeMs = 600,
                    slots = listOf(
                        ProgramSlotInput(
                            id = null,
                            name = "Jazz Early",
                            enabled = true,
                            selectionMode = SelectionMode.QUEUE,
                            startMinute = 360,
                            endMinute = 420,
                            repeatHourly = false,
                            repeatUntilMinute = null,
                            weekdays = listOf(0, 1, 2, 3, 4),
                            softEnd = true,
                            sourceFillModes = emptyMap(),
                            sortOrder = 0,
                            sourceIds = listOf(contentSrc.id),
                        ),
                        ProgramSlotInput(
                            id = null,
                            name = "Jazz Late",
                            enabled = true,
                            selectionMode = SelectionMode.QUEUE,
                            startMinute = 1080,
                            endMinute = 1140,
                            repeatHourly = false,
                            repeatUntilMinute = null,
                            weekdays = listOf(0, 1, 2, 3, 4),
                            softEnd = true,
                            sourceFillModes = emptyMap(),
                            sortOrder = 1,
                            sourceIds = listOf(contentSrc.id),
                        ),
                    ),
                ),
            )

            val json = coreA.exportConfigJson(null)
            assertFalse(json.contains("content://com.android.externalstorage"))
            assertTrue(json.contains("Chill Radio"))
            assertTrue(json.contains("Phone Folder"))
            assertTrue(json.contains("Phone Jazz"))
            assertTrue(json.contains("Jazz Early"))
            assertTrue(json.contains("Jazz Late"))

            val first = coreB.importConfigJson(json)
            assertEquals(2u, first.sourcesCreated)
            assertEquals(1u, first.contentsCreated)
            assertEquals(1u, first.programsCreated)
            assertEquals(1u, first.programsUpdated)
            assertEquals(0u, first.slotsSkipped)

            val importedPhone = coreB.listRootSources().first { it.name == "Phone Folder" }
            val eveningSummary = coreB.listPrograms().programs.first { it.name == "Evening" }
            assertEquals(3, eveningSummary.sourceIds.size)
            assertEquals(importedPhone.id, eveningSummary.sourceIds[0])
            assertEquals("br3_live", eveningSummary.sourceIds[2])
            val eveningDetail = coreB.getProgram(eveningSummary.id)
            assertEquals(listOf("Jazz Early", "Jazz Late"), eveningDetail.slots.map { it.name })

            val second = coreB.importConfigJson(json)
            assertEquals(0u, second.sourcesCreated)
            assertTrue(second.sourcesDeduplicated >= 2u)
            assertEquals(0u, second.contentsCreated)
            assertEquals(1u, second.contentsDeduplicated)
            assertEquals(0u, second.programsCreated)
            assertEquals(2u, second.programsUpdated)
        } finally {
            dbFileA.delete()
            dbFileB.delete()
        }
    }

    @Test
    fun threeSourceFallbackCascadeWorksViaUniffi() {
        val dbFile = File.createTempFile("radio_cascade_3_", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 5u)
            core.updateProgram(
                "standardprogramm",
                ProgramUpdateInput(
                    name = "Standardprogramm",
                    sourceIds = listOf("nas_default", "antenne_bayern", "br3_live"),
                    crossfadeMs = 500,
                    slots = emptyList(),
                ),
            )
            val files = mapOf("nas_default" to listOf("song.mp3"))

            core.markSourceFailed("nas_default")
            val firstFb = core.resolveNextItem(
                nowIso = "2026-04-06T08:00:00+02:00",
                filesBySource = files,
                episodesBySource = emptyMap(),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertEquals("antenne_bayern", firstFb.source.id)
            assertTrue(firstFb.onFallback)

            core.markSourceFailed("antenne_bayern")
            val secondFb = core.resolveNextItem(
                nowIso = "2026-04-06T08:01:00+02:00",
                filesBySource = files,
                episodesBySource = emptyMap(),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertEquals("br3_live", secondFb.source.id)
            assertTrue(secondFb.onFallback)
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun contentRadioWindowPodcastEpisodesMusicPlaylistAndExportV2WorkViaUniffi() {
        val dbFileA = File.createTempFile("radio_content_a_", ".db")
        val dbFileB = File.createTempFile("radio_content_b_", ".db")
        try {
            val coreA = RadioCore.open(dbFileA.absolutePath, 9u)
            val coreB = RadioCore.open(dbFileB.absolutePath, 10u)

            val newsContent = coreA.createSource(
                SourceInput(
                    name = "Bayern 3 Nachrichten",
                    sourceType = SourceType.RADIO,
                    url = null,
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = "br3_live",
                    contentConfig = ContentConfig(
                        radioWindow = RadioTimeWindow(
                            startMinute = 420,
                            endMinute = 430,
                            repeatHourly = true,
                            repeatUntilMinute = 1140,
                            weekdays = listOf(0, 1, 2, 3, 4, 5, 6),
                        ),
                        podcastMode = null,
                        episodeGuids = emptyList(),
                        selectedDirs = emptyList(),
                        selectedFiles = emptyList(),
                        excludedFiles = emptyList(),
                        precacheEpisodes = false,
                    ),
                )
            )
            assertEquals("br3_live", newsContent.parentSourceId)
            assertNotNull(newsContent.url)

            val podContent = coreA.createSource(
                SourceInput(
                    name = "Picked Episodes",
                    sourceType = SourceType.PODCAST,
                    url = null,
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = "ard_0630",
                    contentConfig = ContentConfig(
                        radioWindow = null,
                        podcastMode = PodcastContentMode.EPISODES,
                        episodeGuids = listOf("ep-2"),
                        selectedDirs = emptyList(),
                        selectedFiles = emptyList(),
                        excludedFiles = emptyList(),
                        precacheEpisodes = false,
                    ),
                )
            )

            val musicCfg = ContentConfig(
                radioWindow = null,
                podcastMode = null,
                episodeGuids = emptyList(),
                selectedDirs = listOf("rock"),
                selectedFiles = listOf("jazz/solo.opus"),
                excludedFiles = listOf("rock/skip.mp3"),
                precacheEpisodes = false,
            )
            assertEquals(
                listOf("rock/keep.mp3", "jazz/solo.opus"),
                filterMusicFiles(
                    listOf("rock/keep.mp3", "rock/skip.mp3", "jazz/solo.opus", "pop/other.mp3"),
                    musicCfg,
                ),
            )

            coreA.updateProgram(
                "standardprogramm",
                ProgramUpdateInput(
                    name = "Standardprogramm",
                    sourceIds = listOf(newsContent.id, podContent.id, "antenne_bayern"),
                    crossfadeMs = 500,
                    slots = emptyList(),
                ),
            )

            val eps = listOf(
                EpisodeInfo("ep-1", "Ep 1", "https://cdn.example.com/1.mp3", "2026-04-06T07:00:00+02:00", 300.0),
                EpisodeInfo("ep-2", "Ep 2", "https://cdn.example.com/2.mp3", "2026-04-06T06:00:00+02:00", 300.0),
            )

            // Inside 08:05 window -> Bayern 3 Nachrichten plays
            val inside = coreA.resolveNextItem(
                nowIso = "2026-04-06T08:05:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf(podContent.id to eps),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertEquals(newsContent.id, inside.source.id)
            assertFalse(inside.onFallback)

            // Outside window (08:15) -> needsScheduleSwitch = true and falls through to Picked Episodes (ep-2 only)
            assertTrue(
                coreA.needsScheduleSwitch(
                    "standardprogramm",
                    null,
                    null,
                    newsContent.id,
                    false,
                    "2026-04-06T08:15:00+02:00",
                )
            )
            val outside = coreA.resolveNextItem(
                nowIso = "2026-04-06T08:15:00+02:00",
                filesBySource = emptyMap(),
                episodesBySource = mapOf(podContent.id to eps),
                durations = emptyMap(),
                sourceErrors = emptyMap(),
            ).item!!
            assertEquals(podContent.id, outside.source.id)
            assertEquals("ep-2", outside.episode!!.guid)

            // Export v2 -> Import into fresh DB deduplicates Content cleanly
            val exported = coreA.exportConfigJson(null)
            assertTrue(exported.contains("\"schema_version\": 2"))
            val imp1 = coreB.importConfigJson(exported)
            assertEquals(2u, imp1.contentsCreated)
            assertEquals(0u, imp1.contentsDeduplicated)
            val imp2 = coreB.importConfigJson(exported)
            assertEquals(0u, imp2.contentsCreated)
            assertEquals(2u, imp2.contentsDeduplicated)
            assertEquals(2, coreB.listContents(null).size)
        } finally {
            dbFileA.delete()
            dbFileB.delete()
        }
    }

    @Test
    fun fadeSettingsPersistValidateAndRoundTripConfigJson() {
        val dbFileA = File.createTempFile("radio-core-fade-a", ".db")
        val dbFileB = File.createTempFile("radio-core-fade-b", ".db")
        try {
            val coreA = RadioCore.open(dbFileA.absolutePath, 1u)
            val coreB = RadioCore.open(dbFileB.absolutePath, 2u)

            val def = coreA.getFadeSettings()
            assertEquals(500, def.crossfadeMs)
            assertEquals(500, def.sameSourceCrossfadeMs)

            val saved = coreA.setFadeSettings(
                uniffi.radio_core.FadeSettings(crossfadeMs = 1500, sameSourceCrossfadeMs = 200)
            )
            assertEquals(1500, saved.crossfadeMs)
            assertEquals(200, saved.sameSourceCrossfadeMs)
            assertEquals(saved, coreA.getFadeSettings())

            val bad = runCatching {
                coreA.setFadeSettings(
                    uniffi.radio_core.FadeSettings(crossfadeMs = -1, sameSourceCrossfadeMs = 500)
                )
            }
            assertTrue(bad.isFailure)

            val exported = coreA.exportConfigJson(null)
            coreB.importConfigJson(exported)
            assertEquals(saved, coreB.getFadeSettings())
        } finally {
            dbFileA.delete()
            dbFileB.delete()
        }
    }

    @Test
    fun scopedExportsV1FadeMigrationAndCrossfadeValidation() {
        val dbFileA = File.createTempFile("radio-core-scope-a", ".db")
        val dbFileB = File.createTempFile("radio-core-scope-b", ".db")
        val dbFileC = File.createTempFile("radio-core-scope-c", ".db")
        try {
            val coreA = RadioCore.open(dbFileA.absolutePath, 1u)
            val coreB = RadioCore.open(dbFileB.absolutePath, 2u)
            val coreC = RadioCore.open(dbFileC.absolutePath, 3u)

            // N5: per-program crossfadeMs rejects > 5000
            val overMax = runCatching {
                coreA.createProgram(ProgramCreateInput("InvalidFade", listOf("br3_live"), 5001))
            }
            assertTrue(overMax.isFailure)

            // L9: per-program export excludes unrelated sources & settings
            val extra = coreA.createSource(
                SourceInput(
                    name = "Unreferenced Extra Radio",
                    sourceType = SourceType.RADIO,
                    url = "https://extra.example/live.mp3",
                    path = null,
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = null,
                    contentConfig = null,
                )
            )
            val scopedProg = coreA.createProgram(
                ProgramCreateInput("Scoped Show", listOf("br3_live"), 1200)
            )
            val progJson = coreA.exportConfigJson(scopedProg.id)
            assertTrue(progJson.contains("Scoped Show"))
            assertFalse(progJson.contains(extra.name))
            assertFalse(progJson.contains("\"settings\""))

            // L9: sources-only export leaves recipient fade settings untouched
            val customFades = uniffi.radio_core.FadeSettings(crossfadeMs = 1200, sameSourceCrossfadeMs = 300)
            coreB.setFadeSettings(customFades)
            val srcJson = coreA.exportSourcesJson()
            assertTrue(srcJson.contains(extra.name))
            assertTrue(srcJson.contains("\"contents\": []"))
            assertTrue(srcJson.contains("\"programs\": []"))
            assertFalse(srcJson.contains("\"settings\""))
            val srcImp = coreB.importConfigJson(srcJson)
            assertEquals(1u, srcImp.sourcesCreated)
            assertEquals(0u, srcImp.programsCreated)
            assertEquals(customFades, coreB.getFadeSettings())

            // M4: v1 JSON import (without settings) seeds clamped <= 5000 fades; v2 keeps existing
            val v1Json = """
                {
                  "schema_version": 1,
                  "active_program_name": "Legacy V1",
                  "sources": [{"name": "V1 Radio", "type": "radio", "url": "https://v1.example/stream"}],
                  "programs": [{"name": "Legacy V1", "default_source_name": "V1 Radio", "crossfade_ms": 7000, "slots": []}]
                }
            """.trimIndent()
            coreC.importConfigJson(v1Json)
            assertEquals(
                uniffi.radio_core.FadeSettings(crossfadeMs = 5000, sameSourceCrossfadeMs = 5000),
                coreC.getFadeSettings(),
            )
        } finally {
            dbFileA.delete()
            dbFileB.delete()
            dbFileC.delete()
        }
    }

    @Test
    fun globalHotnessWeightedShuffleAndLiveMutation() {
        val dbFile = File.createTempFile("radio_votes_hot_", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 42u)
            val src = core.createSource(
                SourceInput(
                    name = "MixSrc",
                    sourceType = SourceType.FILE,
                    url = null,
                    path = "mix",
                    podcastOrder = PodcastOrder.NEWEST_FIRST,
                    podcastAgeFilter = PodcastAgeFilter.ALL,
                    parentSourceId = null,
                    contentConfig = null,
                )
            )
            val prog = core.createProgram(
                ProgramCreateInput("MixProg", listOf(src.id), 500)
            )
            core.setActiveProgramId(prog.id)

            // Repeated likes stack hotness up to cap 4.0 and increment likeCount
            val t0 = "2026-12-01T12:00:00+00:00"
            val t7 = "2026-12-08T12:00:00+00:00"
            val t90 = "2027-03-01T12:00:00+00:00"
            var st = core.upsertVoteAt("s0.mp3", src.id, 1, t0)
            assertEquals(1, st.vote)
            assertEquals(1, st.likeCount)
            assertEquals(1.0, st.hotness, 1e-6)
            assertEquals(2.0, st.effectiveWeight, 1e-6)
            repeat(5) {
                st = core.upsertVoteAt("s0.mp3", src.id, 1, t0)
            }
            assertEquals(6, st.likeCount)
            assertEquals(4.0, st.hotness, 1e-6)
            assertEquals(4.25, st.effectiveWeight, 1e-6)

            // 7-day half-life decay halves hotness and converges toward 1.25x floor
            val after7 = core.getVoteStateAt("s0.mp3", t7)
            assertEquals(2.0, after7.effectiveHotness, 1e-4)
            assertEquals(2.75, after7.effectiveWeight, 1e-4)
            val after90 = core.getVoteStateAt("s0.mp3", t90)
            assertTrue(after90.effectiveHotness < 0.01)
            assertTrue(after90.effectiveWeight >= 1.25)
            assertTrue(after90.effectiveWeight < 1.26)

            // Dislike resets hotness/likeCount, does not decay, and votes survive program deletion
            val dis = core.upsertVoteAt("s7.mp3", src.id, -1, t0)
            assertEquals(-1, dis.vote)
            assertEquals(0, dis.likeCount)
            assertEquals(0.0, dis.hotness, 1e-6)
            assertEquals(0.0, core.getVoteStateAt("s7.mp3", t90).effectiveHotness, 1e-6)
            assertTrue(core.deleteProgram(prog.id))
            assertEquals(1, core.getVote("s0.mp3"))
            assertEquals(-1, core.getVote("s7.mp3"))

            // Weighted shuffle: boosted frequency, zero consecutive repeats, disliked at exhaustion
            val files = (0 until 8).map { "s$it.mp3" }
            val picker = core.picker()
            val picked = (0 until 120).map {
                picker.pickNextAt("p1", src.id, files, t0)!!
            }
            for (i in 0 until picked.size - 1) {
                assertTrue("adjacent repeat at $i", picked[i] != picked[i + 1])
            }
            val neutralAvg = (1..6).sumOf { idx -> picked.count { it == "s$idx.mp3" } } / 6.0
            assertTrue(picked.count { it == "s0.mp3" } > neutralAvg * 2.0)
            assertTrue(picked.count { it == "s7.mp3" } < 20)

            // Live upsertVote mutates active queue: strips disliked, boosts liked after top-3
            val qFiles = (0 until 10).map { "q$it.mp3" }
            val before = picker.peekAt("p2", src.id, qFiles, 30u, t0)
            val disTarget = before[5]
            core.upsertVoteAt(disTarget, src.id, -1, t0)
            val afterDis = picker.peekAt("p2", src.id, qFiles, 30u, t0)
            assertFalse(afterDis.contains(disTarget))

            val likeTarget = afterDis[8]
            core.upsertVoteAt(likeTarget, src.id, 1, t0)
            val afterLike = picker.peekAt("p2", src.id, qFiles, 30u, t0)
            assertEquals(afterDis.take(3), afterLike.take(3))
            assertTrue(afterLike.count { it == likeTarget } > afterDis.count { it == likeTarget })
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun hourlySlotRepeatUntilPersistsAndStopsAfterCutoff() {
        val dbFile = File.createTempFile("radiocore-until-", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 7u)
            val updated = core.updateProgram(
                "standardprogramm",
                ProgramUpdateInput(
                    name = "Standardprogramm",
                    sourceIds = listOf("br3_live"),
                    crossfadeMs = 500,
                    slots = listOf(
                        ProgramSlotInput(
                            id = null,
                            name = "Hourly Crossing",
                            enabled = true,
                            selectionMode = SelectionMode.QUEUE,
                            startMinute = 7 * 60 + 55,
                            endMinute = 8 * 60 + 5,
                            repeatHourly = true,
                            repeatUntilMinute = 10 * 60 + 55,
                            weekdays = listOf(0),
                            softEnd = true,
                            sourceFillModes = emptyMap(),
                            sortOrder = 0,
                            sourceIds = listOf("br3_live"),
                        )
                    ),
                ),
            )
            assertEquals(10 * 60 + 55, updated.slots[0].repeatUntilMinute)
            assertEquals(1, matchingSlots(updated.slots, "2026-03-02T11:02:00+01:00").size)
            assertTrue(matchingSlots(updated.slots, "2026-03-02T11:05:00+01:00").isEmpty())
            assertTrue(matchingSlots(updated.slots, "2026-03-02T11:58:00+01:00").isEmpty())
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun chainedPodcastsMusicAndSoftEndOverrunInCore() {
        val dbFile = kotlin.io.path.createTempFile("radio_chain_", ".db").toFile()
        try {
            val core = RadioCore.open(dbFile.absolutePath, 11u)
            val news = core.createSource(
                SourceInput("Short News", SourceType.PODCAST, "https://ex/n.xml", null, PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null)
            )
            val sketch = core.createSource(
                SourceInput("Sketch", SourceType.PODCAST, "https://ex/k.xml", null, PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null)
            )
            val music = core.createSource(
                SourceInput("Music", SourceType.FILE, null, "/music", PodcastOrder.NEWEST_FIRST, PodcastAgeFilter.ALL, null, null)
            )
            val prog = core.updateProgram(
                "standardprogramm",
                ProgramUpdateInput(
                    name = "Standardprogramm",
                    sourceIds = listOf("br3_live"),
                    crossfadeMs = 500,
                    slots = listOf(
                        ProgramSlotInput(
                            id = "slot15",
                            name = "Morning 15",
                            enabled = true,
                            selectionMode = SelectionMode.QUEUE,
                            startMinute = 8 * 60,
                            endMinute = 8 * 60 + 15,
                            repeatHourly = false,
                            repeatUntilMinute = null,
                            weekdays = listOf(0),
                            softEnd = true,
                            sourceFillModes = mapOf(
                                news.id to PodcastFillMode.NEXT_SOURCE,
                                sketch.id to PodcastFillMode.NEXT_SOURCE,
                            ),
                            sortOrder = 0,
                            sourceIds = listOf(news.id, sketch.id, music.id),
                        )
                    ),
                ),
            )
            core.setActiveProgramId(prog.id)
            val files = mapOf(music.id to listOf("m1.mp3", "m2.mp3", "m3.mp3", "m4.mp3"))
            val eps = mapOf(
                news.id to listOf(EpisodeInfo("n1", "News Ep", "https://ex/n1", "2026-03-02T07:50:00+01:00", 120.0)),
                sketch.id to listOf(EpisodeInfo("k1", "Sketch Ep", "https://ex/k1", "2026-03-02T07:50:00+01:00", 300.0)),
            )
            val durs = mapOf("m1.mp3" to 180.0, "m2.mp3" to 180.0, "m3.mp3" to 180.0, "m4.mp3" to 180.0)
            val proj = core.projectUpcomingItems("2026-03-02T08:00:00+01:00", 6u, files, eps, durs, null)
            assertEquals(
                listOf(news.id, sketch.id, music.id, music.id, music.id, "br3_live"),
                proj.items.map { it.sourceId },
            )
            assertTrue(proj.items.last().startsAt.startsWith("2026-03-02T08:16:00"))
        } finally {
            dbFile.delete()
        }
    }
}
