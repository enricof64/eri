// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.download.ContentRange
import io.github.enricof64.eri.shared.download.DownloadError
import io.github.enricof64.eri.shared.download.DownloadIo
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.download.FileDownload
import io.github.enricof64.eri.shared.download.FileDownloader
import io.github.enricof64.eri.shared.download.FileSink
import io.github.enricof64.eri.shared.download.Hop
import io.github.enricof64.eri.shared.download.HttpBody
import io.github.enricof64.eri.shared.download.HttpErrors
import io.github.enricof64.eri.shared.download.Redirects
import io.github.enricof64.eri.shared.download.RetryPolicy
import io.github.enricof64.eri.shared.download.TooManyRedirects
import io.github.enricof64.eri.shared.download.hostOf
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.yield
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Disco e rete finti: file in memoria, «hash» = il contenuto stesso in esadecimale (basta a distinguere). */
private class FakeIo(
    val remote: ByteArray,
    var free: Long = Long.MAX_VALUE,
    var block: DownloadError? = null,
    var honorsRange: Boolean = true,
    /** Il server si interrompe dopo questi byte, UNA volta per ogni valore in coda (rete che cade). */
    val cuts: ArrayDeque<Int> = ArrayDeque(),
    /** Codici da rispondere prima di servire il file (es. 503, 403). */
    val codes: ArrayDeque<Int> = ArrayDeque(),
    /** Se non null, il corpo si ferma dopo questi byte finché [gate] non si apre. */
    var stallAfter: Int? = null,
) : DownloadIo {
    val files = mutableMapOf<String, ByteArray>()
    val requests = mutableListOf<Long>()
    val netChanges = MutableStateFlow(0)
    val gate = CompletableDeferred<Unit>()
    val stalled = CompletableDeferred<Unit>()

    fun changeNetwork() { netChanges.value++ }

    override fun size(path: String) = files[path]?.size?.toLong() ?: 0L
    override fun freeBytes(path: String) = free
    override fun networkBlock(wifiOnly: Boolean): DownloadError? = block

    override suspend fun awaitNetworkChange() {
        val seen = netChanges.value
        netChanges.first { it != seen }
    }

    override suspend fun get(url: String, from: Long): HttpBody {
        requests += from
        codes.removeFirstOrNull()?.let { return HttpBody(it, null, finalHost = "cdn.example") { } }
        val start = if (honorsRange) from.toInt() else 0
        val bytes = remote.copyOfRange(start, remote.size)
        val partial = honorsRange && from > 0
        val cut = cuts.removeFirstOrNull()
        return HttpBody(
            if (partial) 206 else 200,
            bytes.size.toLong(),
            if (partial) ContentRange(from, remote.size - 1L, remote.size.toLong()) else null,
            "cdn.example",
        ) { sink ->
            var sent = 0
            for (piece in bytes.toList().chunked(3)) {
                if (cut != null && sent + piece.size > cut) throw IllegalStateException("rete caduta")
                stallAfter?.let { if (sent >= it) { stalled.complete(Unit); gate.await() } }
                sink(piece.toByteArray(), piece.size)
                sent += piece.size
                yield()
            }
        }
    }

    override fun open(path: String, append: Boolean): FileSink {
        if (!append || files[path] == null) files[path] = ByteArray(0)
        return object : FileSink {
            override fun write(bytes: ByteArray, len: Int) {
                files[path] = (files[path] ?: ByteArray(0)) + bytes.copyOf(len)
            }
            override fun close() {}
        }
    }

    override suspend fun sha256(path: String) = hash(files.getValue(path))
    override fun rename(from: String, to: String) { files[to] = files.remove(from)!! }
    override fun delete(path: String) { files.remove(path) }

    companion object {
        fun hash(b: ByteArray) = b.joinToString("") { (it.toInt() and 0xFF).toString(16).padStart(2, '0') }
    }
}

class FileDownloaderTest {
    private val data = ByteArray(100) { it.toByte() }
    private val spec = FileDownload("https://huggingface.co/m/resolve/abc/m.bin", FakeIo.hash(data), data.size.toLong(), "/m/m.bin")
    private val logs = mutableListOf<String>()
    private fun dl(io: DownloadIo, retry: RetryPolicy = RetryPolicy()) =
        FileDownloader(io, marginBytes = 10, progressEvery = 30, retry = retry, log = { logs += it })

