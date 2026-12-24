package com.friedrichhauser.radio.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.filled.PlaylistAdd
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.UnfoldLess
import androidx.compose.material.icons.filled.UnfoldMore
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.friedrichhauser.radio.i18n.AppStrings
import com.friedrichhauser.radio.media.LocalAudioFile
import com.friedrichhauser.radio.media.SongRichDetails
import com.friedrichhauser.radio.playback.MAX_MANUAL_QUEUE
import com.friedrichhauser.radio.playback.ManualQueueCatalog
import com.friedrichhauser.radio.playback.QueueCatalogItem
import com.friedrichhauser.radio.playback.SongPreviewState
import com.friedrichhauser.radio.ui.theme.AmberWarn
import com.friedrichhauser.radio.ui.theme.EmeraldOk
import com.friedrichhauser.radio.ui.theme.RoseErr
import com.friedrichhauser.radio.ui.theme.SkyAccent
import com.friedrichhauser.radio.ui.theme.SlateBg
import com.friedrichhauser.radio.ui.theme.SlateBorder
import com.friedrichhauser.radio.ui.theme.SlateSurface
import kotlinx.coroutines.launch
import uniffi.radio_core.BulkRatingResult
import uniffi.radio_core.MusicPlayStats
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType
import uniffi.radio_core.TrackVoteState
import java.util.Locale

