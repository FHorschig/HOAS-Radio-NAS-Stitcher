package com.friedrichhauser.radio.ui

import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.QueueMusic
import androidx.compose.material.icons.filled.FastForward
import androidx.compose.material.icons.filled.LibraryMusic
import androidx.compose.material.icons.filled.MusicNote
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Radio
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.SystemUpdate
import androidx.compose.material.icons.filled.ThumbDown
import androidx.compose.material.icons.filled.ThumbUp
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.friedrichhauser.radio.R
import com.friedrichhauser.radio.core.AppContainer
import com.friedrichhauser.radio.i18n.AppStrings
import com.friedrichhauser.radio.i18n.Strings
import com.friedrichhauser.radio.media.loadSongDetails
import com.friedrichhauser.radio.playback.CrossfadeMath
import com.friedrichhauser.radio.playback.PlaybackUiState
import com.friedrichhauser.radio.playback.SongPreviewPlayer
import com.friedrichhauser.radio.playback.UiStreamState
import com.friedrichhauser.radio.playback.VoteVisuals
import com.friedrichhauser.radio.ui.theme.AmberWarn
import com.friedrichhauser.radio.ui.theme.EmeraldOk
import com.friedrichhauser.radio.ui.theme.RoseErr
import com.friedrichhauser.radio.ui.theme.SkyAccent
import com.friedrichhauser.radio.ui.theme.SlateBg
import com.friedrichhauser.radio.ui.theme.SlateBorder
import com.friedrichhauser.radio.ui.theme.SlateSurface
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import uniffi.radio_core.CoreException
import uniffi.radio_core.FadeSettings
import uniffi.radio_core.ProgramDetail
import uniffi.radio_core.ProgramSlotInput
import uniffi.radio_core.ProgramUpdateInput
import uniffi.radio_core.ProgramsList
import uniffi.radio_core.Source
import uniffi.radio_core.SourceType

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RadioApp(container: AppContainer) {
    val context = LocalContext.current
    val core = container.core
    val engine = container.playbackEngine
    val library = container.library
    val updater = container.updater
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }

    val playbackState by engine.uiState.collectAsState()
    val upcomingState by engine.upcoming.collectAsState()
    val manualQueueCount by engine.manualQueueCount.collectAsState()
    val previewPlayer = remember(context, engine) {
        SongPreviewPlayer(
            context = context,
            onPauseRadio = { engine.pauseForPreview() },
            onResumeRadio = { engine.resumeAfterPreview() },
        )
    }
    val previewState by previewPlayer.state.collectAsState()
    DisposableEffect(previewPlayer) {
        onDispose { previewPlayer.release() }
    }

    var lang by remember { mutableStateOf("de") }
    var selectedTab by remember { mutableIntStateOf(0) }
    var programsList by remember { mutableStateOf<ProgramsList?>(null) }
    var sources by remember { mutableStateOf<List<Source>>(emptyList()) }
    var editingProgram by remember { mutableStateOf<ProgramDetail?>(null) }
    var fadeSettings by remember {
        mutableStateOf(
            FadeSettings(
                crossfadeMs = CrossfadeMath.DEFAULT_CROSSFADE_MS,
                sameSourceCrossfadeMs = CrossfadeMath.DEFAULT_CROSSFADE_MS,
            )
        )
    }
    var showUpcoming by remember { mutableStateOf(false) }
    var showQueueNow by remember { mutableStateOf(false) }
    var returnToUpcomingAfterQueueNow by remember { mutableStateOf(false) }
    var showUpdateDialog by remember { mutableStateOf(false) }
    var pendingExportProgramId by remember { mutableStateOf<String?>(null) }
    var pendingExportSources by remember { mutableStateOf(false) }
    var editorDirty by remember { mutableStateOf(false) }
    var editorBuildSaveInput by remember { mutableStateOf<(() -> ProgramUpdateInput?)?>(null) }
    var settingsDirty by remember { mutableStateOf(false) }
    var settingsBuildSaveInput by remember { mutableStateOf<(() -> FadeSettings)?>(null) }
    var pendingNavAction by remember { mutableStateOf<(() -> Unit)?>(null) }
    var savingAndLeaving by remember { mutableStateOf(false) }
    var preselectedContentParentId by remember { mutableStateOf<String?>(null) }
    var pendingQuickSlot by remember { mutableStateOf<ProgramSlotInput?>(null) }

    val strings = Strings.forLang(lang)

    fun showError(err: Throwable) {
        val msg = when (err) {
            is CoreException.InUse -> strings.errorSourceInUse
            is CoreException.Validation -> if (err.code == "cannot_delete_last_program") {
                strings.errorLastProgram
            } else {
                err.detail
            }

            else -> err.message ?: "Error"
        }
        scope.launch { snackbar.showSnackbar(msg) }
    }

    val errorHandlerRef = remember { arrayOfNulls<(Throwable) -> Unit>(1) }
    errorHandlerRef[0] = ::showError
    val refreshCatalogRef = remember { arrayOfNulls<() -> Unit>(1) }
    val cacheUi = rememberPodcastCacheUiController(
        core = core,
        engine = engine,
        strings = strings,
        snackbar = snackbar,
        scope = scope,
        onShowError = { errorHandlerRef[0]?.invoke(it) },
        onRefreshCatalog = { refreshCatalogRef[0]?.invoke() },
    )
    val trackSongDetails = rememberTrackSongDetailsController(
        core = core,
        library = library,
        engine = engine,
        previewPlayer = previewPlayer,
        snackbar = snackbar,
        scope = scope,
        strings = strings,
        sources = sources,
    )

    fun requestTabChange(targetTab: Int, onProceed: () -> Unit = { selectedTab = targetTab }) {
        val blockedByEditor = selectedTab == 1 && targetTab != 1 && editorDirty
        val blockedBySettings = selectedTab == 4 && targetTab != 4 && settingsDirty
        if (blockedByEditor || blockedBySettings) {
            pendingNavAction = onProceed
        } else {
            onProceed()
        }
    }

    BackHandler(
        enabled = (selectedTab == 1 || selectedTab == 4) &&
            !showUpcoming &&
            !showQueueNow &&
            !showUpdateDialog &&
            trackSongDetails.target == null
    ) {
        requestTabChange(0)
    }

    fun reloadAll(selectProgramId: String? = null) {
        scope.launch {
            val loadedLang = withContext(Dispatchers.IO) {
                runCatching { core.getLanguage() }.getOrDefault("de")
            }
            val loadedProgs = withContext(Dispatchers.IO) {
                runCatching { core.listPrograms() }.getOrNull()
            }
            val loadedSources = withContext(Dispatchers.IO) {
                runCatching { core.listSources() }.getOrDefault(emptyList())
            }
            val loadedFades = withContext(Dispatchers.IO) {
                runCatching { core.getFadeSettings() }.getOrNull()
            }
            val loadedAutoDel = withContext(Dispatchers.IO) {
                runCatching { core.getAutoDeletePlayedEpisodes() }.getOrDefault(false)
            }
            val loadedCacheEps = withContext(Dispatchers.IO) {
                runCatching { core.listCachedPodcastEpisodes() }.getOrDefault(emptyList())
            }
            val targetId = selectProgramId
                ?: editingProgram?.id
                ?: loadedProgs?.activeProgramId
            val loadedDetail = targetId?.let { pid ->
                withContext(Dispatchers.IO) {
                    runCatching { core.getProgram(pid) }.getOrNull()
                }
            }
            lang = loadedLang
            programsList = loadedProgs
            sources = loadedSources
            editingProgram = loadedDetail
            if (loadedFades != null) fadeSettings = loadedFades
            cacheUi.applyLoaded(loadedAutoDel, loadedCacheEps)
        }
    }

    refreshCatalogRef[0] = { reloadAll() }

    LaunchedEffect(Unit) {
        reloadAll()
    }

    LaunchedEffect(selectedTab) {
        if (selectedTab != 5) {
            previewPlayer.stop(restoreRadio = true)
        }
        if (selectedTab == 4) {
            cacheUi.refreshFromDb()
        }
        if (selectedTab == 5) {
            engine.refreshManualQueueCount()
        }
    }

    val exportLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("application/json"),
    ) { uri: Uri? ->
        val progId = pendingExportProgramId
        val exportSources = pendingExportSources
        pendingExportProgramId = null
        pendingExportSources = false
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            runCatching {
                val json = withContext(Dispatchers.IO) {
                    if (exportSources) core.exportSourcesJson() else core.exportConfigJson(progId)
                }
                withContext(Dispatchers.IO) {
                    context.contentResolver.openOutputStream(uri)?.use { out ->
                        out.write(json.toByteArray(Charsets.UTF_8))
                    } ?: error("Cannot open output file")
                }
            }.onSuccess {
                snackbar.showSnackbar(strings.exportSaved)
            }.onFailure(::showError)
        }
    }

    val importLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            runCatching {
                val raw = withContext(Dispatchers.IO) {
                    context.contentResolver.openInputStream(uri)?.bufferedReader(Charsets.UTF_8)
                        ?.use { it.readText() } ?: error("Cannot read file")
                }
                withContext(Dispatchers.IO) { core.importConfigJson(raw) }
            }.onSuccess { res ->
                reloadAll()
                engine.onProgramOrConfigChanged()
                val skipped = if (res.slotsSkipped > 0u) " · ${res.slotsSkipped} ${strings.importSkippedSlotsLabel}" else ""
                snackbar.showSnackbar(
                    "${strings.importDoneLabel}: +${res.sourcesCreated} src (${res.sourcesDeduplicated} dedup) · +${res.contentsCreated} cnt (${res.contentsDeduplicated} dedup) · +${res.programsCreated}/~${res.programsUpdated}$skipped"
                )
            }.onFailure(::showError)
        }
    }

    val openUpcoming: () -> Unit = {
        showUpcoming = true
        scope.launch { engine.refreshUpcoming() }
    }

    Scaffold(
        containerColor = SlateBg,
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                colors = TopAppBarDefaults.topAppBarColors(containerColor = SlateSurface),
                title = {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Image(
                            painter = painterResource(id = R.drawable.app_logo),
                            contentDescription = null,
                            contentScale = ContentScale.Crop,
                            modifier = Modifier
                                .size(34.dp)
                                .clip(RoundedCornerShape(8.dp)),
                        )
                        Column {
                            Text(
                                text = strings.appTitle,
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (playbackState.activeProgramName.isNotBlank()) {
                                Text(
                                    text = playbackState.activeProgramName,
                                    style = MaterialTheme.typography.labelSmall,
                                    color = SkyAccent,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    }
                },
                actions = {
                    IconButton(onClick = openUpcoming) {
                        Icon(
                            Icons.AutoMirrored.Filled.QueueMusic,
                            contentDescription = strings.upcomingBtn,
                        )
                    }
                    IconButton(onClick = { showUpdateDialog = true }) {
                        Icon(
                            Icons.Default.SystemUpdate,
                            contentDescription = strings.updateTitle,
                        )
                    }
                    IconButton(onClick = {
                        val nextLang = if (lang == "de") "en" else "de"
                        scope.launch {
                            withContext(Dispatchers.IO) { core.setLanguage(nextLang) }
                            lang = nextLang
                        }
                    }) {
                        Image(
                            painter = painterResource(
                                id = if (lang == "de") R.drawable.ic_flag_de else R.drawable.ic_flag_en,
                            ),
                            contentDescription = strings.switchLanguage,
                            contentScale = ContentScale.Crop,
                            modifier = Modifier
                                .size(width = 24.dp, height = 16.dp)
                                .clip(RoundedCornerShape(3.dp))
                                .border(0.75.dp, Color.White.copy(alpha = 0.25f), RoundedCornerShape(3.dp)),
                        )
                    }
                },
            )
        },
        bottomBar = {
            Column {
                NowPlayingBar(
                    strings = strings,
                    state = playbackState,
                    onOpenUpcoming = openUpcoming,
                    onTogglePause = {
                        if (playbackState.state != UiStreamState.PLAYING &&
                            playbackState.state != UiStreamState.CONNECTING
                        ) {
                            previewPlayer.stop(restoreRadio = false)
                        }
                        engine.togglePause()
                    },
                    onStop = { engine.stopPlayback() },
                    onSkip = { engine.skipCurrent() },
                    onSkipSlot = { engine.skipSlot() },
                    onVote = { v -> engine.voteCurrent(v) },
                )
                NavigationBar(containerColor = SlateSurface) {
                    NavigationBarItem(
                        selected = selectedTab == 0,
                        onClick = { requestTabChange(0) },
                        icon = { Icon(Icons.Default.Radio, contentDescription = null) },
                        label = {
                            Text(
                                strings.tabPrograms,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                    )
                    NavigationBarItem(
                        selected = selectedTab == 5,
                        onClick = { requestTabChange(5) },
                        icon = { Icon(Icons.Default.MusicNote, contentDescription = null) },
                        label = {
                            Text(
                                strings.tabSongs,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                    )
                    NavigationBarItem(
                        selected = selectedTab == 2,
                        onClick = { requestTabChange(2) },
                        icon = { Icon(Icons.Default.Tune, contentDescription = null) },
                        label = {
                            Text(
                                strings.tabContent,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                    )
                    NavigationBarItem(
                        selected = selectedTab == 3,
                        onClick = { requestTabChange(3) },
                        icon = { Icon(Icons.Default.LibraryMusic, contentDescription = null) },
                        label = {
                            Text(
                                strings.tabSources,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                    )
                    NavigationBarItem(
                        selected = selectedTab == 4,
                        onClick = { requestTabChange(4) },
                        icon = { Icon(Icons.Default.Settings, contentDescription = null) },
                        label = {
                            Text(
                                strings.tabSettings,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                    )
                }
            }
        },
    ) { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            when (selectedTab) {
                0 -> ProgramsScreen(
                    strings = strings,
                    programsList = programsList,
                    sources = sources,
                    onActivate = { pid ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.setActiveProgramId(pid) }
                            }.onSuccess {
                                reloadAll(pid)
                                engine.onProgramOrConfigChanged()
                            }.onFailure(::showError)
                        }
                    },
                    onEdit = { pid ->
                        reloadAll(pid)
                        selectedTab = 1
                    },
                    onCreate = { input ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.createProgram(input) }
                            }.onSuccess { created ->
                                reloadAll(created.id)
                                selectedTab = 1
                            }.onFailure(::showError)
                        }
                    },
                    onDelete = { pid ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.deleteProgram(pid) }
                            }.onSuccess { switched ->
                                reloadAll()
                                if (switched) engine.onProgramOrConfigChanged()
                            }.onFailure(::showError)
                        }
                    },
                    onExportProgram = { prog ->
                        pendingExportProgramId = prog.id
                        pendingExportSources = false
                        val safe = prog.name.lowercase().replace(Regex("[^a-z0-9]+"), "-").trim('-')
                        exportLauncher.launch("radio-${safe.ifBlank { "program" }}.json")
                    },
                    onImportJson = {
                        importLauncher.launch(arrayOf("application/json", "text/plain", "*/*"))
                    },
                    onOpenQueueNow = {
                        returnToUpcomingAfterQueueNow = false
                        engine.refreshManualQueueCount()
                        showQueueNow = true
                        scope.launch { engine.refreshUpcoming() }
                    },
                )

                1 -> ProgramEditorScreen(
                    strings = strings,
                    program = editingProgram,
                    sources = sources,
                    pendingQuickSlot = pendingQuickSlot,
                    onConsumeQuickSlot = { pendingQuickSlot = null },
                    onBack = { requestTabChange(0) },
                    onDirtyStateChanged = { dirty, buildInput ->
                        editorDirty = dirty
                        editorBuildSaveInput = buildInput
                    },
                    onSave = { pid, updateInput ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.updateProgram(pid, updateInput) }
                            }.onSuccess { saved ->
                                editingProgram = saved
                                editorDirty = false
                                reloadAll(saved.id)
                                engine.onProgramOrConfigChanged()
                                snackbar.showSnackbar(strings.savedMsg)
                            }.onFailure(::showError)
                        }
                    },
                )

                2 -> ContentScreen(
                    strings = strings,
                    allSources = sources,
                    preselectedParentId = preselectedContentParentId,
                    onConsumePreselectedParent = { preselectedContentParentId = null },
                    onCreate = { input ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.createSource(input) }
                            }.onSuccess { saved ->
                                reloadAll()
                                engine.onProgramOrConfigChanged()
                                engine.schedulePodcastContentCache(saved)
                                snackbar.showSnackbar(strings.savedMsg)
                            }.onFailure(::showError)
                        }
                    },
                    onUpdate = { sid, input ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.updateSource(sid, input) }
                            }.onSuccess { saved ->
                                reloadAll()
                                engine.onProgramOrConfigChanged()
                                engine.schedulePodcastContentCache(saved)
                                snackbar.showSnackbar(strings.savedMsg)
                            }.onFailure(::showError)
                        }
                    },
                    onDelete = { sid ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.deleteSource(sid) }
                            }.onSuccess {
                                reloadAll()
                                engine.onProgramOrConfigChanged()
                            }.onFailure(::showError)
                        }
                    },
                    onFetchEpisodes = { src, bypass -> engine.fetchEpisodesForSource(src, bypass) },
                    onListFiles = { src, force -> engine.listFilesForSource(src, force) },
                    onQuickAddToSchedule = { content ->
                        if (editingProgram == null) {
                            reloadAll(programsList?.activeProgramId)
                        }
                        pendingQuickSlot = buildQuickSlotFromContent(
                            content = content,
                            sortOrder = editingProgram?.slots?.size ?: 0,
                        )
                        selectedTab = 1
                    },
                    onPrecacheContent = { content ->
                        cacheUi.precacheContent(content)
                    },
                )

                5 -> SongsScreen(
                    strings = strings,
                    sources = sources,
                    defaultSourceId = remember(sources, editingProgram) {
                        val rootMap = sources.associateBy { it.id }
                        editingProgram?.sourceIds?.firstNotNullOfOrNull { sid ->
                            val src = rootMap[sid] ?: return@firstNotNullOfOrNull null
                            if (src.sourceType != SourceType.FILE) return@firstNotNullOfOrNull null
                            val pid = src.parentSourceId
                            if (pid != null) rootMap[pid]?.id else src.id
                        }
                    },
                    manualQueueCount = manualQueueCount,
                    previewState = previewState,
                    onScanFiles = { src, force -> library.scanFolder(src.path, forceRefresh = force) },
                    onLoadCachedDurations = { files -> library.getDurations(files, probeMissingLimit = 0) },
                    onLoadVotes = { withContext(Dispatchers.IO) { runCatching { core.listVotes(null) }.getOrDefault(emptyList()) } },
                    onLoadPlayStats = { withContext(Dispatchers.IO) { runCatching { core.listMusicPlayStats() }.getOrDefault(emptyList()) } },
                    onLoadDetails = { src, file -> loadSongDetails(context, core, src, file) },
                    onRateSong = { src, fp, lvl ->
                        withContext(Dispatchers.IO) {
                            runCatching { core.setVoteLevel(fp, src.id, lvl) }
                        }.also { if (it.isSuccess) engine.syncCurrentVoteFromCore() }
                    },
                    onRateFolder = { src, paths, lvl, overwriteRated ->
                        withContext(Dispatchers.IO) {
                            runCatching { core.rateFolderFiles(paths, src.id, lvl, overwriteRated) }
                        }.also { if (it.isSuccess) engine.syncCurrentVoteFromCore() }
                    },
                    onTogglePreview = { src, file, title ->
                        previewPlayer.playOrToggle(src.id, file.relPath, title, file.contentUri)
                    },
                    onSeekPreview = { posMs -> previewPlayer.seekTo(posMs) },
                    onStopPreview = { previewPlayer.stop(restoreRadio = true) },
                    onQueueSong = { item -> engine.enqueueManualItem(item) },
                    onMessage = { msg -> scope.launch { snackbar.showSnackbar(msg) } },
                    activeTrackVote = playbackState.filePath?.let {
                        Triple(it, playbackState.currentVote, playbackState.currentLikeCount)
                    },
                    onLoadSingleVote = { fp ->
                        withContext(Dispatchers.IO) {
                            runCatching { core.getVoteState(fp) }.getOrNull()
                        }
                    },
                )

                4 -> SettingsScreen(
                    strings = strings,
                    fadeSettings = fadeSettings,
                    onDirtyStateChanged = { dirty, buildInput ->
                        settingsDirty = dirty
                        settingsBuildSaveInput = buildInput
                    },
                    onSave = { updated ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.setFadeSettings(updated) }
                            }.onSuccess { saved ->
                                fadeSettings = saved
                                engine.onFadeSettingsChanged(saved)
                                settingsDirty = false
                                snackbar.showSnackbar(strings.savedMsg)
                            }.onFailure(::showError)
                        }
                    },
                    autoDeletePlayed = cacheUi.autoDeletePlayed,
                    cachedCount = cacheUi.cachedCount,
                    cachedTotalBytes = cacheUi.cachedTotalBytes,
                    onToggleAutoDelete = cacheUi::toggleAutoDelete,
                    onOpenClearCache = cacheUi::openClearCache,
                )

                else -> SourcesScreen(
                    strings = strings,
                    sources = sources,
                    formatFolderLabel = { uri -> library.formatTreeLabel(uri) },
                    onPersistFolderUri = { uri -> library.takePersistentPermission(uri) },
                    onCreate = { input ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.createSource(input) }
                            }.onSuccess {
                                reloadAll()
                                snackbar.showSnackbar(strings.savedMsg)
                            }.onFailure(::showError)
                        }
                    },
                    onUpdate = { sid, input ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) { core.updateSource(sid, input) }
                            }.onSuccess {
                                if (input.sourceType == SourceType.FILE) {
                                    library.invalidateFolder(input.path)
                                }
                                reloadAll()
                                engine.onProgramOrConfigChanged()
                                snackbar.showSnackbar(strings.savedMsg)
                            }.onFailure(::showError)
                        }
                    },
                    onDelete = { sid ->
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) {
                                    container.podcastCache.deleteSourceWithCache(sid)
                                }
                            }.onSuccess {
                                reloadAll()
                            }.onFailure(::showError)
                        }
                    },
                    onTestSource = { src -> engine.testSource(src) },
                    onRescanSource = { src ->
                        engine.rescanFolderSource(src).also { (_, count) ->
                            scope.launch {
                                snackbar.showSnackbar(
                                    "${strings.rescanDone}: $count ${strings.audioFilesUnit}"
                                )
                            }
                        }
                    },
                    onCreateContentForSource = { src ->
                        preselectedContentParentId = src.id
                        selectedTab = 2
                    },
                    onExportSources = {
                        pendingExportProgramId = null
                        pendingExportSources = true
                        exportLauncher.launch("radio-sources.json")
                    },
                )
            }
        }
    }

    if (showUpcoming) {
        UpcomingSheet(
            strings = strings,
            projection = upcomingState,
            onDismiss = { showUpcoming = false },
            onOpenQueueNow = {
                showUpcoming = false
                returnToUpcomingAfterQueueNow = true
                engine.refreshManualQueueCount()
                showQueueNow = true
            },
            onReshuffle = { engine.reshuffleUpcoming() },
            onRestoreSkipped = { engine.restoreSkippedSlots() },
            onPlayNext = { e ->
                val fp = e.filePath ?: return@UpcomingSheet
                val di = e.deckIndex ?: return@UpcomingSheet
                engine.moveUpcoming(e.sourceId, fp, di, 0)
            },
            onMoveUp = { e ->
                val fp = e.filePath ?: return@UpcomingSheet
                val di = e.deckIndex ?: return@UpcomingSheet
                engine.moveUpcoming(e.sourceId, fp, di, (di - 1).coerceAtLeast(0))
            },
            onMoveDown = { e ->
                val fp = e.filePath ?: return@UpcomingSheet
                val di = e.deckIndex ?: return@UpcomingSheet
                engine.moveUpcoming(e.sourceId, fp, di, di + 1)
            },
            onRemove = { e ->
                val mid = e.manualId
                if (e.isManual && mid != null) {
                    engine.removeManualItem(mid)
                    return@UpcomingSheet
                }
                val fp = e.filePath ?: return@UpcomingSheet
                val di = e.deckIndex ?: return@UpcomingSheet
                engine.removeUpcoming(e.sourceId, fp, di)
            },
            onSkipSlot = { e ->
                val sid = e.slotId ?: return@UpcomingSheet
                val ws = e.slotWindowStart ?: return@UpcomingSheet
                engine.skipFutureSlot(sid, ws)
            },
            onLongPressSong = { entry ->
                trackSongTargetFromUpcoming(entry)?.let(trackSongDetails::open)
            },
        )
    }

    if (showQueueNow) {
        QueueNowSheet(
            strings = strings,
            manualCount = manualQueueCount,
            onLoadCatalog = { bypass -> engine.loadQueueCatalog(bypass) },
            onQueueItem = { item -> engine.enqueueManualItem(item) },
            onDismiss = {
                showQueueNow = false
                if (returnToUpcomingAfterQueueNow) {
                    returnToUpcomingAfterQueueNow = false
                    showUpcoming = true
                    scope.launch { engine.refreshUpcoming() }
                }
            },
            onLongPressSong = { item ->
                trackSongTargetFromQueueItem(item)?.let(trackSongDetails::open)
            },
        )
    }

    TrackSongDetailsHost(
        controller = trackSongDetails,
        strings = strings,
        previewState = previewState,
        manualQueueCount = manualQueueCount,
    )

    if (showUpdateDialog) {
        UpdateDialog(
            strings = strings,
            updater = updater,
            onDismiss = { showUpdateDialog = false },
        )
    }

    pendingNavAction?.let { proceed ->
        val prog = editingProgram
        val buildInput = editorBuildSaveInput
        val saveSettingsInput = settingsBuildSaveInput
        val isFromSettings = selectedTab == 4
        val canSaveAndLeave = if (isFromSettings) {
            saveSettingsInput != null
        } else {
            prog != null && buildInput != null
        }
        UnsavedChangesDialog(
            strings = strings,
            saving = savingAndLeaving,
            onStay = { pendingNavAction = null },
            onDiscard = {
                pendingNavAction = null
                if (isFromSettings) {
                    settingsDirty = false
                    settingsBuildSaveInput = null
                } else {
                    editorDirty = false
                    editorBuildSaveInput = null
                }
                proceed()
            },
            onSaveAndLeave = if (canSaveAndLeave) {
                {
                    if (!savingAndLeaving) {
                        if (isFromSettings) {
                            val newFades = saveSettingsInput!!()
                            savingAndLeaving = true
                            scope.launch {
                                runCatching {
                                    withContext(Dispatchers.IO) { core.setFadeSettings(newFades) }
                                }.onSuccess { saved ->
                                    fadeSettings = saved
                                    engine.onFadeSettingsChanged(saved)
                                    settingsDirty = false
                                    settingsBuildSaveInput = null
                                    pendingNavAction = null
                                    savingAndLeaving = false
                                    proceed()
                                    snackbar.showSnackbar(strings.savedMsg)
                                }.onFailure { err ->
                                    pendingNavAction = null
                                    savingAndLeaving = false
                                    showError(err)
                                }
                            }
                        } else {
                            val updateInput = buildInput!!()
                            if (updateInput != null) {
                                savingAndLeaving = true
                                scope.launch {
                                    runCatching {
                                        withContext(Dispatchers.IO) {
                                            core.updateProgram(prog!!.id, updateInput)
                                        }
                                    }.onSuccess { saved ->
                                        editingProgram = saved
                                        reloadAll(saved.id)
                                        engine.onProgramOrConfigChanged()
                                        editorDirty = false
                                        editorBuildSaveInput = null
                                        pendingNavAction = null
                                        savingAndLeaving = false
                                        proceed()
                                        snackbar.showSnackbar(strings.savedMsg)
                                    }.onFailure { err ->
                                        pendingNavAction = null
                                        savingAndLeaving = false
                                        showError(err)
                                    }
                                }
                            }
                        }
                    }
                }
            } else {
                null
            },
        )
    }
}

