package com.fhorschig.radioprogram.media

import android.content.Context
import android.media.MediaMetadataRetriever
import com.fhorschig.radioprogram.playback.ManualQueueCatalog
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import uniffi.radio_core.MusicPlayStats
import uniffi.radio_core.RadioCore
import uniffi.radio_core.Source
import uniffi.radio_core.TrackVoteState

data class SongRichDetails(
    val sourceId: String,
    val sourceName: String,
    val filePath: String,
    val fileName: String,
    val title: String,
    val artist: String?,
    val album: String?,
    val year: String?,
    val genre: String?,
    val formatName: String?,
    val bitrateKbps: Int?,
    val durationSec: Double?,
    val fileSizeBytes: Long,
    val voteState: TrackVoteState,
    val playStats: MusicPlayStats,
)

suspend fun loadSongDetails(
    context: Context,
    core: RadioCore,
    source: Source,
    file: LocalAudioFile,
): SongRichDetails = withContext(Dispatchers.IO) {
    val fileName = file.relPath.substringAfterLast('/')
    val fallbackTitle = ManualQueueCatalog.fileStem(file.relPath)
    val ext = fileName.substringAfterLast('.', "").uppercase().ifBlank { "AUDIO" }

    var title: String? = null
    var artist: String? = null
    var album: String? = null
    var year: String? = null
    var genre: String? = null
    var bitrateKbps: Int? = null
    var durationSec: Double? = null

    val retriever = MediaMetadataRetriever()
    try {
        retriever.setDataSource(context, file.contentUri)
        title = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_TITLE)
            ?.trim()?.takeIf { it.isNotEmpty() }
        artist = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ARTIST)
            ?.trim()?.takeIf { it.isNotEmpty() }
            ?: retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ALBUMARTIST)
                ?.trim()?.takeIf { it.isNotEmpty() }
        album = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ALBUM)
            ?.trim()?.takeIf { it.isNotEmpty() }
        year = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_YEAR)
            ?.trim()?.takeIf { it.isNotEmpty() }
            ?: retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DATE)
                ?.trim()?.takeIf { it.isNotEmpty() }
        genre = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_GENRE)
            ?.trim()?.takeIf { it.isNotEmpty() }
        bitrateKbps = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_BITRATE)
            ?.toLongOrNull()?.takeIf { it > 0L }?.let { (it / 1000L).toInt() }
        durationSec = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)
            ?.toLongOrNull()?.takeIf { it > 0L }?.let { it / 1000.0 }
    } catch (_: Exception) {
        // Metadata extraction is best-effort for SAF audio providers.
    } finally {
        runCatching { retriever.release() }
    }

    val voteState = runCatching { core.getVoteState(file.relPath) }
        .getOrDefault(
            TrackVoteState(
                filePath = file.relPath,
                vote = 0,
                likeCount = 0,
                hotness = 0.0,
                hotnessUpdatedAt = null,
                effectiveHotness = 0.0,
                effectiveWeight = 1.0,
            )
        )
    val playStats = runCatching { core.getMusicPlayStats(file.relPath) }
        .getOrDefault(
            MusicPlayStats(
                filePath = file.relPath,
                totalPlayCount = 0,
                lastPlayedAt = null,
            )
        )

    SongRichDetails(
        sourceId = source.id,
        sourceName = source.name,
        filePath = file.relPath,
        fileName = fileName,
        title = title ?: fallbackTitle,
        artist = artist,
        album = album,
        year = year,
        genre = genre,
        formatName = ext,
        bitrateKbps = bitrateKbps,
        durationSec = durationSec,
        fileSizeBytes = file.sizeBytes,
        voteState = voteState,
        playStats = playStats,
    )
}
