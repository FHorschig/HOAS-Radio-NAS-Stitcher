package com.fhorschig.radioprogram.ui

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.RadioApplication
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.i18n.Strings
import com.fhorschig.radioprogram.ui.theme.RadioProgramTheme
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import uniffi.radio_core.CachedPodcastEpisode
import uniffi.radio_core.PodcastCacheKey
import java.util.Locale

class ClearPodcastCacheActivity : ComponentActivity() {
    companion object {
        const val EXTRA_DELETED_COUNT = "deleted_count"
        const val EXTRA_FREED_BYTES = "freed_bytes"
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val container = (application as RadioApplication).container
        setContent {
            RadioProgramTheme {
                ClearPodcastCacheScreen(
                    loadLang = {
                        withContext(Dispatchers.IO) { container.core.getLanguage() }
                    },
                    loadEpisodes = {
                        withContext(Dispatchers.IO) {
                            container.core.listCachedPodcastEpisodes()
                        }
                    },
                    onDeleteSelected = { keys ->
                        withContext(Dispatchers.IO) {
                            container.podcastCache.deleteSelected(keys)
                        }
                    },
                    onBack = { finish() },
                    onDeletedAndDone = { count, freed ->
                        setResult(
                            Activity.RESULT_OK,
                            Intent()
                                .putExtra(EXTRA_DELETED_COUNT, count)
                                .putExtra(EXTRA_FREED_BYTES, freed),
                        )
                        finish()
                    },
                )
            }
        }
    }
}

internal fun formatCacheBytes(bytes: Long): String {
    val mb = bytes.toDouble() / (1024.0 * 1024.0)
    return if (mb >= 0.1) {
        String.format(Locale.US, "%.1f MB", mb)
    } else {
        val kb = (bytes / 1024.0).coerceAtLeast(if (bytes > 0L) 1.0 else 0.0)
        String.format(Locale.US, "%.0f KB", kb)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ClearPodcastCacheScreen(
    loadLang: suspend () -> String,
    loadEpisodes: suspend () -> List<CachedPodcastEpisode>,
    onDeleteSelected: suspend (List<PodcastCacheKey>) -> Pair<Int, Long>,
    onBack: () -> Unit,
    onDeletedAndDone: (Int, Long) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var strings by remember { mutableStateOf(Strings.de) }
    var episodes by remember { mutableStateOf<List<CachedPodcastEpisode>>(emptyList()) }
    var selectedKeys by remember { mutableStateOf<Set<Pair<String, String>>>(emptySet()) }
    var loading by remember { mutableStateOf(true) }
    var deleting by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        strings = Strings.forLang(loadLang())
        val loaded = loadEpisodes()
        episodes = loaded
        // Preselect all cached episodes by default so unchecked items are preserved.
        selectedKeys = loaded.map { it.sourceId to it.episodeGuid }.toSet()
        loading = false
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        text = strings.clearCacheTitle,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                navigationIcon = {
                    IconButton(onClick = onBack, enabled = !deleting) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.ArrowBack,
                            contentDescription = strings.cancel,
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = SlateSurface,
                ),
            )
        },
        bottomBar = {
            if (!loading && episodes.isNotEmpty()) {
                Surface(color = SlateSurface, tonalElevation = 4.dp) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        val selectedBytes = episodes
                            .filter { (it.sourceId to it.episodeGuid) in selectedKeys }
                            .sumOf { it.fileSizeBytes }
                        Text(
                            text = formatCacheBytes(selectedBytes),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.weight(1f),
                        )
                        Button(
                            onClick = {
                                if (deleting || selectedKeys.isEmpty()) return@Button
                                deleting = true
                                scope.launch {
                                    val keys = selectedKeys.map { (sid, guid) ->
                                        PodcastCacheKey(sourceId = sid, episodeGuid = guid)
                                    }
                                    val (deletedCount, freedBytes) = onDeleteSelected(keys)
                                    deleting = false
                                    onDeletedAndDone(deletedCount, freedBytes)
                                }
                            },
                            enabled = selectedKeys.isNotEmpty() && !deleting,
                            colors = ButtonDefaults.buttonColors(containerColor = RoseErr),
                        ) {
                            Icon(Icons.Default.DeleteSweep, contentDescription = null)
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(String.format(Locale.US, strings.clearCacheConfirmFmt, selectedKeys.size))
                        }
                    }
                }
            }
        },
    ) { padding ->
        ClearCacheBody(
            padding = padding,
            strings = strings,
            loading = loading,
            episodes = episodes,
            selectedKeys = selectedKeys,
            onToggle = { pair ->
                selectedKeys = if (pair in selectedKeys) {
                    selectedKeys - pair
                } else {
                    selectedKeys + pair
                }
            },
            onSelectAll = {
                selectedKeys = episodes.map { it.sourceId to it.episodeGuid }.toSet()
            },
            onSelectNone = { selectedKeys = emptySet() },
        )
    }
}

@Composable
private fun ClearCacheBody(
    padding: PaddingValues,
    strings: AppStrings,
    loading: Boolean,
    episodes: List<CachedPodcastEpisode>,
    selectedKeys: Set<Pair<String, String>>,
    onToggle: (Pair<String, String>) -> Unit,
    onSelectAll: () -> Unit,
    onSelectNone: () -> Unit,
) {
    if (loading) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentAlignment = Alignment.Center,
        ) {
            CircularProgressIndicator()
        }
        return
    }
    if (episodes.isEmpty()) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(24.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = strings.noCachedEpisodes,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        return
    }
    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(padding)
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        contentPadding = PaddingValues(vertical = 12.dp),
    ) {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(
                    text = strings.clearCacheHint,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = onSelectAll) {
                        Text(strings.clearCacheSelectAll)
                    }
                    TextButton(onClick = onSelectNone) {
                        Text(strings.clearCacheSelectNone)
                    }
                }
            }
        }
        items(episodes, key = { "${it.sourceId}:${it.episodeGuid}" }) { ep ->
            val keyPair = ep.sourceId to ep.episodeGuid
            val checked = keyPair in selectedKeys
            CachedEpisodeSelectCard(
                episode = ep,
                checked = checked,
                playedLabel = strings.playedBadge,
                onToggle = { onToggle(keyPair) },
            )
        }
    }
}

@Composable
private fun CachedEpisodeSelectCard(
    episode: CachedPodcastEpisode,
    checked: Boolean,
    playedLabel: String,
    onToggle: () -> Unit,
) {
    Card(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onToggle),
        colors = CardDefaults.cardColors(containerColor = SlateSurface),
        border = BorderStroke(1.dp, if (checked) RoseErr.copy(alpha = 0.65f) else SlateBorder),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Checkbox(checked = checked, onCheckedChange = { onToggle() })
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = episode.episodeTitle.ifBlank { episode.episodeGuid },
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.Medium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                val pub = episode.publishedAt?.take(10)?.let { " · $it" }.orEmpty()
                Text(
                    text = "${episode.sourceName}$pub · ${formatCacheBytes(episode.fileSizeBytes)}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (episode.isPlayed) {
                Surface(
                    color = SkyAccent.copy(alpha = 0.16f),
                    shape = MaterialTheme.shapes.small,
                ) {
                    Text(
                        text = playedLabel,
                        style = MaterialTheme.typography.labelSmall,
                        color = SkyAccent,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                    )
                }
            }
        }
    }
}
