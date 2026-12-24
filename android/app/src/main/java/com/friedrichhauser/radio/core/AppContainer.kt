package com.friedrichhauser.radio.core

import android.content.Context
import com.friedrichhauser.radio.media.HttpFetcher
import com.friedrichhauser.radio.media.PodcastEpisodeCache
import com.friedrichhauser.radio.media.SafMediaLibrary
import com.friedrichhauser.radio.playback.PlaybackEngine
import com.friedrichhauser.radio.update.AppUpdater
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
