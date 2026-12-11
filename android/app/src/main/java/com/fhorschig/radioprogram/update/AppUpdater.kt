package com.fhorschig.radioprogram.update

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import com.fhorschig.radioprogram.BuildConfig
import com.fhorschig.radioprogram.media.HttpFetcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

data class UpdateManifest(
    val versionCode: Int,
    val versionName: String,
    val apkFile: String,
    val sha256: String,
    val sizeBytes: Long,
    val commit: String,
    val notes: String,
)

sealed interface UpdateCheckResult {
    data class UpdateAvailable(val manifest: UpdateManifest) : UpdateCheckResult
    data class UpToDate(val manifest: UpdateManifest) : UpdateCheckResult
    data class Error(val message: String) : UpdateCheckResult
}

enum class InstallLaunchResult {
    INSTALLER_LAUNCHED,
    NEEDS_UNKNOWN_SOURCES_PERMISSION,
}

class AppUpdater(
    private val context: Context?,
    private val rawBaseUrl: String = DEFAULT_RAW_BASE_URL,
    private val currentVersionCode: Int = BuildConfig.VERSION_CODE,
    private val currentVersionName: String = BuildConfig.VERSION_NAME,
    private val cacheRoot: File? = null,
) {
    companion object {
        const val REPO_OWNER = "FHorschig"
        const val REPO_NAME = "HOAS-Radio-NAS-Stitcher"
        const val APK_BRANCH = "android-apk"
        const val DEFAULT_RAW_BASE_URL =
            "https://raw.githubusercontent.com/$REPO_OWNER/$REPO_NAME/$APK_BRANCH"
        const val BROWSER_BRANCH_URL = "https://github.com/$REPO_OWNER/$REPO_NAME/tree/$APK_BRANCH"

        internal fun isUpdateAvailable(currentVersionCode: Int, manifest: UpdateManifest): Boolean =
            manifest.versionCode > currentVersionCode

        internal fun parseManifestJson(json: String): UpdateManifest? {
            val versionCode = extractJsonLong(json, "versionCode")?.toInt() ?: return null
            val versionName = extractJsonString(json, "versionName")?.takeIf { it.isNotBlank() }
                ?: return null
            val apkFile = extractJsonString(json, "apkFile")?.takeIf { it.isNotBlank() }
                ?: return null
            val sha256 = extractJsonString(json, "sha256")?.lowercase()?.takeIf { it.length == 64 }
                ?: return null
            val sizeBytes = extractJsonLong(json, "sizeBytes") ?: 0L
            val commit = extractJsonString(json, "commit").orEmpty()
            val notes = extractJsonString(json, "notes").orEmpty()
            return UpdateManifest(
                versionCode = versionCode,
                versionName = versionName,
                apkFile = apkFile,
                sha256 = sha256,
                sizeBytes = sizeBytes,
                commit = commit,
                notes = notes,
            )
        }

        internal fun sha256Hex(bytes: ByteArray): String {
            val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
            return digest.joinToString("") { "%02x".format(it) }
        }

        private fun extractJsonString(json: String, key: String): String? {
            val pattern = Regex(""""${Regex.escape(key)}"\s*:\s*"((?:[^"\\]|\\.)*)"""")
            val raw = pattern.find(json)?.groupValues?.get(1) ?: return null
            return buildString(raw.length) {
                var i = 0
                while (i < raw.length) {
                    val ch = raw[i]
                    if (ch == '\\' && i + 1 < raw.length) {
                        when (val next = raw[i + 1]) {
                            '"' -> append('"')
                            '\\' -> append('\\')
                            '/' -> append('/')
                            'n' -> append('\n')
                            'r' -> append('\r')
                            't' -> append('\t')
                            else -> append(next)
                        }
                        i += 2
                    } else {
                        append(ch)
                        i += 1
                    }
                }
            }
        }

        private fun extractJsonLong(json: String, key: String): Long? {
            val pattern = Regex(""""${Regex.escape(key)}"\s*:\s*(\d+)""")
            return pattern.find(json)?.groupValues?.get(1)?.toLongOrNull()
        }
    }

    private val client by lazy {
        OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
            .build()
    }

    val installedVersionCode: Int get() = currentVersionCode
    val installedVersionName: String get() = currentVersionName

    suspend fun checkForUpdate(): UpdateCheckResult =
        withContext(Dispatchers.IO) {
            val req = buildRequest("$rawBaseUrl/latest.json")
            try {
                client.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        return@withContext UpdateCheckResult.Error("HTTP ${resp.code}")
                    }
                    val body = resp.body?.string().orEmpty()
                    val manifest = parseManifestJson(body)
                        ?: return@withContext UpdateCheckResult.Error("Invalid update manifest")
                    if (isUpdateAvailable(currentVersionCode, manifest)) {
                        UpdateCheckResult.UpdateAvailable(manifest)
                    } else {
                        UpdateCheckResult.UpToDate(manifest)
                    }
                }
            } catch (exc: Exception) {
                UpdateCheckResult.Error(exc.message ?: exc.javaClass.simpleName)
            }
        }

    suspend fun downloadApk(
        manifest: UpdateManifest,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit = { _, _ -> },
    ): Result<File> = withContext(Dispatchers.IO) {
        runCatching {
            if (manifest.apkFile.contains('/') ||
                manifest.apkFile.contains('\\') ||
                manifest.apkFile.contains("..")
            ) {
                throw IOException("Invalid APK filename")
            }

            val updatesDir = resolveUpdatesDir()
            updatesDir.mkdirs()

            val targetFile = File(updatesDir, manifest.apkFile)
            if (targetFile.isFile && verifyFileSha256(targetFile, manifest.sha256)) {
                val len = targetFile.length()
                onProgress(len, len)
                return@runCatching targetFile
            }

            val partFile = File(updatesDir, "${manifest.apkFile}.part")
            if (partFile.exists()) partFile.delete()

            val downloadReq = buildRequest("$rawBaseUrl/${manifest.apkFile}")
            val digest = MessageDigest.getInstance("SHA-256")
            try {
                client.newCall(downloadReq).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        throw IOException("Failed to download APK (HTTP ${resp.code})")
                    }
                    val body = resp.body ?: throw IOException("Empty download body")
                    val total = listOf(body.contentLength(), manifest.sizeBytes)
                        .firstOrNull { it > 0L } ?: -1L
                    var downloaded = 0L
                    val buf = ByteArray(16 * 1024)
                    body.byteStream().use { input ->
                        partFile.outputStream().use { output ->
                            while (true) {
                                val read = input.read(buf)
                                if (read < 0) break
                                output.write(buf, 0, read)
                                digest.update(buf, 0, read)
                                downloaded += read
                                onProgress(downloaded, total)
                            }
                        }
                    }
                }
                val actualSha = digest.digest().joinToString("") { "%02x".format(it) }
                if (!actualSha.equals(manifest.sha256, ignoreCase = true)) {
                    partFile.delete()
                    throw IOException("SHA-256 mismatch (download corrupted)")
                }
                updatesDir.listFiles()?.forEach { existing ->
                    if (existing.name.endsWith(".apk") && existing.name != manifest.apkFile) {
                        existing.delete()
                    }
                }
                if (targetFile.exists()) targetFile.delete()
                if (!partFile.renameTo(targetFile)) {
                    partFile.copyTo(targetFile, overwrite = true)
                    partFile.delete()
                }
                targetFile
            } catch (exc: Exception) {
                partFile.delete()
                throw exc
            }
        }
    }

    fun launchInstaller(apkFile: File): InstallLaunchResult {
        val ctx = context ?: error("Context required to launch installer")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            !ctx.packageManager.canRequestPackageInstalls()
        ) {
            val permIntent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${ctx.packageName}"),
            ).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            ctx.startActivity(permIntent)
            return InstallLaunchResult.NEEDS_UNKNOWN_SOURCES_PERMISSION
        }
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.fileprovider", apkFile)
        val installIntent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        ctx.startActivity(installIntent)
        return InstallLaunchResult.INSTALLER_LAUNCHED
    }

    fun openBrowserFallback() {
        val ctx = context ?: return
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(BROWSER_BRANCH_URL)).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { ctx.startActivity(intent) }
    }

    private fun resolveUpdatesDir(): File {
        val base = cacheRoot ?: context?.cacheDir
            ?: error("Cache directory required for APK downloads")
        return File(base, "updates")
    }

    private fun verifyFileSha256(file: File, expectedSha: String): Boolean {
        val digest = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(16 * 1024)
        file.inputStream().use { input ->
            while (true) {
                val read = input.read(buf)
                if (read < 0) break
                digest.update(buf, 0, read)
            }
        }
        val actual = digest.digest().joinToString("") { "%02x".format(it) }
        return actual.equals(expectedSha, ignoreCase = true)
    }

    private fun buildRequest(url: String): Request =
        Request.Builder()
            .url(url)
            .header("User-Agent", HttpFetcher.USER_AGENT)
            .header("Cache-Control", "no-cache")
            .build()
}