private data class FolderRateTarget(
    val path: String,
    val name: String,
    val stats: SongFolderStats,
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SongsScreen(
    strings: AppStrings,
    sources: List<Source>,
    defaultSourceId: String?,
    manualQueueCount: Int,
    previewState: SongPreviewState,
    onScanFiles: suspend (Source, Boolean) -> List<LocalAudioFile>,
    onLoadCachedDurations: suspend (List<LocalAudioFile>) -> Map<String, Double>,
    onLoadVotes: suspend () -> List<TrackVoteState>,
    onLoadPlayStats: suspend () -> List<MusicPlayStats>,
    onLoadDetails: suspend (Source, LocalAudioFile) -> SongRichDetails,
    onRateSong: suspend (Source, String, Int) -> Result<TrackVoteState>,
    onRateFolder: suspend (Source, List<String>, Int, Boolean) -> Result<BulkRatingResult>,
    onTogglePreview: (Source, LocalAudioFile, String) -> Unit,
    onSeekPreview: (Long) -> Unit,
    onStopPreview: () -> Unit,
    onQueueSong: suspend (QueueCatalogItem) -> Result<Unit>,
    onMessage: (String) -> Unit,
    activeTrackVote: Triple<String, Int, Int>? = null,
    onLoadSingleVote: (suspend (String) -> TrackVoteState?)? = null,
) {
    val scope = rememberCoroutineScope()
    val fileRoots = remember(sources) {
        sources.filter { it.sourceType == SourceType.FILE && it.parentSourceId == null }
    }
    var selectedSourceId by remember(fileRoots, defaultSourceId) {
        mutableStateOf(
            fileRoots.firstOrNull { it.id == defaultSourceId }?.id
                ?: fileRoots.firstOrNull()?.id.orEmpty()
        )
    }
    val activeSource = fileRoots.firstOrNull { it.id == selectedSourceId }

    var sourceMenuOpen by remember { mutableStateOf(false) }
    var filesByPath by remember { mutableStateOf<Map<String, LocalAudioFile>>(emptyMap()) }
    var entries by remember { mutableStateOf<List<SongBrowserEntry>>(emptyList()) }
    var loading by remember { mutableStateOf(false) }
    var loadError by remember { mutableStateOf<String?>(null) }

    var search by remember { mutableStateOf("") }
    var ratingFilter by remember { mutableStateOf(SongRatingFilter.ALL) }
    var sort by remember { mutableStateOf(SongTreeSort.NAME_ASC) }
    val expandedDirs = remember(selectedSourceId) { mutableStateMapOf<String, Boolean>() }

    var detailEntry by remember { mutableStateOf<SongBrowserEntry?>(null) }
    var detailData by remember { mutableStateOf<SongRichDetails?>(null) }
    var detailLoading by remember { mutableStateOf(false) }
    var rateTarget by remember { mutableStateOf<SongBrowserEntry?>(null) }
    var folderTarget by remember { mutableStateOf<FolderRateTarget?>(null) }
    var dialogBusy by remember { mutableStateOf(false) }

    suspend fun reload(forceRefresh: Boolean) {
        val src = activeSource ?: return
        loading = true
        loadError = null
        runCatching {
            val files = onScanFiles(src, forceRefresh)
            val durations = if (files.isNotEmpty()) onLoadCachedDurations(files) else emptyMap()
            val votes = onLoadVotes().associateBy { it.filePath.replace('\\', '/').trim('/') }
            val stats = onLoadPlayStats().associateBy { it.filePath.replace('\\', '/').trim('/') }
            val mapped = files.map { file ->
                val norm = file.relPath.replace('\\', '/').trim('/')
                val v = votes[norm]
                val ps = stats[norm]
                SongBrowserEntry(
                    filePath = norm,
                    title = ManualQueueCatalog.fileStem(norm),
                    vote = v?.vote ?: 0,
                    likeCount = v?.likeCount ?: 0,
                    hotness = v?.effectiveHotness ?: 0.0,
                    effectiveWeight = v?.effectiveWeight ?: 1.0,
                    playCount = ps?.totalPlayCount ?: 0,
                    lastPlayedAt = ps?.lastPlayedAt,
                    durationSec = durations[file.relPath],
                )
            }
            filesByPath = files.associateBy { it.relPath.replace('\\', '/').trim('/') }
            entries = mapped
        }.onFailure { err ->
            loadError = err.message ?: strings.songs.songsLoadError
        }
        loading = false
    }

    LaunchedEffect(activeSource?.id) {
        if (activeSource != null) reload(false)
    }

    LaunchedEffect(activeTrackVote) {
        val (fp, _, _) = activeTrackVote ?: return@LaunchedEffect
        val refreshed = onLoadSingleVote?.invoke(fp) ?: return@LaunchedEffect
        entries = applyVotesToEntries(entries, listOf(refreshed))
        if (detailData?.filePath == refreshed.filePath) {
            detailData = detailData?.copy(voteState = refreshed)
        }
    }

    val fullTree = remember(entries) { buildSongBrowserTree(entries) }
    val filteredTree = remember(fullTree, search, ratingFilter) {
        filterSongBrowserTree(fullTree, search, ratingFilter)
            ?: SongTreeDirNode("", "", emptyList(), emptyList(), SongFolderStats())
    }
    val allDirPaths = remember(fullTree) { collectSongDirPaths(fullTree) }
    val forceExpand = search.isNotBlank() || ratingFilter != SongRatingFilter.ALL
    val rows = remember(filteredTree, sort, expandedDirs.toMap(), forceExpand) {
        flattenSongBrowserTree(filteredTree, sort, expandedDirs, forceExpand)
    }
    val queueFull = manualQueueCount >= MAX_MANUAL_QUEUE

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = strings.songs.songsHeading,
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f),
            )
            if (fileRoots.size > 1) {
                Box {
                    OutlinedButton(onClick = { sourceMenuOpen = true }) {
                        Text(
                            text = activeSource?.name.orEmpty(),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    DropdownMenu(
                        expanded = sourceMenuOpen,
                        onDismissRequest = { sourceMenuOpen = false },
                    ) {
                        fileRoots.forEach { src ->
                            DropdownMenuItem(
                                text = { Text(src.name) },
                                onClick = {
                                    sourceMenuOpen = false
                                    if (src.id != selectedSourceId) {
                                        onStopPreview()
                                        selectedSourceId = src.id
                                    }
                                },
                            )
                        }
                    }
                }
            }
            if (allDirPaths.isNotEmpty()) {
                val shouldExpand = allDirPaths.none { expandedDirs[it] == true }
                IconButton(onClick = { allDirPaths.forEach { expandedDirs[it] = shouldExpand } }) {
                    Icon(
                        imageVector = if (shouldExpand) Icons.Default.UnfoldMore else Icons.Default.UnfoldLess,
                        contentDescription = if (shouldExpand) strings.expandAll else strings.collapseAll,
                    )
                }
            }
            IconButton(
                onClick = { scope.launch { reload(true) } },
                enabled = !loading && activeSource != null,
            ) {
                Icon(Icons.Default.Refresh, contentDescription = strings.refreshShort)
            }
        }

        if (activeSource == null) {
            Text(
                text = strings.songs.songsNoSources,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(vertical = 16.dp),
            )
            return@Column
        }

        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            placeholder = { Text(strings.songs.songsSearchPlaceholder) },
            leadingIcon = { Icon(Icons.Default.Search, contentDescription = null) },
            trailingIcon = {
                if (search.isNotEmpty()) {
                    IconButton(onClick = { search = "" }) {
                        Icon(Icons.Default.Close, contentDescription = null)
                    }
                }
            },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            FilterChip(
                selected = ratingFilter == SongRatingFilter.ALL,
                onClick = { ratingFilter = SongRatingFilter.ALL },
                label = { Text(strings.songs.songsFilterAll) },
            )
            FilterChip(
                selected = ratingFilter == SongRatingFilter.UNRATED,
                onClick = { ratingFilter = SongRatingFilter.UNRATED },
                label = { Text(strings.songs.songsFilterUnrated) },
            )
            FilterChip(
                selected = ratingFilter == SongRatingFilter.LIKED,
                onClick = { ratingFilter = SongRatingFilter.LIKED },
                label = { Text(strings.songs.songsFilterLiked) },
            )
            FilterChip(
                selected = ratingFilter == SongRatingFilter.DISLIKED,
                onClick = { ratingFilter = SongRatingFilter.DISLIKED },
                label = { Text(strings.songs.songsFilterDisliked) },
            )
        }

        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            FilterChip(
                selected = sort == SongTreeSort.NAME_ASC,
                onClick = { sort = SongTreeSort.NAME_ASC },
                label = { Text(strings.sortNameAsc) },
            )
            FilterChip(
                selected = sort == SongTreeSort.NAME_DESC,
                onClick = { sort = SongTreeSort.NAME_DESC },
                label = { Text(strings.sortNameDesc) },
            )
            FilterChip(
                selected = sort == SongTreeSort.RATING_DESC,
                onClick = { sort = SongTreeSort.RATING_DESC },
                label = { Text(strings.songs.songsSortRatingDesc) },
            )
            FilterChip(
                selected = sort == SongTreeSort.UNRATED_FIRST,
                onClick = { sort = SongTreeSort.UNRATED_FIRST },
                label = { Text(strings.songs.songsSortUnratedFirst) },
            )
            FilterChip(
                selected = sort == SongTreeSort.PLAYS_DESC,
                onClick = { sort = SongTreeSort.PLAYS_DESC },
                label = { Text(strings.songs.songsSortPlaysDesc) },
            )
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = String.format(
                        Locale.ROOT,
                        strings.songs.songsSummaryFmt,
                        fullTree.stats.total,
                        fullTree.stats.unrated,
                    ),
                    style = MaterialTheme.typography.labelMedium,
                    color = SkyAccent,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = String.format(
                        Locale.ROOT,
                        strings.queueNowLimitFmt,
                        manualQueueCount,
                        MAX_MANUAL_QUEUE,
                    ),
                    style = MaterialTheme.typography.labelSmall,
                    color = if (queueFull) AmberWarn else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            OutlinedButton(
                onClick = {
                    folderTarget = FolderRateTarget("", activeSource.name, fullTree.stats)
                },
                enabled = fullTree.stats.total > 0,
            ) {
                Icon(Icons.Default.Star, contentDescription = null, modifier = Modifier.size(16.dp))
                Text(
                    text = " ${strings.songs.songsRateRootFolder}",
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        if (previewState.filePath != null) {
            SongPreviewCard(
                strings = strings,
                previewState = previewState,
                onToggle = {
                    val file = filesByPath[previewState.filePath]
                    if (file != null) {
                        onTogglePreview(activeSource, file, previewState.title)
                    }
                },
                onSeek = onSeekPreview,
                onStop = onStopPreview,
            )
        }

        loadError?.let { err ->
            Surface(
                shape = MaterialTheme.shapes.small,
                color = RoseErr.copy(alpha = 0.14f),
                border = BorderStroke(1.dp, RoseErr.copy(alpha = 0.5f)),
            ) {
                Text(err, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(10.dp))
            }
        }

        when {
            loading && entries.isEmpty() -> Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                contentAlignment = Alignment.Center,
            ) {
                CircularProgressIndicator()
            }

            entries.isEmpty() -> Text(
                text = strings.songs.songsEmpty,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(vertical = 16.dp),
            )

            rows.isEmpty() -> Text(
                text = strings.songs.songsNoMatches,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(vertical = 16.dp),
            )

            else -> LazyColumn(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                contentPadding = PaddingValues(bottom = 12.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                items(
                    items = rows,
                    key = { row ->
                        when (row) {
                            is VisibleSongRow.DirRow -> "d:${row.path}"
                            is VisibleSongRow.SongRow -> "f:${row.entry.filePath}"
                        }
                    },
                ) { row ->
                    when (row) {
                        is VisibleSongRow.DirRow -> SongFolderListRow(
                            strings = strings,
                            row = row,
                            onToggleExpand = { expandedDirs[row.path] = !row.expanded },
                            onRateFolder = {
                                folderTarget = FolderRateTarget(row.path, row.name, row.stats)
                            },
                        )

                        is VisibleSongRow.SongRow -> {
                            val e = row.entry
                            val isPv = previewState.filePath == e.filePath && previewState.isPlaying
                            SongEntryListRow(
                                strings = strings,
                                row = row,
                                isPlayingPreview = isPv,
                                queueFull = queueFull,
                                onTogglePreview = {
                                    filesByPath[e.filePath]?.let { file ->
                                        onTogglePreview(activeSource, file, e.title)
                                    }
                                },
                                onOpenDetails = {
                                    detailEntry = e
                                    detailData = null
                                    detailLoading = true
                                    scope.launch {
                                        val file = filesByPath[e.filePath]
                                        if (file != null) {
                                            detailData = runCatching { onLoadDetails(activeSource, file) }
                                                .getOrNull()
                                        }
                                        detailLoading = false
                                    }
                                },
                                onOpenRate = { rateTarget = e },
                                onQueue = {
                                    scope.launch {
                                        val item = QueueCatalogItem(
                                            sourceId = activeSource.id,
                                            sourceName = activeSource.name,
                                            sourceType = SourceType.FILE,
                                            title = e.title,
                                            subtitle = e.filePath,
                                            filePath = e.filePath,
                                            durationSec = e.durationSec,
                                        )
                                        onQueueSong(item)
                                            .onSuccess {
                                                onMessage(
                                                    String.format(
                                                        Locale.ROOT,
                                                        strings.queueNowAddedFmt,
                                                        e.title,
                                                    )
                                                )
                                            }
                                            .onFailure { err ->
                                                val msg = if (err is uniffi.radio_core.CoreException.Conflict) {
                                                    strings.queueNowFull
                                                } else {
                                                    err.message ?: strings.statusError
                                                }
                                                onMessage(msg)
                                            }
                                    }
                                },
                            )
                        }
                    }
                }
            }
        }
    }

    detailEntry?.let { entry ->
        if (activeSource != null) {
            val isPv = previewState.filePath == entry.filePath && previewState.isPlaying
            SongDetailsSheet(
                strings = strings,
                entry = entry,
                details = detailData,
                loading = detailLoading,
                busy = dialogBusy,
                isPlayingPreview = isPv,
                queueFull = queueFull,
                onTogglePreview = {
                    filesByPath[entry.filePath]?.let { file ->
                        onTogglePreview(activeSource, file, detailData?.title ?: entry.title)
                    }
                },
                onQueue = {
                    scope.launch {
                        val item = QueueCatalogItem(
                            sourceId = activeSource.id,
                            sourceName = activeSource.name,
                            sourceType = SourceType.FILE,
                            title = entry.title,
                            subtitle = entry.filePath,
                            filePath = entry.filePath,
                            durationSec = detailData?.durationSec ?: entry.durationSec,
                        )
                        onQueueSong(item)
                            .onSuccess {
                                onMessage(
                                    String.format(Locale.ROOT, strings.queueNowAddedFmt, entry.title)
                                )
                            }
                            .onFailure { err ->
                                val msg = if (err is uniffi.radio_core.CoreException.Conflict) {
                                    strings.queueNowFull
                                } else {
                                    err.message ?: strings.statusError
                                }
                                onMessage(msg)
                            }
                    }
                },
                onRateLevel = { lvl ->
                    scope.launch {
                        dialogBusy = true
                        onRateSong(activeSource, entry.filePath, lvl)
                            .onSuccess { st ->
                                entries = applyVotesToEntries(entries, listOf(st))
                                detailData = detailData?.copy(voteState = st)
                                onMessage(strings.savedMsg)
                            }
                            .onFailure { err -> onMessage(err.message ?: strings.statusError) }
                        dialogBusy = false
                    }
                },
                onDismiss = {
                    detailEntry = null
                    detailData = null
                },
            )
        }
    }

    rateTarget?.let { entry ->
        if (activeSource != null) {
            SongRatingDialog(
                strings = strings,
                entry = entry,
                busy = dialogBusy,
                onPick = { lvl ->
                    scope.launch {
                        dialogBusy = true
                        onRateSong(activeSource, entry.filePath, lvl)
                            .onSuccess { st ->
                                entries = applyVotesToEntries(entries, listOf(st))
                                rateTarget = null
                                onMessage(strings.savedMsg)
                            }
                            .onFailure { err -> onMessage(err.message ?: strings.statusError) }
                        dialogBusy = false
                    }
                },
                onDismiss = { rateTarget = null },
            )
        }
    }

    folderTarget?.let { target ->
        if (activeSource != null) {
            FolderRatingDialog(
                strings = strings,
                folderName = target.name,
                unratedCount = target.stats.unrated,
                totalCount = target.stats.total,
                busy = dialogBusy,
                onPick = { lvl, overwriteRated ->
                    scope.launch {
                        dialogBusy = true
                        val paths = collectFolderSongPaths(entries, target.path)
                        onRateFolder(activeSource, paths, lvl, overwriteRated)
                            .onSuccess { res ->
                                entries = applyVotesToEntries(entries, res.updatedVotes)
                                folderTarget = null
                                val msg = if (overwriteRated) {
                                    String.format(
                                        Locale.ROOT,
                                        strings.songs.songsRateFolderDoneAllFmt,
                                        res.ratedCount.toInt(),
                                    )
                                } else {
                                    String.format(
                                        Locale.ROOT,
                                        strings.songs.songsRateFolderDoneFmt,
                                        res.ratedCount.toInt(),
                                        res.skippedCount.toInt(),
                                    )
                                }
                                onMessage(msg)
                            }
                            .onFailure { err -> onMessage(err.message ?: strings.statusError) }
                        dialogBusy = false
                    }
                },
                onDismiss = { folderTarget = null },
            )
        }
    }
}

