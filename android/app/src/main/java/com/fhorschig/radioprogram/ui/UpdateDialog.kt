package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.OpenInBrowser
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.AmberWarn
import com.fhorschig.radioprogram.ui.theme.EmeraldOk
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.update.AppUpdater
import com.fhorschig.radioprogram.update.InstallLaunchResult
import com.fhorschig.radioprogram.update.UpdateCheckResult
import com.fhorschig.radioprogram.update.UpdateManifest
import kotlinx.coroutines.launch
import java.io.File
import java.util.Locale

@Composable
fun UpdateDialog(
    strings: AppStrings,
    updater: AppUpdater,
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var checking by remember { mutableStateOf(true) }
    var checkResult by remember { mutableStateOf<UpdateCheckResult?>(null) }
    var downloading by remember { mutableStateOf(false) }
    var downloadedBytes by remember { mutableLongStateOf(0L) }
    var totalBytes by remember { mutableLongStateOf(-1L) }
    var downloadedFile by remember { mutableStateOf<File?>(null) }
    var actionError by remember { mutableStateOf<String?>(null) }
    var infoNote by remember { mutableStateOf<String?>(null) }
    var savedToken by remember { mutableStateOf(updater.getSavedToken()) }
    var tokenInput by remember { mutableStateOf(savedToken) }
    var showTokenField by remember { mutableStateOf(false) }
    var showDiscardConfirm by remember { mutableStateOf(false) }

    val tokenDirty = isUpdateTokenDirty(showTokenField, savedToken, tokenInput)
    val requestClose = {
        if (!downloading) {
            if (tokenDirty) showDiscardConfirm = true else onDismiss()
        }
    }

    fun runCheck(overrideToken: String? = null) {
        checking = true
        actionError = null
        infoNote = null
        scope.launch {
            val res = updater.checkForUpdate(overrideToken)
            checkResult = res
            if (res is UpdateCheckResult.AuthRequired) {
                showTokenField = true
            }
            checking = false
        }
    }

    fun installDownloaded(file: File) {
        actionError = null
        val launch = runCatching { updater.launchInstaller(file) }
            .getOrElse { exc ->
                actionError = exc.message ?: exc.javaClass.simpleName
                return
            }
        if (launch == InstallLaunchResult.NEEDS_UNKNOWN_SOURCES_PERMISSION) {
            infoNote = strings.updateEnableUnknownSources
        }
    }

    fun startDownload(manifest: UpdateManifest) {
        downloading = true
        downloadedBytes = 0L
        totalBytes = manifest.sizeBytes
        actionError = null
        infoNote = null
        scope.launch {
            val res = updater.downloadApk(
                manifest = manifest,
                onProgress = { got, total ->
                    downloadedBytes = got
                    totalBytes = total
                },
            )
            downloading = false
            res.fold(
                onSuccess = { file ->
                    downloadedFile = file
                    installDownloaded(file)
                },
                onFailure = { exc ->
                    actionError = exc.message ?: exc.javaClass.simpleName
                },
            )
        }
    }

    LaunchedEffect(Unit) {
        runCheck()
    }

    AlertDialog(
        onDismissRequest = requestClose,
        title = { Text(strings.updateTitle) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "${strings.updateInstalledLabel}: v${updater.installedVersionName} (#${updater.installedVersionCode})",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                when {
                    checking -> {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(18.dp),
                                strokeWidth = 2.dp,
                            )
                            Text(strings.updateChecking, style = MaterialTheme.typography.bodyMedium)
                        }
                    }

                    checkResult is UpdateCheckResult.UpToDate -> {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Icon(Icons.Default.CheckCircle, contentDescription = null, tint = EmeraldOk)
                            Text(strings.updateUpToDate, color = EmeraldOk, fontWeight = FontWeight.Medium)
                        }
                    }

                    checkResult is UpdateCheckResult.UpdateAvailable -> {
                        val manifest = (checkResult as UpdateCheckResult.UpdateAvailable).manifest
                        Text(
                            text = "${strings.updateAvailable}: v${manifest.versionName} (#${manifest.versionCode})",
                            color = SkyAccent,
                            fontWeight = FontWeight.SemiBold,
                        )
                        if (manifest.notes.isNotBlank()) {
                            Text(
                                text = manifest.notes,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        if (downloading) {
                            Text(strings.updateDownloading, style = MaterialTheme.typography.labelMedium)
                            if (totalBytes > 0L) {
                                val fraction = (downloadedBytes.toFloat() / totalBytes.toFloat()).coerceIn(0f, 1f)
                                LinearProgressIndicator(
                                    progress = { fraction },
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Text(
                                    text = "${formatMb(downloadedBytes)} / ${formatMb(totalBytes)}",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            } else {
                                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                            }
                        } else {
                            val readyFile = downloadedFile
                            if (readyFile != null && readyFile.isFile) {
                                Button(
                                    onClick = { installDownloaded(readyFile) },
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Icon(Icons.Default.Download, contentDescription = null)
                                    Text(" ${strings.updateInstallNow}")
                                }
                            } else {
                                Button(
                                    onClick = { startDownload(manifest) },
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Icon(Icons.Default.Download, contentDescription = null)
                                    Text(" ${strings.updateDownloadInstall}")
                                }
                            }
                        }
                    }

                    checkResult is UpdateCheckResult.AuthRequired -> {
                        val invalid = (checkResult as UpdateCheckResult.AuthRequired).invalidToken
                        Text(
                            text = if (invalid) strings.updateAuthInvalid else strings.updateAuthHint,
                            style = MaterialTheme.typography.bodySmall,
                            color = if (invalid) RoseErr else AmberWarn,
                        )
                    }

                    checkResult is UpdateCheckResult.Error -> {
                        Text(
                            text = (checkResult as UpdateCheckResult.Error).message,
                            style = MaterialTheme.typography.bodySmall,
                            color = RoseErr,
                        )
                    }
                }

                infoNote?.let { note ->
                    Text(note, style = MaterialTheme.typography.bodySmall, color = AmberWarn)
                }
                actionError?.let { err ->
                    Text(err, style = MaterialTheme.typography.bodySmall, color = RoseErr)
                }

                if (showTokenField) {
                    Spacer(Modifier.height(2.dp))
                    OutlinedTextField(
                        value = tokenInput,
                        onValueChange = { tokenInput = it },
                        label = { Text(strings.updateTokenLabel) },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        enabled = !checking && !downloading,
                        onClick = {
                            updater.saveToken(tokenInput)
                            savedToken = tokenInput.trim()
                            runCheck(tokenInput.ifBlank { null })
                        },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(strings.updateSaveAndCheck)
                    }
                }

                OutlinedButton(
                    enabled = !downloading,
                    onClick = { updater.openBrowserFallback() },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.OpenInBrowser, contentDescription = null)
                    Text(" ${strings.updateOpenBrowser}")
                }
            }
        },
        confirmButton = {
            if (!checking && !downloading) {
                TextButton(onClick = { runCheck() }) {
                    Text(strings.updateCheckAgain)
                }
            }
        },
        dismissButton = {
            TextButton(enabled = !downloading, onClick = requestClose) {
                Text(strings.updateClose)
            }
        },
    )

    if (showDiscardConfirm) {
        UnsavedChangesDialog(
            strings = strings,
            onStay = { showDiscardConfirm = false },
            onDiscard = {
                showDiscardConfirm = false
                onDismiss()
            },
        )
    }
}

private fun formatMb(bytes: Long): String {
    val mb = bytes / (1024.0 * 1024.0)
    return String.format(Locale.US, "%.1f MB", mb)
}
