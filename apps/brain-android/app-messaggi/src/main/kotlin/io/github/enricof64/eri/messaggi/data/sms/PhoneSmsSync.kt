// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import io.github.enricof64.eri.shared.model.PhoneSmsItem
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** Why the last copy attempt did not complete: a short code, never a message text. */
enum class SyncError { OFFLINE, NOT_LINKED, REFUSED, SERVER_NOT_READY, SERVER }

/** What the settings card shows: when the last copy finished, how far it got, and the last problem. */
data class PhoneSmsSyncStatus(
    val lastSyncMillis: Long = 0,
    val syncedUpToMillis: Long = 0,
    val lastError: SyncError? = null,
)

/** The copy of one batch to the person's own server (the real one is `BrainApi.phoneSmsBatch`). Throws on failure. */
fun interface PhoneSmsUploader {
    suspend fun upload(items: List<PhoneSmsItem>)
}

/** Where the «synced up to» watermark and the status live (preferences in the app; a fake in tests). */
interface PhoneSmsSyncStore {
    var syncedUpToMillis: Long
    var lastSyncMillis: Long
    var lastError: SyncError?
}

/**
 * Copies the SMS read from this phone to the person's own server so the web dashboard shows them too
 * (SPEC §360.7). Pure Kotlin around two seams.
 *
 * QUEUE AND RESUME: the queue is "provider rows newer than the watermark" (kept in [PhoneSmsSyncStore],
 * so it survives a restart and a long offline period). Rows are sent oldest first in batches of
 * [BATCH_SIZE]; the watermark advances ONLY after a batch was accepted, so an interruption resumes at the
 * first unsent batch. A re-send is harmless (the server upserts by a content hash), so each run also
 * re-sends [OVERLAP_MILLIS] before the watermark to catch a row the provider stamped slightly late.
 *
 * NO LOOP: this only ever uploads. Nothing the server returns is written to the provider, to the
 * conversation list or to the read marks, so an upload can never cause another upload.
 *
 * PRIVACY: only runs for rows the caller passes (the caller checks that the person switched the copy on
 * and that a server profile is linked); message text is never logged, and the stored error is a code.
 */
class PhoneSmsSync(
    private val uploader: PhoneSmsUploader,
    private val store: PhoneSmsSyncStore,
    private val nowMillis: () -> Long = System::currentTimeMillis,
    private val classify: (Throwable) -> SyncError = { SyncError.SERVER },
) {
    private val mutex = Mutex()

    data class Result(val sent: Int, val error: SyncError?)

    /** Uploads what is newer than the watermark; never throws (cancellation aside). */
    suspend fun run(rows: List<LocalSmsMessage>): Result = mutex.withLock {
        val watermark = store.syncedUpToMillis
        if (rows.none { it.timestampMillis > watermark }) return Result(0, store.lastError)
        val queue = rows.asSequence()
            .filter { it.timestampMillis > watermark - OVERLAP_MILLIS && it.body.isNotBlank() }
            .sortedBy { it.timestampMillis }
            .distinctBy { it.id }
            .toList()
        var sent = 0
        for (chunk in queue.chunked(BATCH_SIZE)) {
            try {
                uploader.upload(chunk.map(::toItem))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val err = classify(e)
                store.lastError = err
                return Result(sent, err)
            }
            sent += chunk.size
            store.syncedUpToMillis = maxOf(store.syncedUpToMillis, chunk.last().timestampMillis)
        }
        store.lastSyncMillis = nowMillis()
        store.lastError = null
        Result(sent, null)
    }

    companion object {
        const val BATCH_SIZE = 200
        const val OVERLAP_MILLIS = 24L * 60 * 60 * 1000

        fun toItem(m: LocalSmsMessage) = PhoneSmsItem(
            key = m.key, address = m.address, direction = if (m.outgoing) "out" else "in",
            body = m.body, tsMs = m.timestampMillis, isMms = m.isMms,
        )
    }
}

