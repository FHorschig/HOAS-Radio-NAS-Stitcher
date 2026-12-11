package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.media.SafChildRow
import com.fhorschig.radioprogram.media.SafMediaLibrary
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SafMediaLibraryTest {
    @Test
    fun classifySafChildrenFiltersHiddenAndNonAudioAndSortsCaseInsensitively() {
        val rows = listOf(
            SafChildRow("d2", "Rock", SafMediaLibrary.DIR_MIME_TYPE, 10L, 0L),
            SafChildRow("h1", ".hidden.mp3", "audio/mpeg", 10L, 100L),
            SafChildRow("img", "cover.jpg", "image/jpeg", 10L, 500L),
            SafChildRow("f2", "zeta.flac", "audio/flac", 20L, 200L),
            SafChildRow("f1", "Alpha.MP3", "audio/mpeg", 30L, 300L),
            SafChildRow("d1", ".trash", SafMediaLibrary.DIR_MIME_TYPE, 10L, 0L),
            SafChildRow("blank", "   ", "audio/mpeg", 10L, 10L),
        )

        val classified = SafMediaLibrary.classifySafChildren(rows, prefix = "Music")

        assertEquals(listOf("d2" to "Music/Rock"), classified.subdirs)
        assertEquals(2, classified.audioFiles.size)
        assertEquals("Music/Alpha.MP3", classified.audioFiles[0].second)
        assertEquals("f1", classified.audioFiles[0].first)
        assertEquals(300L, classified.audioFiles[0].third.sizeBytes)
        assertEquals("Music/zeta.flac", classified.audioFiles[1].second)
    }

    @Test
    fun classifySafChildrenHandlesRootPrefixAndAudioExtensionHelpers() {
        val rows = listOf(
            SafChildRow("f1", "track.opus", "application/ogg", 5L, 42L),
            SafChildRow("d1", "Podcasts", SafMediaLibrary.DIR_MIME_TYPE, 5L, 0L),
        )
        val classified = SafMediaLibrary.classifySafChildren(rows, prefix = "")
        assertEquals(listOf("d1" to "Podcasts"), classified.subdirs)
        assertEquals(listOf("track.opus"), classified.audioFiles.map { it.second })

        assertTrue(SafMediaLibrary.isAudioFilename("Song.M4B"))
        assertFalse(SafMediaLibrary.isAudioFilename(".nomedia"))
        assertFalse(SafMediaLibrary.isAudioFilename("notes.txt"))
    }
}
