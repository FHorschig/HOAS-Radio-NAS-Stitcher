package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.playback.CrossfadeMath
import com.fhorschig.radioprogram.ui.theme.AmberWarn
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import uniffi.radio_core.FadeSettings
import java.util.Locale
import kotlin.math.roundToInt

@Composable
fun SettingsScreen(
    strings: AppStrings,
    fadeSettings: FadeSettings,
    onDirtyStateChanged: (Boolean, (() -> FadeSettings)?) -> Unit,
    onSave: (FadeSettings) -> Unit,
    autoDeletePlayed: Boolean = false,
    cachedCount: Int = 0,
    cachedTotalBytes: Long = 0L,
    onToggleAutoDelete: (Boolean) -> Unit = {},
    onOpenClearCache: () -> Unit = {},
) {
    var globalText by remember(fadeSettings) {
        mutableStateOf(fadeSettings.crossfadeMs.toString())
    }
    var sameSourceText by remember(fadeSettings) {
        mutableStateOf(fadeSettings.sameSourceCrossfadeMs.toString())
    }

    LaunchedEffect(fadeSettings) {
        globalText = fadeSettings.crossfadeMs.toString()
        sameSourceText = fadeSettings.sameSourceCrossfadeMs.toString()
    }

    fun buildSaveInput(): FadeSettings = FadeSettings(
        crossfadeMs = (globalText.toIntOrNull() ?: fadeSettings.crossfadeMs)
            .coerceIn(0, CrossfadeMath.MAX_CROSSFADE_MS),
        sameSourceCrossfadeMs = (sameSourceText.toIntOrNull() ?: fadeSettings.sameSourceCrossfadeMs)
            .coerceIn(0, CrossfadeMath.MAX_CROSSFADE_MS),
    )

    val isDirty = isSettingsDirty(
        saved = fadeSettings,
        globalText = globalText,
        sameSourceText = sameSourceText,
    )

    LaunchedEffect(fadeSettings, isDirty, globalText, sameSourceText) {
        onDirtyStateChanged(isDirty) { buildSaveInput() }
    }
    DisposableEffect(Unit) {
        onDispose { onDirtyStateChanged(false, null) }
    }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        contentPadding = PaddingValues(top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f, fill = false)) {
                    Text(
                        text = strings.settingsHeading,
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.Bold,
                    )
                    if (isDirty) {
                        Spacer(Modifier.height(4.dp))
                        Surface(
                            color = AmberWarn.copy(alpha = 0.2f),
                            shape = MaterialTheme.shapes.small,
                        ) {
                            Text(
                                text = strings.unsavedBadge,
                                color = AmberWarn,
                                style = MaterialTheme.typography.labelSmall,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                            )
                        }
                    }
                }
                Button(onClick = { onSave(buildSaveInput()) }) {
                    Icon(Icons.Default.Save, contentDescription = null)
                    Text(" ${strings.save}")
                }
            }
        }

        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = SlateSurface),
                border = BorderStroke(1.dp, SlateBorder),
            ) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    Text(
                        text = strings.fadingSection,
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    FadeSettingControl(
                        title = strings.fadeGlobalLabel,
                        hint = strings.fadeGlobalHint,
                        offLabel = strings.fadeOffBadge,
                        textValue = globalText,
                        onValueChange = { globalText = it },
                    )
                    HorizontalDivider(color = SlateBorder)
                    FadeSettingControl(
                        title = strings.fadeSameSourceLabel,
                        hint = strings.fadeSameSourceHint,
                        offLabel = strings.fadeOffBadge,
                        textValue = sameSourceText,
                        onValueChange = { sameSourceText = it },
                    )
                    Surface(
                        color = SkyAccent.copy(alpha = 0.12f),
                        border = BorderStroke(1.dp, SkyAccent.copy(alpha = 0.35f)),
                        shape = MaterialTheme.shapes.small,
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(10.dp),
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(
                                Icons.Default.Info,
                                contentDescription = null,
                                tint = SkyAccent,
                            )
                            Text(
                                text = strings.fadePodcastNotice,
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                    }
                }
            }
        }
        item {
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = SlateSurface),
                border = BorderStroke(1.dp, SlateBorder),
            ) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = strings.podcastCacheSection,
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(2.dp),
                        ) {
                            Text(
                                text = strings.autoDeletePlayedLabel,
                                style = MaterialTheme.typography.labelLarge,
                            )
                            Text(
                                text = strings.autoDeletePlayedHint,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = autoDeletePlayed,
                            onCheckedChange = onToggleAutoDelete,
                        )
                    }
                    HorizontalDivider(color = SlateBorder)
                    Text(
                        text = if (cachedCount > 0) {
                            String.format(
                                Locale.US,
                                strings.cachedEpisodesSummaryFmt,
                                cachedCount,
                                formatCacheBytes(cachedTotalBytes),
                            )
                        } else {
                            strings.noCachedEpisodes
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    OutlinedButton(
                        onClick = onOpenClearCache,
                        enabled = cachedCount > 0,
                        border = BorderStroke(1.dp, RoseErr.copy(alpha = 0.65f)),
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = RoseErr),
                    ) {
                        Icon(Icons.Default.DeleteSweep, contentDescription = null)
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(strings.clearCacheBtn)
                    }
                }
            }
        }
    }
}

@Composable
private fun FadeSettingControl(
    title: String,
    hint: String,
    offLabel: String,
    textValue: String,
    onValueChange: (String) -> Unit,
) {
    val numeric = (textValue.toIntOrNull() ?: 0).coerceIn(0, CrossfadeMath.MAX_CROSSFADE_MS)
    val badgeText = if (numeric == 0) "0 ms ($offLabel)" else "$numeric ms"
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = title,
                style = MaterialTheme.typography.labelLarge,
                modifier = Modifier.weight(1f),
            )
            Surface(
                color = SlateBorder.copy(alpha = 0.55f),
                shape = MaterialTheme.shapes.small,
            ) {
                Text(
                    text = badgeText,
                    style = MaterialTheme.typography.labelSmall,
                    color = SkyAccent,
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                )
            }
        }
        Text(
            text = hint,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Slider(
                value = numeric.toFloat(),
                onValueChange = { raw ->
                    val stepped = ((raw / 50f).roundToInt() * 50)
                        .coerceIn(0, CrossfadeMath.MAX_CROSSFADE_MS)
                    onValueChange(stepped.toString())
                },
                valueRange = 0f..CrossfadeMath.MAX_CROSSFADE_MS.toFloat(),
                steps = 99,
                modifier = Modifier.weight(1f),
            )
            OutlinedTextField(
                value = textValue,
                onValueChange = { raw ->
                    val digits = raw.filter(Char::isDigit).take(4)
                    val parsed = digits.toIntOrNull()
                    val clean = if (parsed != null && parsed > CrossfadeMath.MAX_CROSSFADE_MS) {
                        CrossfadeMath.MAX_CROSSFADE_MS.toString()
                    } else {
                        digits
                    }
                    onValueChange(clean)
                },
                singleLine = true,
                suffix = { Text("ms") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                modifier = Modifier.width(104.dp),
            )
        }
    }
}