    @Test fun downloadsVerifiesAndRenames() = runTest {
        val io = FakeIo(data)
        val states = dl(io).download(spec, wifiOnly = true).toList()
        assertEquals(DownloadState.Done("/m/m.bin"), states.last())
        assertTrue(states.any { it is DownloadState.Verifying })
        assertTrue(states.filterIsInstance<DownloadState.Running>().size >= 3, "avanzamento: $states")
        assertTrue(io.files.getValue("/m/m.bin").contentEquals(data))
        assertNull(io.files["/m/m.bin.part"])
    }

    @Test fun networkDropIsRetriedAndResumedWithRange() = runTest {
        // Il bug del telefono di prova: al primo errore di socket il download finiva. Ora si riprende da solo.
        val io = FakeIo(data, cuts = ArrayDeque(listOf(40, 20)))
        val states = dl(io).download(spec, true).toList()
        assertEquals(DownloadState.Done("/m/m.bin"), states.last())
        assertEquals(3, io.requests.size, "richieste: ${io.requests}")
        assertEquals(0L, io.requests[0])
        assertTrue(io.requests[1] in 1..40 && io.requests[2] > io.requests[1], "ripresa col Range: ${io.requests}")
        assertTrue(states.any { it is DownloadState.Waiting && it.reason == DownloadError.IO && "Riprovo" in it.message })
        assertTrue(io.files.getValue("/m/m.bin").contentEquals(data))
        assertTrue(logs.any { it.startsWith("errore host=cdn.example") && "bytes=" in it && "rete caduta" in it }, "log: $logs")
    }

    @Test fun resumesAPartialFileLeftByAPreviousRun() = runTest {
        val io = FakeIo(data)
        io.files["/m/m.bin.part"] = data.copyOf(37)
        assertEquals(DownloadState.Done("/m/m.bin"), dl(io).download(spec, true).toList().last())
        assertEquals(listOf(37L), io.requests)
        assertTrue(io.files.getValue("/m/m.bin").contentEquals(data))
    }

    @Test fun givesUpAfterTheRetriesWithTheRealCause() = runTest {
        val io = FakeIo(data, cuts = ArrayDeque(List(10) { 0 }))
        val last = dl(io, RetryPolicy(maxAttempts = 3, firstDelayMs = 10)).download(spec, true).toList().last()
        assertIs<DownloadState.Failed>(last)
        assertEquals(DownloadError.IO, last.reason)
        assertTrue("rete caduta" in last.message && "3 tentativi" in last.message, last.message)
        assertEquals(3, io.requests.size)
    }

    @Test fun progressResetsTheRetryCounter() = runTest {
        // Ogni tentativo fa qualche byte e cade: non ci si arrende finché si avanza.
        val io = FakeIo(data, cuts = ArrayDeque(List(6) { 15 }))
        val last = dl(io, RetryPolicy(maxAttempts = 2, firstDelayMs = 10)).download(spec, true).toList().last()
        assertEquals(DownloadState.Done("/m/m.bin"), last)
    }

    @Test fun transientHttpIsRetriedPermanentHttpIsNot() = runTest {
        val io = FakeIo(data, codes = ArrayDeque(listOf(503, 429)))
        assertEquals(DownloadState.Done("/m/m.bin"), dl(io).download(spec, true).toList().last())
        assertEquals(3, io.requests.size)

        val io2 = FakeIo(data, codes = ArrayDeque(listOf(403)))
        val last = dl(io2).download(spec, true).toList().last()
        assertIs<DownloadState.Failed>(last)
        assertEquals(DownloadError.HTTP, last.reason)
        assertTrue("403" in last.message && "cdn.example" in last.message, last.message)
        assertEquals(1, io2.requests.size)
        assertTrue(logs.any { it.startsWith("fallito host=cdn.example http=403") }, "log: $logs")
    }

    @Test fun serverIgnoringRangeRestartsFromZero() = runTest {
        val io = FakeIo(data, honorsRange = false)
        io.files["/m/m.bin.part"] = data.copyOf(30)
        assertEquals(DownloadState.Done("/m/m.bin"), dl(io).download(spec, true).toList().last())
        assertTrue(io.files.getValue("/m/m.bin").contentEquals(data))
    }

    @Test fun sizeDifferentFromTheCatalogFails() = runTest {
        val io = FakeIo(data)
        val last = dl(io).download(spec.copy(sizeBytes = 120), true).toList().last()
        assertIs<DownloadState.Failed>(last)
        assertEquals(DownloadError.SIZE, last.reason)
        assertTrue("catalogo" in last.message)
    }

    @Test fun wrongHashDeletesTheFileAndFails() = runTest {
        val io = FakeIo(data.copyOf().also { it[50] = 0 })
        val last = dl(io).download(spec, true).toList().last()
        assertIs<DownloadState.Failed>(last)
        assertEquals(DownloadError.HASH_MISMATCH, last.reason)
        assertTrue(io.files.isEmpty(), "niente file buono-a-metà: ${io.files.keys}")
    }

