package com.fhorschig.radioprogram.ui

import android.app.Activity
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.playback.PlaybackEngine
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import uniffi.radio_core.CachedPodcastEpisode
import uniffi.radio_core.RadioCore
import uniffi.radio_core.Source
import java.util.Locale

@Stable
class PodcastCacheUiController(
    private val core: RadioCore,
    private val engine: PlaybackEngine,
    private val scope: CoroutineScope,
    private val snackbar: SnackbarHostState,
    private val getStrings: () -> AppStrings,
    private val onError: (Throwable) -> Unit,
    private val onOpenActivity: () -> Unit,
) {
    var autoDeletePlayed by mutableStateOf(false)
        private set
    var cachedCount by mutableIntStateOf(0)
        private set
    var cachedTotalBytes by mutableLongStateOf(0L)
        private set

    fun applyLoaded(autoDelete: Boolean, episodes: List<CachedPodcastEpisode>) {
        autoDeletePlayed = autoDelete
        cachedCount = episodes.size
        cachedTotalBytes = episodes.sumOf { it.fileSizeBytes }
    }

    suspend fun refreshFromDb() {
        val loadedAutoDel = withContext(Dispatchers.IO) {
            runCatching { core.getAutoDeletePlayedEpisodes() }
                .onFailure { if (it is CancellationException) throw it }
                .getOrDefault(false)
        }
        val loadedEps = withContext(Dispatchers.IO) {
            runCatching { core.listCachedPodcastEpisodes() }
                .onFailure { if (it is CancellationException) throw it }
                .getOrDefault(emptyList())
        }
        applyLoaded(loadedAutoDel, loadedEps)
    }

    fun toggleAutoDelete(enabled: Boolean) {
        scope.launch {
            runCatching {
                val saved = withContext(Dispatchers.IO) {
                    core.setAutoDeletePlayedEpisodes(enabled)
                }
                autoDeletePlayed = saved
                if (saved) {
                    engine.sweepPlayedPodcastCache()
                }
                refreshFromDb()
            }.onFailure { err ->
                if (err is CancellationException) throw err
                onError(err)
            }
        }
    }

    fun precacheContent(content: Source) {
        scope.launch {
            runCatching {
                engine.syncPodcastContentCache(content, bypassCache = true)
            }.onSuccess { res ->
                refreshFromDb()
                snackbar.showSnackbar(
                    String.format(
                        Locale.US,
                        getStrings().precacheDoneFmt,
                        res.downloadedCount,
                        res.cachedCount,
                    ),
                )
            }.onFailure { err ->
                if (err is CancellationException) throw err
                onError(err)
            }
        }
    }

    fun openClearCache() {
        onOpenActivity()
    }
}

@Composable
fun rememberPodcastCacheUiController(
    core: RadioCore,
    engine: PlaybackEngine,
    strings: AppStrings,
    snackbar: SnackbarHostState,
    scope: CoroutineScope,
    onShowError: (Throwable) -> Unit,
    onRefreshCatalog: () -> Unit,
): PodcastCacheUiController {
    val context = LocalContext.current
    val latestStrings by androidx.compose.runtime.rememberUpdatedState(strings)
    val launcherHolder = remember { arrayOfNulls<() -> Unit>(1) }
    val controller = remember(core, engine, snackbar, scope) {
        PodcastCacheUiController(
            core = core,
            engine = engine,
            scope = scope,
            snackbar = snackbar,
            getStrings = { latestStrings },
            onError = onShowError,
            onOpenActivity = { launcherHolder[0]?.invoke() },
        )
    }
    val clearCacheLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        onRefreshCatalog()
        scope.launch {
            controller.refreshFromDb()
            if (result.resultCode == Activity.RESULT_OK) {
                val deleted = result.data?.getIntExtra(
                    ClearPodcastCacheActivity.EXTRA_DELETED_COUNT,
                    0,
                ) ?: 0
                val freed = result.data?.getLongExtra(
                    ClearPodcastCacheActivity.EXTRA_FREED_BYTES,
                    0L,
                ) ?: 0L
                if (deleted > 0) {
                    snackbar.showSnackbar(
                        String.format(
                            Locale.US,
                            latestStrings.clearCacheDoneFmt,
                            deleted,
                            formatCacheBytes(freed),
                        ),
                    )
                }
            }
        }
    }
    launcherHolder[0] = {
        clearCacheLauncher.launch(Intent(context, ClearPodcastCacheActivity::class.java))
    }
    return controller
}
