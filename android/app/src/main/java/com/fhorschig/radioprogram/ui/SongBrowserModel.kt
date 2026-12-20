package com.fhorschig.radioprogram.ui

import uniffi.radio_core.TrackVoteState
import java.util.Locale
import kotlin.math.roundToInt

enum class SongRatingFilter {
    ALL,
    UNRATED,
    LIKED,
    DISLIKED,
}

enum class SongTreeSort {
    NAME_ASC,
    NAME_DESC,
    RATING_DESC,
    UNRATED_FIRST,
    PLAYS_DESC,
}

data class SongBrowserEntry(
    val filePath: String,
    val title: String,
    val vote: Int = 0,
    val likeCount: Int = 0,
    val hotness: Double = 0.0,
    val effectiveWeight: Double = 1.0,
    val playCount: Int = 0,
    val lastPlayedAt: String? = null,
    val durationSec: Double? = null,
)

data class SongFolderStats(
    val total: Int = 0,
    val unrated: Int = 0,
    val liked: Int = 0,
    val disliked: Int = 0,
)

data class SongTreeDirNode(
    val path: String,
    val name: String,
    val subdirs: List<SongTreeDirNode>,
    val songs: List<SongBrowserEntry>,
    val stats: SongFolderStats,
)

sealed class VisibleSongRow {
    data class DirRow(
        val path: String,
        val name: String,
        val depth: Int,
        val expanded: Boolean,
        val stats: SongFolderStats,
    ) : VisibleSongRow()

    data class SongRow(
        val entry: SongBrowserEntry,
        val depth: Int,
    ) : VisibleSongRow()
}

fun isSongUnrated(entry: SongBrowserEntry): Boolean =
    entry.vote == 0 && entry.likeCount == 0

fun displayRatingLevel(entry: SongBrowserEntry): Int {
    if (entry.vote < 0) return -1
    if (isSongUnrated(entry)) return 0
    val rounded = entry.hotness.roundToInt()
    val raw = if (rounded > 0) rounded else entry.likeCount
    return raw.coerceIn(1, 4)
}

fun displayRatingLevel(state: TrackVoteState): Int {
    if (state.vote < 0) return -1
    if (state.vote == 0 && state.likeCount == 0) return 0
    val rounded = state.effectiveHotness.roundToInt()
    val raw = if (rounded > 0) rounded else state.likeCount
    return raw.coerceIn(1, 4)
}

private fun normRel(raw: String): String =
    raw.replace('\\', '/').trim().trim('/')

private class MutableSongDir(val path: String, val name: String) {
    val subdirs = linkedMapOf<String, MutableSongDir>()
    val songs = mutableListOf<SongBrowserEntry>()
}

fun buildSongBrowserTree(entries: List<SongBrowserEntry>): SongTreeDirNode {
    val root = MutableSongDir("", "")
    for (entry in entries) {
        val norm = normRel(entry.filePath)
        if (norm.isEmpty()) continue
        val parts = norm.split('/')
        var cur = root
        val acc = mutableListOf<String>()
        for (i in 0 until parts.lastIndex) {
            val seg = parts[i]
            if (seg.isBlank()) continue
            acc.add(seg)
            val subPath = acc.joinToString("/")
            cur = cur.subdirs.getOrPut(seg) { MutableSongDir(subPath, seg) }
        }
        cur.songs.add(entry.copy(filePath = norm))
    }

    fun freeze(node: MutableSongDir): SongTreeDirNode {
        val frozenSubs = node.subdirs.values.map(::freeze)
        var total = 0
        var unrated = 0
        var liked = 0
        var disliked = 0
        for (sub in frozenSubs) {
            total += sub.stats.total
            unrated += sub.stats.unrated
            liked += sub.stats.liked
            disliked += sub.stats.disliked
        }
        for (s in node.songs) {
            total += 1
            when {
                s.vote < 0 -> disliked += 1
                isSongUnrated(s) -> unrated += 1
                else -> liked += 1
            }
        }
        return SongTreeDirNode(
            path = node.path,
            name = node.name,
            subdirs = frozenSubs,
            songs = node.songs.toList(),
            stats = SongFolderStats(total, unrated, liked, disliked),
        )
    }

    return freeze(root)
}

fun matchesSongFilter(entry: SongBrowserEntry, filter: SongRatingFilter): Boolean = when (filter) {
    SongRatingFilter.ALL -> true
    SongRatingFilter.UNRATED -> isSongUnrated(entry)
    SongRatingFilter.LIKED -> entry.vote > 0 || entry.likeCount > 0
    SongRatingFilter.DISLIKED -> entry.vote < 0
}