@Composable
private fun SongPreviewCard(
    strings: AppStrings,
    previewState: SongPreviewState,
    onToggle: () -> Unit,
    onSeek: (Long) -> Unit,
    onStop: () -> Unit,
) {
    val maxDur = previewState.durationMs.coerceAtLeast(1L).toFloat()
    val pos = previewState.positionMs.coerceIn(0L, maxDur.toLong()).toFloat()
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = SkyAccent.copy(alpha = 0.14f)),
        border = BorderStroke(1.dp, SkyAccent),
    ) {
        Column(modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                FilledTonalIconButton(onClick = onToggle, modifier = Modifier.size(34.dp)) {
                    Icon(
                        if (previewState.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                        contentDescription = if (previewState.isPlaying) strings.songs.songsPreviewPause else strings.songs.songsPreviewPlay,
                        modifier = Modifier.size(18.dp),
                    )
                }
                Text(
                    text = previewState.title,
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                Text(
                    text = "${formatSongDurationMs(previewState.positionMs)} / ${formatSongDurationMs(previewState.durationMs)}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                IconButton(onClick = onStop, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Default.Close, contentDescription = strings.close, modifier = Modifier.size(18.dp))
                }
            }
            Slider(
                value = pos,
                onValueChange = { onSeek(it.toLong()) },
                valueRange = 0f..maxDur,
                enabled = previewState.durationMs > 0L,
            )
            previewState.error?.let {
                Text(strings.songs.songsPreviewError, style = MaterialTheme.typography.labelSmall, color = RoseErr)
            }
        }
    }
}