    @Test fun hashIsCheckedOnlyOnTheCompleteFile() = runTest {
        // Un errore a metà non deve mai far verificare (e buttare) un .part incompleto.
        val io = FakeIo(data, cuts = ArrayDeque(listOf(50)))
        val states = dl(io).download(spec, true).toList()
        val firstVerify = states.indexOfFirst { it is DownloadState.Verifying }
        val lastRunning = states.indexOfLast { it is DownloadState.Running && it.done == 100L }
        assertTrue(firstVerify > lastRunning, "verifica prima della fine: $states")
        assertEquals(1, states.count { it is DownloadState.Verifying })
        assertEquals(DownloadState.Done("/m/m.bin"), states.last())
    }

    @Test fun checksFreeSpaceIncludingExtractionBeforeStarting() = runTest {
        val io = FakeIo(data, free = 150)
        val last = dl(io).download(spec.copy(extraBytes = 100), true).toList().last()
        assertIs<DownloadState.Failed>(last)
        assertEquals(DownloadError.NO_SPACE, last.reason)
        assertTrue(io.requests.isEmpty())
    }

    @Test fun meteredNetworkPausesAndResumesWhenWifiComesBack() = runTest {
        val io = FakeIo(data, block = DownloadError.METERED)
        val states = mutableListOf<DownloadState>()
        val job = launch { dl(io).download(spec, true).collect { states += it } }
        testScheduler.advanceUntilIdle()
        val w = states.last()
        assertIs<DownloadState.Waiting>(w, "in pausa, non fallito: $states")
        assertEquals(DownloadError.METERED, w.reason)
        assertTrue(io.requests.isEmpty())
        io.block = null
        io.changeNetwork()
        job.join()
        assertEquals(DownloadState.Done("/m/m.bin"), states.last())
    }

    @Test fun becomingMeteredMidDownloadPausesInsteadOfFailing() = runTest {
        val io = FakeIo(data, stallAfter = 45)
        val states = mutableListOf<DownloadState>()
        val job = launch { dl(io).download(spec, true).collect { states += it } }
        io.stalled.await()
        io.block = DownloadError.METERED // passato ai dati mobili
        io.changeNetwork()
        testScheduler.advanceUntilIdle()
        val w = states.last()
        assertIs<DownloadState.Waiting>(w, "$states")
        assertEquals(DownloadError.METERED, w.reason)
        assertFalse(states.any { it is DownloadState.Failed })
        val kept = io.size("/m/m.bin.part")
        assertTrue(kept >= 45, "il .part resta: $kept")
        io.stallAfter = null
        io.gate.complete(Unit)
        io.block = null
        io.changeNetwork()
        job.join()
        assertEquals(DownloadState.Done("/m/m.bin"), states.last())
        assertEquals(kept, io.requests.last(), "riprende dal .part")
    }

    @Test fun networkIsNotRecheckedOnEveryChunk() = runTest {
        // Il controllo «solo Wi-Fi» gira all'avvio e ai cambi di rete, non durante la lettura.
        var checks = 0
        val fake = FakeIo(data)
        val io = object : DownloadIo by fake {
            override fun networkBlock(wifiOnly: Boolean): DownloadError? { checks++; return null }
        }
        assertEquals(DownloadState.Done("/m/m.bin"), dl(io).download(spec, true).toList().last())
        assertEquals(1, checks)
    }

    @Test fun waitForNetworkFalseFailsFast() = runTest {
        val io = FakeIo(data, block = DownloadError.NO_NETWORK)
        val last = dl(io).download(spec, { true }, waitForNetwork = false).toList().last()
        assertIs<DownloadState.Failed>(last)
        assertEquals(DownloadError.NO_NETWORK, last.reason)
    }

    @Test fun cancellingKeepsThePartForLater() = runTest {
        val io = FakeIo(data, stallAfter = 30)
        val job = launch { dl(io).download(spec, true).collect { } }
        io.stalled.await()
        job.cancelAndJoin()
        assertTrue(io.size("/m/m.bin.part") >= 30)
        assertNull(io.files["/m/m.bin"])
    }

    @Test fun alreadyDownloadedFileIsOnlyVerified() = runTest {
        val io = FakeIo(data)
        io.files["/m/m.bin"] = data.copyOf()
        val states = dl(io).download(spec, true).toList()
        assertEquals(listOf(DownloadState.Verifying, DownloadState.Done("/m/m.bin")), states)
        assertTrue(io.requests.isEmpty())
    }