fun filterSongBrowserTree(
    node: SongTreeDirNode,
    query: String,
    filter: SongRatingFilter = SongRatingFilter.ALL,
): SongTreeDirNode? {
    val q = query.trim().lowercase(Locale.ROOT)
    val dirMatches = q.isNotEmpty() && node.path.lowercase(Locale.ROOT).contains(q)
    val childQ = if (dirMatches) "" else q
    val matchedSubs = node.subdirs.mapNotNull { filterSongBrowserTree(it, childQ, filter) }
    val matchedSongs = node.songs.filter { s ->
        matchesSongFilter(s, filter) && (
            childQ.isEmpty() ||
                s.filePath.lowercase(Locale.ROOT).contains(childQ) ||
                s.title.lowercase(Locale.ROOT).contains(childQ)
            )
    }
    if (node.path.isNotEmpty() && matchedSubs.isEmpty() && matchedSongs.isEmpty()) {
        return null
    }
    return node.copy(subdirs = matchedSubs, songs = matchedSongs)
}

fun collectSongDirPaths(node: SongTreeDirNode): List<String> {
    val out = mutableListOf<String>()
    fun walk(n: SongTreeDirNode) {
        if (n.path.isNotEmpty()) out.add(n.path)
        n.subdirs.forEach(::walk)
    }
    walk(node)
    return out
}

fun collectFolderSongPaths(
    entries: List<SongBrowserEntry>,
    folderPath: String,
): List<String> {
    val norm = normRel(folderPath)
    if (norm.isEmpty()) return entries.map { it.filePath }
    val prefix = "$norm/"
    return entries.map { it.filePath }.filter { normRel(it).startsWith(prefix) }
}

fun applyVotesToEntries(
    entries: List<SongBrowserEntry>,
    updates: List<TrackVoteState>,
): List<SongBrowserEntry> {
    if (updates.isEmpty()) return entries
    val byPath = updates.associateBy { normRel(it.filePath) }
    return entries.map { entry ->
        val upd = byPath[normRel(entry.filePath)] ?: return@map entry
        entry.copy(
            vote = upd.vote,
            likeCount = upd.likeCount,
            hotness = upd.effectiveHotness,
            effectiveWeight = upd.effectiveWeight,
        )
    }
}

fun flattenSongBrowserTree(
    root: SongTreeDirNode,
    sort: SongTreeSort,
    expandedDirs: Map<String, Boolean>,
    forceExpandAll: Boolean,
): List<VisibleSongRow> {
    val rows = mutableListOf<VisibleSongRow>()

    fun sortDirs(dirs: List<SongTreeDirNode>): List<SongTreeDirNode> = when (sort) {
        SongTreeSort.NAME_DESC -> dirs.sortedByDescending { it.name.lowercase(Locale.ROOT) }
        SongTreeSort.UNRATED_FIRST -> dirs.sortedWith(
            compareByDescending<SongTreeDirNode> { it.stats.unrated }
                .thenBy { it.name.lowercase(Locale.ROOT) }
        )

        else -> dirs.sortedBy { it.name.lowercase(Locale.ROOT) }
    }

    fun sortSongs(songs: List<SongBrowserEntry>): List<SongBrowserEntry> = when (sort) {
        SongTreeSort.NAME_DESC -> songs.sortedByDescending { it.title.lowercase(Locale.ROOT) }
        SongTreeSort.RATING_DESC -> songs.sortedWith(
            compareByDescending<SongBrowserEntry> { displayRatingLevel(it) }
                .thenBy { it.title.lowercase(Locale.ROOT) }
        )

        SongTreeSort.UNRATED_FIRST -> songs.sortedWith(
            compareBy<SongBrowserEntry> { if (isSongUnrated(it)) 0 else 1 }
                .thenBy { it.title.lowercase(Locale.ROOT) }
        )

        SongTreeSort.PLAYS_DESC -> songs.sortedWith(
            compareByDescending<SongBrowserEntry> { it.playCount }
                .thenBy { it.title.lowercase(Locale.ROOT) }
        )

        SongTreeSort.NAME_ASC -> songs.sortedBy { it.title.lowercase(Locale.ROOT) }
    }

    fun visit(node: SongTreeDirNode, depth: Int) {
        for (sub in sortDirs(node.subdirs)) {
            val expanded = forceExpandAll || (expandedDirs[sub.path] ?: false)
            rows.add(VisibleSongRow.DirRow(sub.path, sub.name, depth, expanded, sub.stats))
            if (expanded) visit(sub, depth + 1)
        }
        for (song in sortSongs(node.songs)) {
            rows.add(VisibleSongRow.SongRow(song, depth))
        }
    }

    visit(root, depth = 0)
    return rows
}

fun formatSongDuration(sec: Double?): String {
    if (sec == null || sec <= 0.0) return ""
    val total = sec.toInt()
    return String.format(Locale.ROOT, "%d:%02d", total / 60, total % 60)
}

fun formatSongDurationMs(ms: Long): String {
    if (ms <= 0L) return "0:00"
    val total = (ms / 1000L).toInt()
    return String.format(Locale.ROOT, "%d:%02d", total / 60, total % 60)
}

fun formatFileSize(bytes: Long): String {
    if (bytes <= 0L) return "–"
    return if (bytes < 1024L * 1024L) {
        "${bytes / 1024L} KB"
    } else {
        String.format(Locale.ROOT, "%.1f MB", bytes / (1024.0 * 1024.0))
    }
}
