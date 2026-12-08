package com.fhorschig.radioprogram

import com.fhorschig.radioprogram.media.HttpFetcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.atomic.AtomicInteger

class HttpFetcherTest {
    private class LocalHttpServer(
        private val handler: (String) -> Pair<Int, String>,
    ) : AutoCloseable {
        private val server = ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"))
        val baseUrl: String = "http://127.0.0.1:${server.localPort}"
        private val thread = Thread {
            while (!server.isClosed) {
                val sock = runCatching { server.accept() }.getOrNull() ?: break
                sock.use { s ->
                    val reader = BufferedReader(InputStreamReader(s.getInputStream()))
                    val reqLine = reader.readLine().orEmpty()
                    val path = reqLine.split(" ").getOrNull(1) ?: "/"
                    while (true) {
                        val hdr = reader.readLine()
                        if (hdr.isNullOrEmpty()) break
                    }
                    val (code, body) = handler(path)
                    val bytes = body.toByteArray(Charsets.UTF_8)
                    val resp = buildString {
                        append("HTTP/1.1 $code OK\r\n")
                        append("Content-Length: ${bytes.size}\r\n")
                        append("Connection: close\r\n\r\n")
                    }
                    s.getOutputStream().write(resp.toByteArray(Charsets.UTF_8))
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
    fun fetchesAndCachesRssAndResolvesPlaylists() = runTest {
        val rssHits = AtomicInteger(0)
        val rssXml = """
            <?xml version="1.0"?>
            <rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
              <channel>
                <item>
                  <title>Morning Ep</title>
                  <guid>ep-1</guid>
                  <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg"/>
                  <itunes:duration>05:30</itunes:duration>
                </item>
              </channel>
            </rss>
        """.trimIndent()

        LocalHttpServer { path ->
            when (path) {
                "/feed.xml" -> {
                    rssHits.incrementAndGet()
                    200 to rssXml
                }
                "/station.pls" -> 200 to "[playlist]\nFile1=https://live.example.com/radio.mp3\n"
                "/station.m3u" -> 200 to "#EXTM3U\nhttps://live.example.com/stream.aac\n"
                "/hls.m3u" -> 200 to "#EXTM3U\n#EXT-X-VERSION:3\nchunk.m3u8\n"
                "/ok" -> 200 to "ok"
                else -> 404 to "not found"
            }
        }.use { srv ->
            val fetcher = HttpFetcher()

            // RSS fetch + in-memory cache + bypassCache
            val first = fetcher.fetchPodcastEpisodes("${srv.baseUrl}/feed.xml")
            assertEquals(1, first.size)
            assertEquals("ep-1", first[0].guid)
            assertEquals(330.0, first[0].durationSec!!, 0.01)
            val cached = fetcher.fetchPodcastEpisodes("${srv.baseUrl}/feed.xml")
            assertEquals(1, cached.size)
            assertEquals(1, rssHits.get())
            fetcher.fetchPodcastEpisodes("${srv.baseUrl}/feed.xml", bypassCache = true)
            assertEquals(2, rssHits.get())

            // Playlist resolution (.pls, .m3u, HLS, direct passthrough)
            assertEquals(
                "https://live.example.com/radio.mp3",
                fetcher.resolveRadioUrl("${srv.baseUrl}/station.pls"),
            )
            assertEquals(
                "https://live.example.com/stream.aac",
                fetcher.resolveRadioUrl("${srv.baseUrl}/station.m3u"),
            )
            val hlsUrl = "${srv.baseUrl}/hls.m3u"
            assertEquals(hlsUrl, fetcher.resolveRadioUrl(hlsUrl))
            val direct = "https://stream.example.com/direct.mp3"
            assertEquals(direct, fetcher.resolveRadioUrl(direct))

            // Reachability check
            assertTrue(fetcher.checkReachable("${srv.baseUrl}/ok"))
            assertFalse(fetcher.checkReachable("${srv.baseUrl}/missing"))
        }
    }
}
