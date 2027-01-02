// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.yield

/** The local bytes of a job. [UploadJob.source] is opaque to the core: a content URI and its modification time, a file path. */
interface UploadSource {
    /** Up to [max] bytes from [offset]; fewer only at the end. An empty array before the end means the source is gone. */
    suspend fun read(source: String, offset: Long, max: Int): ByteArray
}

/**
 * Runs the jobs of an [UploadQueue] against a [FilesBackend]: the part a WorkManager worker (or BGTaskScheduler) wraps. It holds no
 * state of its own: every step loads the job from the [UploadStore], saves the new state BEFORE the next effect and feeds the
 * backend's answer to [UploadMachine.reduce]. A process that dies between two steps loses nothing: [afterRestart] puts the jobs in
 * the state that asks the server before it acts (a commit whose answer was lost is CHECKING, never "failed").
 *
 * No clock and no sleeping here: [nowMs] is injected and a [Step.Waiting] says until when, so the platform schedules the wake-up.
 */
class UploadDriver(
    private val backend: FilesBackend,
    private val store: UploadStore,
    private val source: UploadSource,
    private val nowMs: () -> Long,
    private val chunkBytes: Int = DEFAULT_CHUNK,
    /** Send the BLAKE3 of the content when a session is opened, so the server checks the bytes it received (not only their count). */
    private val hashContent: Boolean = true,
    /** Called after every step that ran (a chunk sent, a session opened): a screen may look at the saved job. */
    private val onStep: () -> Unit = {},
) {
    sealed interface Step {
        /** One effect ran (its answer is saved). Call again. */
        data object Progressed : Step
        /** Nothing before this time. */
        data class Waiting(val untilMs: Long) : Step
        /** Finished or waiting for a person: nothing to run. */
        data object Idle : Step
    }

    /** Call once when the process starts: persists the restart transition of every job. */
    fun afterRestart() {
        store.load().forEach { j -> val r = UploadMachine.reduce(j, UploadEvent.Restarted); if (r != j) store.save(r) }
    }

    suspend fun step(localId: String): Step {
        val job = store.get(localId) ?: return Step.Idle
        val now = nowMs()
        val effect = UploadMachine.effectFor(job, now)
        val space = job.space
        suspend fun answer(f: suspend () -> UploadEvent) {
            // a 401 is often a passing moment (a restart, a rotated key): the backend has dropped its session, so one more try mints a new one
            val ev = try {
                try { f() } catch (e: FilesError.Unauthorized) { f() }
            } catch (e: CancellationException) { throw e } catch (e: FilesError) { UploadEvent.Failed(e, nowMs()) }
            // reload: the job may have been cancelled or resolved by a person while the request was in flight
            val cur = store.get(localId) ?: return
            store.save(UploadMachine.reduce(cur, ev))
        }
        when (effect) {
            is UploadEffect.None -> return Step.Idle
            is UploadEffect.Wait -> return Step.Waiting(effect.untilMs)
            is UploadEffect.Open -> {
                // The hash is part of the request, so it is chosen NOW, before the first request of this operation id leaves, saved,
                // and never edited after. A file that cannot be read to the end here stops the job the way a failed chunk would.
                var open = job
                if (hashContent && job.request.hash == null && !job.hashSkipped) {
                    val h = try { contentHash(job.source, job.request.size) } catch (e: CancellationException) { throw e } catch (e: FilesError) {
                        val cur = store.get(localId) ?: return Step.Idle
                        store.save(UploadMachine.reduce(cur, UploadEvent.Failed(e, nowMs())))
                        return Step.Progressed
                    }
                    open = job.copy(request = job.request.copy(hash = h))
                    store.save(open)
                }
                store.save(UploadMachine.reduce(open, UploadEvent.Begin(now)))
                val request = open.request
                answer {
                    try {
                        UploadEvent.Opened(backend.openUpload(space, request))
                    } catch (e: FilesError.BadRequest) {
                        // A server that does not know the hash (or refuses it) is not a reason to stop: nothing was registered under this
                        // operation id before the commit, so the same session is opened again without it, and the job remembers.
                        if (request.hash == null || !e.message.orEmpty().contains("hash", ignoreCase = true)) throw e
                        val plain = request.copy(hash = null)
                        store.get(localId)?.let { store.save(it.copy(request = plain, hashSkipped = true)) }
                        UploadEvent.Opened(backend.openUpload(space, plain))
                    }
                }
            }
            is UploadEffect.QueryOffset -> answer { UploadEvent.OffsetIs(backend.uploadOffset(space, effect.uploadId)) }
            is UploadEffect.Append -> answer {
                val want = minOf(chunkBytes.toLong(), effect.size - effect.offset).toInt()
                val bytes = source.read(job.source, effect.offset, want)
                if (bytes.isEmpty()) throw FilesError.BadRequest("source_gone", "the local file cannot be read any more")
                UploadEvent.Appended(backend.appendUpload(space, effect.uploadId, effect.offset, bytes))
            }
            is UploadEffect.Commit -> {
                // the write-ahead that matters: COMMITTING (and when it was sent) is on disk before the request leaves
                store.save(UploadMachine.reduce(job, UploadEvent.Begin(now)))
                answer { UploadEvent.Committed(backend.commitUpload(space, effect.uploadId)) }
            }
            is UploadEffect.LookupOp -> answer { UploadEvent.OpAnswer(backend.opStatus(space, effect.opId, effect.sentAtSec)) }
            is UploadEffect.Abort -> runCatching { backend.abortUpload(space, effect.uploadId) }
        }
        return Step.Progressed
    }

    /** The BLAKE3 of the first [size] bytes of [source], read in pieces: nothing is held in memory but one piece. */
    private suspend fun contentHash(source: String, size: Long): String {
        val h = Blake3()
        var offset = 0L
        while (offset < size) {
            val bytes = this.source.read(source, offset, minOf(HASH_PIECE.toLong(), size - offset).toInt())
            if (bytes.isEmpty()) throw FilesError.BadRequest("source_gone", "the local file cannot be read any more")
            h.update(bytes)
            offset += bytes.size
            yield()
        }
        return h.hexDigest()
    }

    /** Steps until the job is finished, blocked or waiting; [maxSteps] only guards a bug (a loop that does not converge fails loudly). */
    suspend fun run(localId: String, maxSteps: Int = maxStepsFor(store.get(localId)?.request?.size ?: 0L)): Step {
        var n = 0
        while (true) {
            when (val s = step(localId)) {
                Step.Progressed -> { onStep(); if (++n > maxSteps) error("upload $localId did not converge in $maxSteps steps") }
                else -> return s
            }
        }
    }

    /** A person cancels: the job is cancelled first, then the session (if any) is dropped on the server, best effort. */
    suspend fun cancel(localId: String) {
        val job = store.get(localId) ?: return
        // a commit may be on its way or applied: only the lookup settles that, a tap on "cancel" must not hide it
        if (job.state == UploadState.COMMITTING || job.state == UploadState.CHECKING) return
        store.save(UploadMachine.reduce(job, UploadEvent.Cancel))
        // after a commit the staged bytes are gone and the server may have applied it: a cancel then is not an undo
        if (job.state == UploadState.UPLOADING || job.state == UploadState.OPENING) job.uploadId?.let { runCatching { backend.abortUpload(job.space, it) } }
    }

    companion object {
        const val DEFAULT_CHUNK = 256 * 1024

        /** One step per block plus room for the opening, the commit and a few retries: proportional to the size, so a very large file is not stopped by a fixed cap. */
        fun maxStepsFor(size: Long, chunk: Int = DEFAULT_CHUNK): Int = (size / chunk * 2 + 1_000).coerceAtMost(Int.MAX_VALUE.toLong()).toInt().coerceAtLeast(100_000)
        private const val HASH_PIECE = 1024 * 1024
    }
}
