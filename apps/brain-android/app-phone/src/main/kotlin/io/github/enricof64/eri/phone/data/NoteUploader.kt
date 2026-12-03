// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.CoroutineWorker
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.domain.ItemState
import io.github.enricof64.eri.phone.domain.NoteOutbox
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.ZoneId
import java.util.concurrent.TimeUnit

/**
 * Sends the queued after-call notes. Idempotent end to end: the server answers 200 `duplicate` for a client id it has, so a
 * retry after a lost response, a worker run twice, or the process dying between «sent» and «saved» never makes a second note.
 */
object NoteUploader {
    private val lock = Mutex()

    /** One pass over what is due. True = something is still waiting (the worker asks to be run again). */
    suspend fun drain(app: PhoneContainer, now: () -> Long = System::currentTimeMillis): Boolean = lock.withLock {
        val store = app.noteOutbox
        withContext(Dispatchers.IO) { store.load() }
        val due = NoteOutbox.due(store.items.value, now())
        if (due.isNotEmpty()) {
            val api = app.brain()
            if (api == null) {
                // not connected to a profile yet: keep everything, no attempt counted
                return@withLock true
            }
            for (item in due) {
                try {
                    val bytes = item.audioFile?.let { f -> withContext(Dispatchers.IO) { store.audioFile(f).takeIf { it.isFile }?.readBytes() } }
                    if (item.audioFile != null && bytes == null) {
                        // the audio is gone (cleared by the system): nothing to send, do not retry for ever
                        store.update(now()) { NoteOutbox.failed(it, item.clientId, now(), "audio file missing", 400) }
                        continue
                    }
                    val startedAt = Instant.ofEpochMilli(item.startedAtMillis).atZone(ZoneId.systemDefault()).toOffsetDateTime().toString()
                    val r = api.uploadCallNote(
                        clientId = item.clientId, number = item.number.ifBlank { null }, direction = item.direction, startedAt = startedAt,
                        durationS = item.durationS, mode = item.mode, outcome = item.outcome, text = item.text, audio = bytes,
                    )
                    store.update(now()) { NoteOutbox.sent(it, item.clientId, r.id, now()) }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: BrainApiException) {
                    store.update(now()) { NoteOutbox.failed(it, item.clientId, now(), e.message, e.status) }
                } catch (e: Exception) {
                    store.update(now()) { NoteOutbox.failed(it, item.clientId, now(), e.message) }
                }
            }
        }
        store.items.value.any { it.state == ItemState.PENDING }
    }
}

/** WorkManager entry: runs when a network exists, with back-off; the outbox itself decides what is due. */
class NoteUploadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext.phoneContainerOrNull ?: return Result.retry()
        return if (NoteUploader.drain(app)) Result.retry() else Result.success()
    }

    companion object {
        private const val NAME = "postcall-note-upload"

        /** Queue a run. REPLACE: a new note must not wait for an older retry's back-off (a cancelled run is safe, see above). */
        fun schedule(context: Context) {
            val req = OneTimeWorkRequestBuilder<NoteUploadWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(NAME, ExistingWorkPolicy.REPLACE, req)
        }
    }
}
