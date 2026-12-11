package com.fhorschig.radioprogram.core

import android.content.Context
import com.fhorschig.radioprogram.media.HttpFetcher
import com.fhorschig.radioprogram.media.PodcastEpisodeCache
import com.fhorschig.radioprogram.media.SafMediaLibrary
import com.fhorschig.radioprogram.playback.PlaybackEngine
import com.fhorschig.radioprogram.update.AppUpdater
import uniffi.radio_core.RadioCore
import java.io.File

class AppContainer(context: Context) {
    private val appContext = context.applicationContext
    private val dbFile = File(appContext.filesDir, "radio_program.db")
    private val podcastCacheDir = File(appContext.filesDir, "podcast_cache")

    val core: RadioCore = RadioCore.open(dbFile.absolutePath, null)
    val library: SafMediaLibrary = SafMediaLibrary(appContext, core)
    val fetcher: HttpFetcher = HttpFetcher()
    val podcastCache: PodcastEpisodeCache = PodcastEpisodeCache(
        cacheDir = podcastCacheDir,
        core = core,
        downloader = { url, dest, maxBytes -> fetcher.downloadToFile(url, dest, maxBytes) },
    )
    val updater: AppUpdater by lazy { AppUpdater(appContext) }
    val playbackEngine: PlaybackEngine = PlaybackEngine(
        context = appContext,
        core = core,
        library = library,
        fetcher = fetcher,
        podcastCache = podcastCache,
    )
}