private fun formatPlaybackClock(elapsedSec: Double, durationSec: Double?, liveLabel: String): String {
    if (durationSec == null || durationSec <= 0.0) return liveLabel
    val el = elapsedSec.toInt().coerceAtLeast(0)
    val dur = durationSec.toInt().coerceAtLeast(0)
    return "%d:%02d / %d:%02d".format(el / 60, el % 60, dur / 60, dur % 60)
}

@Composable
private fun NowPlayingIconButton(
    onClick: () -> Unit,
    enabled: Boolean,
    content: @Composable () -> Unit,
) {
    val guard = if (!enabled) {
        Modifier.clickable(
            interactionSource = remember { MutableInteractionSource() },
            indication = null,
            onClick = {},
        )
    } else {
        Modifier
    }
    Box(modifier = guard) {
        IconButton(onClick = onClick, enabled = enabled, content = content)
    }
}

@Composable
private fun NowPlayingBar(
    strings: AppStrings,
    state: PlaybackUiState,
    onOpenUpcoming: () -> Unit,
    onTogglePause: () -> Unit,
    onStop: () -> Unit,
    onSkip: () -> Unit,
    onSkipSlot: () -> Unit,
    onVote: (Int) -> Unit,
) {
    Card(
        onClick = onOpenUpcoming,
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 6.dp),
        colors = CardDefaults.cardColors(containerColor = SlateSurface),
        border = BorderStroke(1.dp, SlateBorder),
    ) {
        Column(modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                val statusLabel = when (state.state) {
                    UiStreamState.IDLE -> strings.statusIdle
                    UiStreamState.CONNECTING -> strings.statusConnecting
                    UiStreamState.PLAYING -> strings.statusPlaying
                    UiStreamState.PAUSED -> strings.statusPaused
                    UiStreamState.ERROR -> strings.statusError
                }
                val statusColor = when (state.state) {
                    UiStreamState.PLAYING -> EmeraldOk
                    UiStreamState.ERROR -> RoseErr
                    UiStreamState.CONNECTING, UiStreamState.PAUSED -> AmberWarn
                    UiStreamState.IDLE -> MaterialTheme.colorScheme.onSurfaceVariant
                }
                Text(
                    text = buildString {
                        append(statusLabel)
                        state.source?.name?.takeIf { it.isNotBlank() }?.let { append(" · $it") }
                        state.slotMatch?.let { append(" · ${it.slot.name}") }
                        if (state.onFallback) append(" · ${strings.fallbackBadge}")
                    },
                    style = MaterialTheme.typography.labelSmall,
                    color = statusColor,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (state.isActive) {
                    Text(
                        text = formatPlaybackClock(
                            state.elapsedSec,
                            state.durationSec,
                            strings.upcomingLiveBadge,
                        ),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            Spacer(Modifier.height(2.dp))
            Text(
                text = state.title.ifBlank { state.activeProgramName.ifBlank { strings.statusIdle } },
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )

            Spacer(Modifier.height(6.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                val showPause = state.state == UiStreamState.PLAYING || state.state == UiStreamState.CONNECTING
                FilledIconButton(onClick = onTogglePause) {
                    Icon(
                        imageVector = if (showPause) Icons.Default.Pause else Icons.Default.PlayArrow,
                        contentDescription = when {
                            showPause -> strings.pause
                            state.isPaused -> strings.resume
                            else -> strings.play
                        },
                    )
                }

                NowPlayingIconButton(
                    onClick = onStop,
                    enabled = state.isActive,
                ) {
                    Icon(
                        Icons.Default.Stop,
                        contentDescription = strings.stop,
                    )
                }

                NowPlayingIconButton(
                    onClick = onSkip,
                    enabled = state.canSkip,
                ) {
                    Icon(
                        Icons.Default.SkipNext,
                        contentDescription = if (state.canSkipSong) strings.skipSong else strings.skip,
                    )
                }

                if (state.canSkipSlot && state.canSkipSong) {
                    IconButton(onClick = onSkipSlot) {
                        Icon(
                            Icons.Default.FastForward,
                            contentDescription = strings.skipSlot,
                            tint = AmberWarn,
                        )
                    }
                }

                Spacer(Modifier.weight(1f))

                val thumbScale by animateFloatAsState(
                    targetValue = VoteVisuals.thumbUpScale(state.currentVote, state.currentHotness),
                    label = "thumbUpScale",
                )
                NowPlayingIconButton(
                    onClick = { onVote(VoteVisuals.nextLikeVote()) },
                    enabled = state.canVote,
                ) {
                    Icon(
                        Icons.Default.ThumbUp,
                        contentDescription = strings.voteUp,
                        modifier = Modifier.graphicsLayer(scaleX = thumbScale, scaleY = thumbScale),
                        tint = when {
                            !state.canVote -> MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.35f)
                            state.currentVote == 1 -> EmeraldOk
                            else -> MaterialTheme.colorScheme.onSurfaceVariant
                        },
                    )
                }
                NowPlayingIconButton(
                    onClick = { onVote(VoteVisuals.nextDislikeVote(state.currentVote)) },
                    enabled = state.canVote,
                ) {
                    Icon(
                        Icons.Default.ThumbDown,
                        contentDescription = strings.voteDown,
                        tint = when {
                            !state.canVote -> MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.35f)
                            state.currentVote == -1 -> RoseErr
                            else -> MaterialTheme.colorScheme.onSurfaceVariant
                        },
                    )
                }
            }

            if (state.errorCode != null) {
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "${state.errorCode}${state.errorDetail?.let { ": $it" }.orEmpty()}",
                    style = MaterialTheme.typography.labelSmall,
                    color = RoseErr,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            } else if (state.statusNoteCode == "no_eligible_episodes") {
                Spacer(Modifier.height(4.dp))
                Text(
                    text = strings.noteNoEligibleEpisodes,
                    style = MaterialTheme.typography.labelSmall,
                    color = AmberWarn,
                )
            } else if (state.statusNoteCode == "outside_window") {
                Spacer(Modifier.height(4.dp))
                Text(
                    text = strings.noteOutsideWindow,
                    style = MaterialTheme.typography.labelSmall,
                    color = AmberWarn,
                )
            }
        }
    }
}
