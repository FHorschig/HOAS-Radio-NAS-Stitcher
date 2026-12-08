package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.i18n.Strings
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.radio_core.RadioCore
import uniffi.radio_core.parseM3uText
import uniffi.radio_core.parsePlsText
import uniffi.radio_core.shouldRecordPlayed
import java.io.File

class RadioCoreSmokeTest {
    @Test
    fun stringsSupportGermanAndEnglish() {
        val de = Strings.forLang("de")
        val en = Strings.forLang("en")
        assertEquals("Radio-Programm", de.appTitle)
        assertEquals("Radio Program", en.appTitle)
        assertEquals(7, de.weekdayShort.size)
        assertEquals(7, en.weekdayShort.size)
    }

    @Test
    fun uniffiCoreWorksFromKotlin() {
        assertEquals(
            "https://stream.example.com/live.mp3",
            parsePlsText("[playlist]\nFile1=https://stream.example.com/live.mp3\n"),
        )
        val hls = "https://example.com/master.m3u8"
        assertEquals(hls, parseM3uText("#EXTM3U\n#EXT-X-VERSION:3\nstream.m3u8", hls))
        assertTrue(shouldRecordPlayed(60.0, 180.0, false))
        assertFalse(shouldRecordPlayed(10.0, 180.0, false))

        val dbFile = File.createTempFile("radio_android_unit_", ".db")
        try {
            val core = RadioCore.open(dbFile.absolutePath, 42u)
            val sources = core.listSources()
            assertEquals(6, sources.size)
            val progs = core.listPrograms()
            assertEquals("standardprogramm", progs.activeProgramId)
            assertEquals("de", core.getLanguage())
            assertEquals("en", core.setLanguage("en"))
            assertEquals("en", core.getLanguage())
        } finally {
            dbFile.delete()
        }
    }
}