    @Test fun completePartialFileSkipsTheNetwork() = runTest {
        val io = FakeIo(data, block = DownloadError.NO_NETWORK)
        io.files["/m/m.bin.part"] = data.copyOf()
        assertEquals(DownloadState.Done("/m/m.bin"), dl(io).download(spec, true).toList().last())
    }

    // ── mappatura degli errori ───────────────────────────────────────────────

    @Test fun httpErrorMapping() {
        assertTrue(HttpErrors.isTransient(503))
        assertTrue(HttpErrors.isTransient(429))
        assertTrue(HttpErrors.isTransient(408))
        assertFalse(HttpErrors.isTransient(403))
        assertFalse(HttpErrors.isTransient(404))
        assertTrue("non trovato" in HttpErrors.message(404, "huggingface.co"))
        assertTrue("huggingface.co" in HttpErrors.message(500, "huggingface.co"))
        assertEquals(listOf(2_000L, 4_000L, 8_000L, 16_000L, 32_000L, 60_000L, 60_000L), (1..7).map { RetryPolicy().delayFor(it) })
    }

    @Test fun contentRangeAndHost() {
        assertEquals(ContentRange(1000, 2588147711, 2588147712), ContentRange.parse("bytes 1000-2588147711/2588147712"))
        assertEquals(ContentRange(0, 9, null), ContentRange.parse("bytes 0-9/*"))
        assertNull(ContentRange.parse(null))
        assertNull(ContentRange.parse("bytes */100"))
        assertEquals("huggingface.co", hostOf("https://huggingface.co/a/resolve/r/f?x=1"))
        assertEquals("release-assets.githubusercontent.com", hostOf("https://release-assets.githubusercontent.com/x?sig=1"))
    }

    // ── redirect (HTTP finto: un «hop» per richiesta) ───────────────────────

    @Test fun followsHuggingFaceAndGithubRedirectsKeepingTheRange() = runTest {
        val seen = mutableListOf<Pair<String, Long>>()
        val body = Redirects.follow("https://huggingface.co/org/m/resolve/abc/m.litertlm", 1000) { url, from ->
            seen += url to from
            when (hostOf(url)) {
                "huggingface.co" -> Hop.Redirect(302, "https://us.aws.cdn.hf.co/xet-bridge-us/1/ee3c?X-Xet-Cas-Uid=public")
                "us.aws.cdn.hf.co" -> Hop.Final(HttpBody(206, 9, ContentRange(1000, 1008, 1009), hostOf(url)) { })
                else -> error(url)
            }
        }
        assertEquals(206, body.code)
        assertEquals("us.aws.cdn.hf.co", body.finalHost)
        assertEquals(listOf(1000L, 1000L), seen.map { it.second }, "il Range arriva fino al CDN")

        val gh = mutableListOf<String>()
        Redirects.follow("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/x.tar.bz2", 0) { url, _ ->
            gh += url
            if (hostOf(url) == "github.com") {
                Hop.Redirect(302, "https://release-assets.githubusercontent.com/github-production-release-asset/1/2?sp=r")
            } else {
                Hop.Final(HttpBody(200, 1, finalHost = hostOf(url)) { })
            }
        }
        assertEquals("release-assets.githubusercontent.com", hostOf(gh.last()))
    }

    @Test fun redirectEdgeCases() = runTest {
        assertEquals("https://h.co/b/c", Redirects.resolve("https://h.co/a/x?q=1", "/b/c"))
        assertEquals("https://h.co/a/y", Redirects.resolve("https://h.co/a/x", "y"))
        assertEquals("https://cdn.co/z", Redirects.resolve("https://h.co/a/x", "//cdn.co/z"))
        assertEquals("http://other/z", Redirects.resolve("https://h.co/a", "http://other/z"))
        assertFailsWith<TooManyRedirects> { Redirects.follow("https://loop.co/a", 0) { _, _ -> Hop.Redirect(302, "/a") } }
        assertFailsWith<TooManyRedirects> { Redirects.follow("https://h.co/a", 0) { _, _ -> Hop.Redirect(302, null) } }
    }

    @Test fun redirectFailureIsRetriedWithTheCauseShown() = runTest {
        val fake = FakeIo(data)
        var n = 0
        val io = object : DownloadIo by fake {
            override suspend fun get(url: String, from: Long): HttpBody {
                if (n++ == 0) throw TooManyRedirects("più di 10 redirect")
                return fake.get(url, from)
            }
        }
        val states = dl(io).download(spec, true).toList()
        assertEquals(DownloadState.Done("/m/m.bin"), states.last())
        assertTrue(states.any { it is DownloadState.Waiting && "redirect" in it.message }, "$states")
    }
}
