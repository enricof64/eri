// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.PlaybackTimeline
import io.github.enricof64.eri.messaggi.data.remainingStartDelay
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.ktor.client.HttpClient
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking

class VoiceStartLatencyTest {
    @Test fun delayIsCountedFromTheTapNotStackedAfterPreparation() {
        assertEquals(500L, remainingStartDelay(500, 0))
        assertEquals(380L, remainingStartDelay(500, 120))   // preparation took 120 ms: only 380 ms left to wait
        assertEquals(0L, remainingStartDelay(500, 650))     // slower than the budget: no extra wait
        assertEquals(0L, remainingStartDelay(0, 40))        // headphones: no delay
    }

    @Test fun timelineReportsEachStageFromTheTap() {
        val t = PlaybackTimeline(tapAt = 1000)
        t.mark(PlaybackTimeline.Stage.PREPARED, 1090)
        t.mark(PlaybackTimeline.Stage.STARTED, 1500)
        assertEquals(90L, t.elapsed(PlaybackTimeline.Stage.PREPARED))
        assertEquals(500L, t.elapsed(PlaybackTimeline.Stage.STARTED))
    }

    /** The file-availability stage on a cache hit with a representative 74 s Opus voice note (~200 KB):
     * a stat of one file, microseconds. Printed so the number is in the test log. */
    @Test fun cacheHitForARepresentativeVoiceNoteIsFree() = runBlocking {
        val dir = Files.createTempDirectory("voice-latency").toFile()
        try {
            val cache = MediaFileCache(MatrixApi(HttpClient()), MatrixSession(InMemoryKeyValueStorage(), InMemorySecretStorage()), dir)
            java.io.File(dir, "msg-example.org-abc").writeBytes(ByteArray(200 * 1024) { it.toByte() })
            repeat(50) { cache.cachedFileFor("mxc://example.org/abc") } // warm-up
            val n = 1000
            val t0 = System.nanoTime()
            repeat(n) { assertNotNull(cache.fileFor("mxc://example.org/abc")) }
            val perCallUs = (System.nanoTime() - t0) / 1000.0 / n
            println("VoiceLatency: MediaFileCache.fileFor cache hit (200 KB) = ${"%.1f".format(perCallUs)} us/call")
            assertTrue(perCallUs < 5000, "a cache hit must not cost milliseconds ($perCallUs us)")
        } finally {
            dir.deleteRecursively()
        }
    }
}