@Composable
private fun SongFolderListRow(
    strings: AppStrings,
    row: VisibleSongRow.DirRow,
    onToggleExpand: () -> Unit,
    onRateFolder: () -> Unit,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = (row.depth * 14).dp)
            .clickable(onClick = onToggleExpand),
        shape = MaterialTheme.shapes.small,
        color = SlateSurface,
        border = BorderStroke(1.dp, SlateBorder),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Icon(
                imageVector = if (row.expanded) Icons.Default.ExpandMore else Icons.AutoMirrored.Filled.KeyboardArrowRight,
                contentDescription = null,
                modifier = Modifier.size(18.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Icon(Icons.Default.Folder, contentDescription = null, modifier = Modifier.size(18.dp), tint = SkyAccent)
            Text(
                text = row.name,
                style = MaterialTheme.typography.bodySmall,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(
                text = "${row.stats.total}",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (row.stats.unrated > 0) {
                Surface(
                    shape = MaterialTheme.shapes.small,
                    color = AmberWarn.copy(alpha = 0.2f),
                ) {
                    Text(
                        text = String.format(Locale.ROOT, strings.songs.songsUnratedBadgeFmt, row.stats.unrated),
                        style = MaterialTheme.typography.labelSmall,
                        color = AmberWarn,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                    )
                }
            }
            IconButton(
                onClick = onRateFolder,
                enabled = row.stats.total > 0,
                modifier = Modifier.size(34.dp),
            ) {
                Icon(
                    Icons.Default.Star,
                    contentDescription = strings.songs.songsRateFolder,
                    modifier = Modifier.size(18.dp),
                    tint = if (row.stats.unrated > 0) AmberWarn else SkyAccent,
                )
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun SongEntryListRow(
    strings: AppStrings,
    row: VisibleSongRow.SongRow,
    isPlayingPreview: Boolean,
    queueFull: Boolean,
    onTogglePreview: () -> Unit,
    onOpenDetails: () -> Unit,
    onOpenRate: () -> Unit,
    onQueue: () -> Unit,
) {
    val haptics = LocalHapticFeedback.current
    val e = row.entry
    val lvl = displayRatingLevel(e)
    val dur = formatSongDuration(e.durationSec)
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = (row.depth * 14).dp),
        shape = MaterialTheme.shapes.small,
        color = if (isPlayingPreview) SkyAccent.copy(alpha = 0.14f) else SlateBg,
        border = BorderStroke(1.dp, if (isPlayingPreview) SkyAccent else SlateBorder),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 6.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            IconButton(onClick = onTogglePreview, modifier = Modifier.size(34.dp)) {
                Icon(
                    if (isPlayingPreview) Icons.Default.Pause else Icons.Default.PlayArrow,
                    contentDescription = if (isPlayingPreview) strings.songs.songsPreviewPause else strings.songs.songsPreviewPlay,
                    modifier = Modifier.size(18.dp),
                    tint = if (isPlayingPreview) SkyAccent else MaterialTheme.colorScheme.onSurface,
                )
            }
            Column(
                modifier = Modifier
                    .weight(1f)
                    .combinedClickable(
                        onClick = onOpenDetails,
                        onLongClick = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onOpenDetails()
                        },
                    )
                    .padding(horizontal = 2.dp),
            ) {
                Text(
                    text = e.title,
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.Medium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    when {
                        lvl < 0 -> Text(
                            text = "\uD83D\uDC4E",
                            style = MaterialTheme.typography.labelSmall,
                            color = RoseErr,
                        )

                        lvl > 0 -> Text(
                            text = "\uD83D\uDC4D$lvl",
                            style = MaterialTheme.typography.labelSmall,
                            color = EmeraldOk,
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                    if (dur.isNotEmpty()) {
                        Text(
                            text = dur,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    if (e.playCount > 0) {
                        Text(
                            text = "${e.playCount}×",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
            IconButton(onClick = onOpenRate, modifier = Modifier.size(32.dp)) {
                Icon(
                    Icons.Default.Star,
                    contentDescription = strings.songs.songsRateBtn,
                    modifier = Modifier.size(16.dp),
                    tint = when {
                        lvl > 0 -> EmeraldOk
                        lvl < 0 -> RoseErr
                        else -> MaterialTheme.colorScheme.onSurfaceVariant
                    },
                )
            }
            IconButton(onClick = onOpenDetails, modifier = Modifier.size(32.dp)) {
                Icon(
                    Icons.Default.Info,
                    contentDescription = strings.songs.songsDetailsBtn,
                    modifier = Modifier.size(16.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            FilledTonalIconButton(
                onClick = onQueue,
                enabled = !queueFull,
                modifier = Modifier.size(32.dp),
            ) {
                Icon(
                    Icons.AutoMirrored.Filled.PlaylistAdd,
                    contentDescription = strings.queueNow,
                    modifier = Modifier.size(16.dp),
                )
            }
        }
    }
}
