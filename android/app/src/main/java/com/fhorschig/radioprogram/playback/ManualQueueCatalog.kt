package com.fhorschig.radioprogram.playback

import com.fhorschig.radioprogram.media.HttpFetcher
import com.fhorschig.radioprogram.media.SafMediaLibrary
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import uniffi.radio_core.EpisodeInfo
import uniffi.radio_core.RadioCore
import uniffi.radio_core.SourceType

const val MAX_MANUAL_QUEUE = 5

data class QueueCatalogItem(
    val sourceId: String,
    val sourceName: String,
    val sourceType: SourceType,
    val title: String,
    val subtitle: String,
    val filePath: String? = null,
    val episode: EpisodeInfo? = null,
    val durationSec: Double? = null,
)

enum class QueueCatalogFilter {
    ALL,
    MUSIC,
    PODCAST,
}

object ManualQueueCatalog {
    fun fileStem(relPath: String): String {
        val name = relPath.substringAfterLast('/')
        val dot = name.lastIndexOf('.')
        return if (dot > 0) name.substring(0, dot) else name
    }

    fun filterCatalog(
        items: List<QueueCatalogItem>,
        query: String,
        filter: QueueCatalogFilter = QueueCatalogFilter.ALL,
    ): List<QueueCatalogItem> {
        val needle = query.trim().lowercase()
        return items.filter { item ->
            val typeOk = when (filter) {
                QueueCatalogFilter.ALL -> true
                QueueCatalogFilter.MUSIC -> item.sourceType == SourceType.FILE
                QueueCatalogFilter.PODCAST -> item.sourceType == SourceType.PODCAST
            }
            if (!typeOk) return@filter false
            if (needle.isEmpty()) return@filter true
            item.title.lowercase().contains(needle) ||
                item.subtitle.lowercase().contains(needle) ||
                item.sourceName.lowercase().contains(needle)
        }
    }

    suspend fun loadCatalog(
        core: RadioCore,
        library: SafMediaLibrary,
        fetcher: HttpFetcher,
        bypassCache: Boolean = false,
    ): List<QueueCatalogItem> = withContext(Dispatchers.IO) {
        val roots = core.listRootSources().filter {
            it.sourceType == SourceType.FILE || it.sourceType == SourceType.PODCAST
        }
        val out = mutableListOf<QueueCatalogItem>()
        for (src in roots) {
            when (src.sourceType) {
                SourceType.FILE -> {
                    val scanned = runCatching {
                        library.scanFolder(src.path, forceRefresh = bypassCache)
                    }.getOrDefault(emptyList())
                    val durations = if (scanned.isNotEmpty()) {
                        runCatching { library.getDurations(scanned, probeMissingLimit = 0) }
                            .getOrDefault(emptyMap())
                    } else {
                        emptyMap()
                    }
                    for (file in scanned) {
                        out.add(
                            QueueCatalogItem(
                                sourceId = src.id,
                                sourceName = src.name,
                                sourceType = SourceType.FILE,
                                title = fileStem(file.relPath),
                                subtitle = file.relPath,
                                filePath = file.relPath,
                                durationSec = durations[file.relPath],
                            )
                        )
                    }
                }

                SourceType.PODCAST -> {
                    val url = src.url.orEmpty()
                    if (url.isNotBlank()) {
                        val eps = runCatching {
                            fetcher.fetchPodcastEpisodes(url, bypassCache = bypassCache)
                        }.getOrDefault(emptyList())
                        for (ep in eps) {
                            out.add(
                                QueueCatalogItem(
                                    sourceId = src.id,
                                    sourceName = src.name,
                                    sourceType = SourceType.PODCAST,
                                    title = ep.title,
                                    subtitle = src.name,
                                    episode = ep,
                                    durationSec = ep.durationSec,
                                )
                            )
                        }
                    }
                }

                SourceType.RADIO -> Unit
            }
        }
        out
    }
}
