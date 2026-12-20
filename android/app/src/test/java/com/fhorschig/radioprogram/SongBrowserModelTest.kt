package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.ui.SongBrowserEntry
import com.fhorschig.radioprogram.ui.SongRatingFilter
import com.fhorschig.radioprogram.ui.SongTreeSort
import com.fhorschig.radioprogram.ui.VisibleSongRow
import com.fhorschig.radioprogram.ui.applyVotesToEntries
import com.fhorschig.radioprogram.ui.buildSongBrowserTree
import com.fhorschig.radioprogram.ui.collectFolderSongPaths
import com.fhorschig.radioprogram.ui.displayRatingLevel
import com.fhorschig.radioprogram.ui.filterSongBrowserTree
import com.fhorschig.radioprogram.ui.flattenSongBrowserTree
import com.fhorschig.radioprogram.ui.isSongUnrated
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.RadioCore
import java.io.File

class SongBrowserModelTest {
    private val sampleEntries = listOf(
        SongBrowserEntry("rock/a.mp3", "A", vote = 1, likeCount = 3, hotness = 3.0, effectiveWeight = 3.5, playCount = 5),
        SongBrowserEntry("rock/b.mp3", "B", vote = -1, likeCount = 0, hotness = 0.0, effectiveWeight = 0.0, playCount = 1),
        SongBrowserEntry("rock/live/c.mp3", "C", vote = 0, likeCount = 0, playCount = 0),
        SongBrowserEntry("pop/d.mp3", "D", vote = 0, likeCount = 0, playCount = 2),
    )

    @Test
    fun treeComputesRecursiveStatsAndFilteringWorks() {
        val tree = buildSongBrowserTree(sampleEntries)
        assertEquals(4, tree.stats.total)
        assertEquals(2, tree.stats.unrated)
        assertEquals(1, tree.stats.liked)
        assertEquals(1, tree.stats.disliked)

        val rock = tree.subdirs.first { it.path == "rock" }
        assertEquals(3, rock.stats.total)
        assertEquals(1, rock.stats.unrated)

        val unratedOnly = filterSongBrowserTree(tree, "", SongRatingFilter.UNRATED)!!
        val rows = flattenSongBrowserTree(
            unratedOnly,
            SongTreeSort.UNRATED_FIRST,
            emptyMap(),
            forceExpandAll = true,
        )
        val songPaths = rows.filterIsInstance<VisibleSongRow.SongRow>().map { it.entry.filePath }
        assertEquals(setOf("rock/live/c.mp3", "pop/d.mp3"), songPaths.toSet())
        assertEquals(listOf("rock/a.mp3", "rock/b.mp3", "rock/live/c.mp3"), collectFolderSongPaths(sampleEntries, "rock"))
    }

    @Test
    fun ratingLevelsSortAndDisplayCorrectly() {
        assertFalse(isSongUnrated(sampleEntries[0]))
        assertFalse(isSongUnrated(sampleEntries[1]))
        assertTrue(isSongUnrated(sampleEntries[2]))
        assertEquals(3, displayRatingLevel(sampleEntries[0]))
        assertEquals(-1, displayRatingLevel(sampleEntries[1]))
        assertEquals(0, displayRatingLevel(sampleEntries[2]))

        val tree = buildSongBrowserTree(sampleEntries)
        val allOpen = mapOf("rock" to true, "rock/live" to true, "pop" to true)
        val sortedByPlays = flattenSongBrowserTree(
            tree,
            SongTreeSort.PLAYS_DESC,
            allOpen,
            forceExpandAll = false,
        ).filterIsInstance<VisibleSongRow.SongRow>().map { it.entry.filePath }
        assertEquals(
            listOf("pop/d.mp3", "rock/live/c.mp3", "rock/a.mp3", "rock/b.mp3"),
            sortedByPlays,
        )

        val sortedNameDesc = flattenSongBrowserTree(
            tree,
            SongTreeSort.NAME_DESC,
            allOpen,
            forceExpandAll = false,
        ).filterIsInstance<VisibleSongRow.SongRow>().map { it.entry.filePath }
        assertEquals(
            listOf("rock/live/c.mp3", "rock/b.mp3", "rock/a.mp3", "pop/d.mp3"),
            sortedNameDesc,
        )

        val sortedByRating = flattenSongBrowserTree(
            tree,
            SongTreeSort.RATING_DESC,
            allOpen,
            forceExpandAll = false,
        ).filterIsInstance<VisibleSongRow.SongRow>().map { it.entry.filePath }
        assertTrue(sortedByRating.indexOf("rock/a.mp3") < sortedByRating.indexOf("rock/b.mp3"))
    }

    @Test
    fun coreBulkUnratedRatingAndPlayStatsIntegrateOverJna() {
        val dbFile = File.createTempFile("song_browser_test_", ".db")
        dbFile.delete()
        try {
            val core = RadioCore.open(dbFile.absolutePath, 7uL)
            core.setVoteLevel("rock/a.mp3", "nas_default", 3)
            core.setVoteLevel("rock/b.mp3", "nas_default", -1)
            val bulk = core.rateUnratedFiles(
                listOf("rock/a.mp3", "rock/b.mp3", "rock/live/c.mp3"),
                "nas_default",
                2,
            )
            assertEquals(1u, bulk.ratedCount)
            assertEquals(2u, bulk.skippedCount)

            val updated = applyVotesToEntries(sampleEntries, bulk.updatedVotes)
            val cEntry = updated.first { it.filePath == "rock/live/c.mp3" }
            assertEquals(1, cEntry.vote)
            assertEquals(2, cEntry.likeCount)
            assertEquals(2.75, cEntry.effectiveWeight, 1e-6)

            core.incrementMusicPlay("standardprogramm", "nas_default", "rock/a.mp3")
            val stats = core.listMusicPlayStats()
            assertEquals(1, stats.size)
            assertEquals(1, stats[0].totalPlayCount)
        } finally {
            dbFile.delete()
        }
    }

    @Test
    fun coreOverwriteFolderRatingAndClearOverJna() {
        val dbFile = File.createTempFile("song_browser_overwrite_", ".db")
        dbFile.delete()
        try {
            val core = RadioCore.open(dbFile.absolutePath, 7uL)
            core.setVoteLevel("rock/a.mp3", "nas_default", 3)
            core.setVoteLevel("rock/b.mp3", "nas_default", -1)
            val paths = listOf("rock/a.mp3", "rock/b.mp3", "rock/live/c.mp3")

            val rerated = core.rateFolderFiles(paths, "nas_default", 4, overwriteRated = true)
            assertEquals(3u, rerated.ratedCount)
            assertEquals(0u, rerated.skippedCount)
            assertTrue(rerated.updatedVotes.all { it.vote == 1 && it.likeCount == 4 })

            val cleared = core.rateFolderFiles(paths, "nas_default", 0, overwriteRated = true)
            assertEquals(3u, cleared.ratedCount)
            assertEquals(0u, cleared.skippedCount)
            assertTrue(cleared.updatedVotes.all { it.vote == 0 && it.likeCount == 0 })
        } finally {
            dbFile.delete()
        }
    }
}
