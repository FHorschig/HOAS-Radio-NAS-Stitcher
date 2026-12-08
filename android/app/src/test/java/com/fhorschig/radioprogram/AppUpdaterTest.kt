package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.update.AppUpdater
import com.fhorschig.radioprogram.update.UpdateCheckResult
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.file.Files

class AppUpdaterTest {
    private class LocalByteServer(
        private val handler: (path: String, headers: Map<String, String>) -> Pair<Int, ByteArray>,
    ) : AutoCloseable {
        private val server = ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"))
        val baseUrl: String = "http://127.0.0.1:${server.localPort}"
        private val thread = Thread {
            while (!server.isClosed) {
                val sock = runCatching { server.accept() }.getOrNull() ?: break
                sock.use { s ->
                    val reader = BufferedReader(InputStreamReader(s.getInputStream()))
                    val reqLine = reader.readLine().orEmpty()
                    val fullTarget = reqLine.split(" ").getOrNull(1) ?: "/"
                    val path = fullTarget.substringBefore('?')
                    val headers = mutableMapOf<String, String>()
                    while (true) {
                        val line = reader.readLine()
                        if (line.isNullOrEmpty()) break
                        val colon = line.indexOf(':')
                        if (colon > 0) {
                            headers[line.substring(0, colon).trim().lowercase()] =
                                line.substring(colon + 1).trim()
                        }
                    }
                    val (code, bytes) = handler(path, headers)
                    val head = buildString {
                        append("HTTP/1.1 $code OK\r\n")
                        append("Content-Length: ${bytes.size}\r\n")
                        append("Connection: close\r\n\r\n")
                    }
                    s.getOutputStream().write(head.toByteArray(Charsets.UTF_8))
                    s.getOutputStream().write(bytes)
                    s.getOutputStream().flush()
                }
            }
        }.apply { isDaemon = true; start() }

        override fun close() {
            server.close()
            thread.join(500)
        }
    }

    @Test
    fun manifestParsingAndVersionComparison() {
        val sample = """
            {
              "versionCode": 9,
              "versionName": "1.0.8",
              "apkFile": "RadioProgram-v1.0.8-debug.apk",
              "sha256": "${"a".repeat(64)}",
              "sizeBytes": 33183530,
              "commit": "abc1234",
              "notes": "Fixes \"quotes\" and\nnewlines"
            }
        """.trimIndent()
        val parsed = AppUpdater.parseManifestJson(sample)
        assertNotNull(parsed)
        assertEquals(9, parsed!!.versionCode)
        assertEquals("1.0.8", parsed.versionName)
        assertEquals("RadioProgram-v1.0.8-debug.apk", parsed.apkFile)
        assertEquals("Fixes \"quotes\" and\nnewlines", parsed.notes)

        assertTrue(AppUpdater.isUpdateAvailable(8, parsed))
        assertFalse(AppUpdater.isUpdateAvailable(9, parsed))
        assertFalse(AppUpdater.isUpdateAvailable(10, parsed))

        assertNull(AppUpdater.parseManifestJson("""{"versionCode": 9}"""))
    }

    @Test
    fun checkAndDownloadApkVerifiesSha256OverHttp() = runBlocking {
        val fakeApkBytes = "PK\u0003\u0004fake-apk-payload-for-updater-test".toByteArray()
        val expectedSha = AppUpdater.sha256Hex(fakeApkBytes)
        val blobGitSha = "0123456789abcdef0123456789abcdef01234567"
        val requiredToken = "test-secret-token"
        var serveCorruptedBlob = false

        val server = LocalByteServer { path, headers ->
            if (headers["authorization"] != "Bearer $requiredToken") {
                return@LocalByteServer 404 to """{"message":"Not Found"}""".toByteArray()
            }
            when {
                path.endsWith("/contents/latest.json") -> {
                    val body = """
                        {
                          "versionCode": 10,
                          "versionName": "1.0.9",
                          "apkFile": "RadioProgram-v1.0.9-debug.apk",
                          "sha256": "$expectedSha",
                          "sizeBytes": ${fakeApkBytes.size},
                          "commit": "deadbee",
                          "notes": "Test release"
                        }
                    """.trimIndent().toByteArray()
                    200 to body
                }

                path.endsWith("/git/trees/android-apk") -> {
                    val body = """
                        {
                          "tree": [
                            {"path": "README.md", "sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "size": 100},
                            {"path": "RadioProgram-v1.0.9-debug.apk", "sha": "$blobGitSha", "size": ${fakeApkBytes.size}}
                          ]
                        }
                    """.trimIndent().toByteArray()
                    200 to body
                }

                path.endsWith("/git/blobs/$blobGitSha") -> {
                    val body = if (serveCorruptedBlob) "corrupted".toByteArray() else fakeApkBytes
                    200 to body
                }

                else -> 404 to ByteArray(0)
            }
        }
        val tempCache = Files.createTempDirectory("updater_test_").toFile()
        server.use { srv ->
            try {
                val updater = AppUpdater(
                    context = null,
                    apiBaseUrl = srv.baseUrl,
                    currentVersionCode = 8,
                    currentVersionName = "1.0.7",
                    cacheRoot = tempCache,
                )

                // 1. Without token -> AuthRequired(invalidToken = false)
                val noAuth = updater.checkForUpdate(tokenOverride = "")
                assertEquals(UpdateCheckResult.AuthRequired(invalidToken = false), noAuth)

                // 2. With valid token -> UpdateAvailable
                val avail = updater.checkForUpdate(tokenOverride = requiredToken)
                assertTrue(avail is UpdateCheckResult.UpdateAvailable)
                val manifest = (avail as UpdateCheckResult.UpdateAvailable).manifest
                assertEquals(10, manifest.versionCode)

                // 3. Corrupted download fails SHA-256 verification and cleans up .part
                serveCorruptedBlob = true
                val bad = updater.downloadApk(manifest, tokenOverride = requiredToken)
                assertTrue(bad.isFailure)
                assertFalse(File(tempCache, "updates/${manifest.apkFile}.part").exists())

                // 4. Valid download verifies SHA-256 and saves final APK
                serveCorruptedBlob = false
                var lastProgress = 0L
                val ok = updater.downloadApk(manifest, tokenOverride = requiredToken) { got, _ ->
                    lastProgress = got
                }
                assertTrue(ok.isSuccess)
                val apkFile = ok.getOrThrow()
                assertTrue(apkFile.isFile)
                assertEquals(fakeApkBytes.size.toLong(), lastProgress)
                assertEquals(expectedSha, AppUpdater.sha256Hex(apkFile.readBytes()))

                // 5. Baked-in defaultToken works without passing tokenOverride
                val bakedUpdater = AppUpdater(
                    context = null,
                    apiBaseUrl = srv.baseUrl,
                    currentVersionCode = 8,
                    currentVersionName = "1.0.7",
                    cacheRoot = tempCache,
                    defaultToken = requiredToken,
                )
                val bakedAvail = bakedUpdater.checkForUpdate()
                assertTrue(bakedAvail is UpdateCheckResult.UpdateAvailable)
            } finally {
                tempCache.deleteRecursively()
            }
        }
    }
}
