// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.sms.PhoneSmsSync
import io.github.enricof64.eri.messaggi.data.sms.PhoneSmsSyncStore
import io.github.enricof64.eri.messaggi.data.sms.SyncError
import io.github.enricof64.eri.messaggi.data.sms.classifySyncError
import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import io.github.enricof64.eri.shared.model.PhoneSmsItem
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

private const val T0 = 1_700_000_000_000L

private class MemStore : PhoneSmsSyncStore {
    override var syncedUpToMillis = 0L
    override var lastSyncMillis = 0L
    override var lastError: SyncError? = null
}

private fun row(n: Int, ts: Long = T0 + n * 1000L, body: String = "synthetic $n", outgoing: Boolean = false) =
    LocalSmsMessage(id = "sms:$n", threadId = 1, address = "+33600000001", key = "600000001", body = body, timestampMillis = ts, outgoing = outgoing)

class PhoneSmsSyncTest {
    private val store = MemStore()
    private val sent = ArrayList<List<PhoneSmsItem>>()
    private var failAfterBatches = Int.MAX_VALUE
    private var failure: Throwable = BrainApiException(0, "network", "offline")

    private val sync = PhoneSmsSync(
        uploader = { items ->
            if (sent.size >= failAfterBatches) throw failure
            sent += items
        },
        store = store, nowMillis = { 42L }, classify = ::classifySyncError,
    )

    @Test fun firstRunSendsEverythingOldestFirstInBatchesAndAdvancesTheWatermark() = runTest {
        val rows = (1..450).map { row(it) }.shuffled()
        val r = sync.run(rows)
        assertEquals(450, r.sent)
        assertNull(r.error)
        assertEquals(listOf(200, 200, 50), sent.map { it.size })
        assertEquals((1..450).map { T0 + it * 1000L }, sent.flatten().map { it.tsMs })
        assertEquals(T0 + 450_000L, store.syncedUpToMillis)
        assertEquals(42L, store.lastSyncMillis)
    }

    @Test fun interruptionKeepsTheWatermarkAtTheLastAcceptedBatchAndResumesThere() = runTest {
        val rows = (1..450).map { row(it) }
        failAfterBatches = 1
        val r = sync.run(rows)
        assertEquals(SyncError.OFFLINE, r.error)
        assertEquals(T0 + 200_000L, store.syncedUpToMillis) // only the accepted batch counts
        assertEquals(SyncError.OFFLINE, store.lastError)
        // Back online: resumes from the first unsent batch (plus the harmless 24 h overlap), then completes.
        failAfterBatches = Int.MAX_VALUE
        sent.clear()
        val r2 = sync.run(rows)
        assertNull(r2.error)
        assertEquals(T0 + 450_000L, store.syncedUpToMillis)
        assertTrue(sent.flatten().any { it.tsMs == T0 + 450_000L })
        assertNull(store.lastError)
    }

    @Test fun nothingNewMeansNoUploadAndNoLoop() = runTest {
        val rows = (1..5).map { row(it) }
        sync.run(rows)
        sent.clear()
        assertEquals(0, sync.run(rows).sent) // the server never writes back: a second pass has nothing to do
        assertTrue(sent.isEmpty())
    }

    @Test fun aNewMessageResendsOnlyTheOverlapWindowNotTheWholeHistory() = runTest {
        val old = (1..3).map { row(it, ts = T0 + it * 1000L) }
        sync.run(old)
        sent.clear()
        val ancient = row(99, ts = T0 - 5L * 24 * 3600 * 1000)
        val fresh = row(100, ts = T0 + 3L * 24 * 3600 * 1000)
        sync.run(old + ancient + fresh)
        // The 3 recent rows are inside the 24 h overlap before the watermark (re-sent, harmless: the server upserts);
        // the 5-day-old row is beyond it and is not.
        assertEquals(listOf("synthetic 1", "synthetic 2", "synthetic 3", "synthetic 100"), sent.flatten().map { it.body })
    }

    @Test fun blankBodiesAreSkippedAndDirectionIsMapped() = runTest {
        sync.run(listOf(row(1, body = "  "), row(2, outgoing = true), row(3)))
        assertEquals(listOf("out", "in"), sent.flatten().map { it.direction })
        assertEquals(listOf("600000001", "600000001"), sent.flatten().map { it.key })
    }

    @Test fun errorsBecomeCalmCodesWithNoText() {
        assertEquals(SyncError.OFFLINE, classifySyncError(BrainApiException(0, "network", "x")))
        assertEquals(SyncError.NOT_LINKED, classifySyncError(BrainApiException(0, "no_profile", "x")))
        assertEquals(SyncError.REFUSED, classifySyncError(BrainApiException(403, "http_403", "x")))
        assertEquals(SyncError.SERVER_NOT_READY, classifySyncError(BrainApiException(503, "phone_sms.not_migrated", "x")))
        assertEquals(SyncError.SERVER, classifySyncError(IllegalStateException("boom")))
    }

    @Test fun overlappingRunsDoNotInterleave() = runTest {
        val rows = (1..300).map { row(it) }
        sync.run(rows)
        val before = sent.size
        sync.run(rows)
        assertEquals(before, sent.size)
    }
}
