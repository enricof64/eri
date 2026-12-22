// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException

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
        val job = store.load().firstOrNull { it.localId == localId } ?: return Step.Idle
        val now = nowMs()
        val effect = UploadMachine.effectFor(job, now)
        val space = job.space
        suspend fun answer(f: suspend () -> UploadEvent) {
            val ev = try { f() } catch (e: CancellationException) { throw e } catch (e: FilesError) { UploadEvent.Failed(e, nowMs()) }
            // reload: the job may have been cancelled or resolved by a person while the request was in flight
            val cur = store.load().firstOrNull { it.localId == localId } ?: return
            store.save(UploadMachine.reduce(cur, ev))
        }
        when (effect) {
            is UploadEffect.None -> return Step.Idle
            is UploadEffect.Wait -> return Step.Waiting(effect.untilMs)
            is UploadEffect.Open -> {
                store.save(UploadMachine.reduce(job, UploadEvent.Begin(now)))
                answer { UploadEvent.Opened(backend.openUpload(space, effect.request)) }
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

    /** Steps until the job is finished, blocked or waiting; [maxSteps] only guards a bug (a loop that does not converge fails loudly). */
    suspend fun run(localId: String, maxSteps: Int = 100_000): Step {
        var n = 0
        while (true) {
            when (val s = step(localId)) {
                Step.Progressed -> if (++n > maxSteps) error("upload $localId did not converge in $maxSteps steps")
                else -> return s
            }
        }
    }

    /** A person cancels: the job is cancelled first, then the session (if any) is dropped on the server, best effort. */
    suspend fun cancel(localId: String) {
        val job = store.load().firstOrNull { it.localId == localId } ?: return
        // a commit may be on its way or applied: only the lookup settles that, a tap on "cancel" must not hide it
        if (job.state == UploadState.COMMITTING || job.state == UploadState.CHECKING) return
        store.save(UploadMachine.reduce(job, UploadEvent.Cancel))
        // after a commit the staged bytes are gone and the server may have applied it: a cancel then is not an undo
        if (job.state == UploadState.UPLOADING || job.state == UploadState.OPENING) job.uploadId?.let { runCatching { backend.abortUpload(job.space, it) } }
    }

    companion object { const val DEFAULT_CHUNK = 256 * 1024 }
}
