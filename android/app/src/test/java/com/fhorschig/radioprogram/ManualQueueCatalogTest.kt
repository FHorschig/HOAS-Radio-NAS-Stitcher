package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.playback.MAX_MANUAL_QUEUE
import com.fhorschig.radioprogram.playback.ManualQueueCatalog
import com.fhorschig.radioprogram.playback.QueueCatalogFilter
import com.fhorschig.radioprogram.playback.QueueCatalogItem
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.CoreException
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.ManualQueueInput
import uniffi.radio_core.RadioCore
import uniffi.radio_core.SourceType
import java.io.File

class ManualQueueCatalogTest {
    @Test
    fun filterCatalogMatchesQueryAndTypeAcrossSources() {
        val items = listOf(
            QueueCatalogItem(
                sourceId = "nas",
                sourceName = "NAS Music",
                sourceType = SourceType.FILE,
                title = "Une vie a t'aimer",
                subtitle = "OST/Une vie a t'aimer.mp3",
                filePath = "OST/Une vie a t'aimer.mp3",
            ),
            QueueCatalogItem(
                sourceId = "pod",
                sourceName = "0630 News",
                sourceType = SourceType.PODCAST,
                title = "Morning Update",
                subtitle = "0630 News",
                episode = EpisodeInfo("g1", "Morning Update", "https://example.com/1.mp3", null, 300.0),
            ),
        )
        assertEquals(2, ManualQueueCatalog.filterCatalog(items, "").size)
        assertEquals(1, ManualQueueCatalog.filterCatalog(items, "samurai".take(0), QueueCatalogFilter.MUSIC).size)
        assertEquals(1, ManualQueueCatalog.filterCatalog(items, "morning", QueueCatalogFilter.ALL).size)
        assertEquals(0, ManualQueueCatalog.filterCatalog(items, "morning", QueueCatalogFilter.MUSIC).size)
        assertEquals(1, ManualQueueCatalog.filterCatalog(items, "0630", QueueCatalogFilter.PODCAST).size)
        assertEquals("song", ManualQueueCatalog.fileStem("Rock/song.mp3"))
    }

    @Test
    fun radioCoreManualQueueRespectsCapFifoReshuffleAndRemoval() {
        val db = File.createTempFile("radio_manual_", ".db")
        try {
            val core = RadioCore.open(db.absolutePath, 7u)
            val ids = mutableListOf<String>()
            for (i in 1..MAX_MANUAL_QUEUE) {
                val entry = core.enqueueManualItem(
                    ManualQueueInput(
                        sourceId = "nas_default",
                        filePath = "track_$i.mp3",
                        episode = null,
                        durationSec = 180.0,
                    )
                )
                ids.add(entry.id)
            }
            assertEquals(MAX_MANUAL_QUEUE, core.listManualQueue().size)

            var fullRejected = false
            try {
                core.enqueueManualItem(
                    ManualQueueInput("nas_default", "track_6.mp3", null, 180.0)
                )
            } catch (_: CoreException.Conflict) {
                fullRejected = true
            }
            assertTrue("6th manual item must be rejected", fullRejected)

            // Reshuffle must keep all manual entries intact
            core.reshuffleUpcoming(null, null, null)
            assertEquals(MAX_MANUAL_QUEUE, core.listManualQueue().size)

            // Removing one entry preserves the others in exact order
            assertTrue(core.removeManualItem(ids[1]))
            assertEquals(listOf("track_1.mp3", "track_3.mp3", "track_4.mp3", "track_5.mp3"),
                core.listManualQueue().mapNotNull { it.filePath })

            // Active manual item blocks schedule switch
            assertFalse(
                core.needsScheduleSwitch(
                    programId = "standardprogramm",
                    activeSlotId = null,
                    activeWindowStart = null,
                    activeSourceId = "nas_default",
                    activeIsManual = true,
                    nowIso = "2026-04-06T08:00:00+02:00",
                )
            )

            // Resolving pops only the front entry
            val first = core.resolveNextItem(
                nowIso = "2026-04-06T08:00:00+02:00",
                filesBySource = mapOf("nas_default" to listOf("bg.mp3", "track_1.mp3")),
                episodesBySource = emptyMap(),
                durations = mapOf("track_1.mp3" to 180.0, "bg.mp3" to 200.0),
                sourceErrors = emptyMap(),
            ).item!!
            assertTrue(first.isManual)
            assertEquals("track_1.mp3", first.filePath)
            assertEquals(3, core.listManualQueue().size)
        } finally {
            db.delete()
        }
    }
}
