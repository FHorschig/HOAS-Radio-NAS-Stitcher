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
    data class AuthRequired(val invalidToken: Boolean) : UpdateCheckResult
    data class Error(val message: String) : UpdateCheckResult
}

enum class InstallLaunchResult {
    INSTALLER_LAUNCHED,
    NEEDS_UNKNOWN_SOURCES_PERMISSION,
}

class AppUpdater(
    private val context: Context?,
    private val apiBaseUrl: String = DEFAULT_API_BASE_URL,
    private val currentVersionCode: Int = BuildConfig.VERSION_CODE,
    private val currentVersionName: String = BuildConfig.VERSION_NAME,
    private val cacheRoot: File? = null,
    private val defaultToken: String = BuildConfig.GITHUB_UPDATE_TOKEN,
) {
    companion object {
        const val REPO_OWNER = "FHorschig"
        const val REPO_NAME = "HOAS-Radio-NAS-Stitcher"
        const val APK_BRANCH = "android-apk"
        const val DEFAULT_API_BASE_URL = "https://api.github.com/repos/$REPO_OWNER/$REPO_NAME"
        const val BROWSER_BRANCH_URL = "https://github.com/$REPO_OWNER/$REPO_NAME/tree/$APK_BRANCH"
        private const val PREFS_NAME = "radio_program_updater"
        private const val KEY_GITHUB_TOKEN = "github_token"
        private const val RAW_ACCEPT = "application/vnd.github.raw+json"
        private const val JSON_ACCEPT = "application/vnd.github+json"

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

        internal fun findTreeBlobSha(treeJson: String, targetPath: String): Pair<String, Long>? {
            val pathRegex = Regex(
                """"path"\s*:\s*"${Regex.escape(targetPath)}"[^}]*?"sha"\s*:\s*"([0-9a-fA-F]{40})"(?:[^}]*?"size"\s*:\s*(\d+))?"""
            )
            pathRegex.find(treeJson)?.let { m ->
                val sha = m.groupValues[1]
                val size = m.groupValues.getOrNull(2)?.toLongOrNull() ?: 0L
                return sha to size
            }
            val shaBeforePath = Regex(
                """"sha"\s*:\s*"([0-9a-fA-F]{40})"[^}]*?"path"\s*:\s*"${Regex.escape(targetPath)}""""
            )
            shaBeforePath.find(treeJson)?.let { m ->
                return m.groupValues[1] to 0L
            }
            return null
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

    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .followRedirects(true)
        .followSslRedirects(true)
        .build()

    val installedVersionCode: Int get() = currentVersionCode
    val installedVersionName: String get() = currentVersionName

    fun getSavedToken(): String {
        val ctx = context ?: return ""
        return ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString(KEY_GITHUB_TOKEN, "")
            .orEmpty()
    }

    fun saveToken(token: String) {
        val ctx = context ?: return
        val cleaned = token.trim()
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_GITHUB_TOKEN, cleaned)
            .apply()
    }

    private fun resolveToken(tokenOverride: String?): String {
        if (tokenOverride != null) return tokenOverride.trim()
        return getSavedToken().trim().ifEmpty { defaultToken.trim() }
    }

    suspend fun checkForUpdate(tokenOverride: String? = null): UpdateCheckResult =
        withContext(Dispatchers.IO) {
            val token = resolveToken(tokenOverride)
            val req = buildRequest("$apiBaseUrl/contents/latest.json?ref=$APK_BRANCH", RAW_ACCEPT, token)
            try {
                client.newCall(req).execute().use { resp ->
                    if (resp.code == 401 || resp.code == 403 || resp.code == 404) {
                        return@withContext UpdateCheckResult.AuthRequired(invalidToken = token.isNotEmpty())
                    }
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
        tokenOverride: String? = null,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit = { _, _ -> },
    ): Result<File> = withContext(Dispatchers.IO) {
        runCatching {
            val token = resolveToken(tokenOverride)
            val updatesDir = resolveUpdatesDir()
            updatesDir.mkdirs()

            val targetFile = File(updatesDir, manifest.apkFile)
            if (targetFile.isFile && verifyFileSha256(targetFile, manifest.sha256)) {
                val len = targetFile.length()
                onProgress(len, len)
                return@runCatching targetFile
            }

            val treeReq = buildRequest("$apiBaseUrl/git/trees/$APK_BRANCH", JSON_ACCEPT, token)
            val (blobSha, treeSize) = client.newCall(treeReq).execute().use { resp ->
                if (!resp.isSuccessful) {
                    throw IOException("Failed to inspect APK branch (HTTP ${resp.code})")
                }
                val treeBody = resp.body?.string().orEmpty()
                findTreeBlobSha(treeBody, manifest.apkFile)
                    ?: throw IOException("APK ${manifest.apkFile} not found on $APK_BRANCH")
            }

            val partFile = File(updatesDir, "${manifest.apkFile}.part")
            if (partFile.exists()) partFile.delete()

            val blobReq = buildRequest("$apiBaseUrl/git/blobs/$blobSha", RAW_ACCEPT, token)
            val digest = MessageDigest.getInstance("SHA-256")
            try {
                client.newCall(blobReq).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        throw IOException("Failed to download APK (HTTP ${resp.code})")
                    }
                    val body = resp.body ?: throw IOException("Empty download body")
                    val total = listOf(body.contentLength(), manifest.sizeBytes, treeSize)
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

    private fun buildRequest(url: String, accept: String, token: String): Request {
        val builder = Request.Builder()
            .url(url)
            .header("User-Agent", HttpFetcher.USER_AGENT)
            .header("Accept", accept)
            .header("X-GitHub-Api-Version", "2022-11-28")
        if (token.isNotEmpty()) {
            builder.header("Authorization", "Bearer $token")
        }
        return builder.build()
    }
}
