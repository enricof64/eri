// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.Serializable

/**
 * The upload queue as PURE logic: jobs, a transition function and a scheduler. There is no clock, no thread and no I/O in here:
 * a platform driver (WorkManager, BGTaskScheduler; S2) loads the jobs from a [UploadStore], asks [UploadMachine.effectFor], runs
 * the effect against a [FilesBackend], feeds the answer back as an [UploadEvent] and saves the new job BEFORE the next effect.
 *
 * Restart safety by design (spec 991/994 of the server):
 *  1. Every field of the request is chosen at enqueue time and never edited: the operation id is bound to path, size and hash
 *     (a different request under the same id is 409 `op_id_reused`).
 *  2. The server registers the operation at COMMIT, not at open. So everything before a commit is safe to repeat.
 *  3. The one dangerous moment is a commit whose answer was lost. A job that was committing when the app died, or whose commit
 *     failed with a network error or lost session, goes to CHECKING: it asks `GET /ops/{op_id}` BEFORE anything else. "Applied" is
 *     done; "not applied" resumes; "expired" is blocked for a person (never "assume it failed").
 *  4. A session that answers 404 is NOT proof it failed: after a commit the staged files are gone too. Same rule: look up first.
 */
enum class UploadState { QUEUED, OPENING, UPLOADING, COMMITTING, CHECKING, DONE, BLOCKED, CANCELLED }

enum class BlockReason {
    /** Another item stands at the path or the revision moved: a person chooses (keep both, replace, skip). */
    CONFLICT,
    NAME_COLLISION, INVALID_NAME, QUOTA, TOO_LARGE, AUTH, FORBIDDEN,
    /** The server's stored result is older than its retention: whether it was applied is unknown. */
    OP_EXPIRED,
    /** The request disagrees with itself (`op_id_reused`): a bug, never retried. */
    INTERNAL,
    /** Too many failed attempts: a person taps "retry". */
    GAVE_UP,
    UNSUPPORTED,
}

@Serializable
data class UploadJob(
    /** Local id of the job (also the key in the store). */
    val localId: String,
    val space: String,
    val request: UploadRequest,
    /** Opaque reference to the local bytes (a content URI and its modification time, a file path): the driver reads it. */
    val source: String,
    val enqueuedAtMs: Long,
    val state: UploadState = UploadState.QUEUED,
    val uploadId: String? = null,
    /** Bytes the server is known to hold, valid when [offsetVerified]. */
    val offset: Long = 0,
    /** False after a restart or an error until a `HEAD` says where the server is. */
    val offsetVerified: Boolean = false,
    val attempts: Int = 0,
    val notBeforeMs: Long = 0,
    val lastError: String? = null,
    val blocked: BlockReason? = null,
    /** Unix seconds when the commit was first sent: the lookup's `sent`, so an expired answer is told apart from "never applied". */
    val commitSentAtSec: Long? = null,
    val resultItemId: String? = null,
    /** The server refused the content hash (an older one): the job goes on without it, and the driver does not hash it again. */
    val hashSkipped: Boolean = false,
    /** Sessions that ended because the received bytes were not the declared ones (size or hash). Not reset by progress: a file that keeps changing stops. */
    val mismatches: Int = 0,
) {
    val terminal: Boolean get() = state == UploadState.DONE || state == UploadState.CANCELLED
    /** Part of the queue that still has to be settled (a BLOCKED job is waiting for a person, and holds its path). */
    val active: Boolean get() = !terminal
}

sealed interface UploadEvent {
    /** The driver is about to run the effect for the current state (write-ahead: the job is saved in the new state first). */
    data class Begin(val nowMs: Long) : UploadEvent
    data class Opened(val handle: UploadHandle) : UploadEvent
    data class OffsetIs(val offset: Long) : UploadEvent
    data class Appended(val offset: Long) : UploadEvent
    data class Committed(val item: FileItem) : UploadEvent
    data class OpAnswer(val status: OpStatus) : UploadEvent
    data class Failed(val error: FilesError, val nowMs: Long) : UploadEvent
    /** The process started again: nothing in flight survived. */
    data object Restarted : UploadEvent
    /** A person cancels. */
    data object Cancel : UploadEvent
    /** A person taps retry on a BLOCKED job (after fixing what blocked it). */
    data class Retry(val nowMs: Long) : UploadEvent
}

/** What the driver does next for a job. */
sealed interface UploadEffect {
    data class Open(val request: UploadRequest) : UploadEffect
    data class QueryOffset(val uploadId: String) : UploadEffect
    /** Send bytes `[offset, size)` (in chunks) of the source. */
    data class Append(val uploadId: String, val offset: Long, val size: Long) : UploadEffect
    data class Commit(val uploadId: String) : UploadEffect
    data class LookupOp(val opId: String, val sentAtSec: Long?) : UploadEffect
    data class Abort(val uploadId: String) : UploadEffect
    /** Nothing to do before [untilMs]. */
    data class Wait(val untilMs: Long) : UploadEffect
    /** A person must act, or the job is finished. */
    data object None : UploadEffect
}

object UploadMachine {
    const val MAX_ATTEMPTS = 8
    const val MAX_MISMATCHES = 3
    const val BACKOFF_BASE_MS = 2_000L
    const val BACKOFF_CAP_MS = 15 * 60_000L

    /** Exponential, capped, deterministic: the driver adds jitter. */
    fun backoffMs(attempts: Int): Long {
        var d = BACKOFF_BASE_MS
        repeat(attempts.coerceIn(0, 20)) { d = minOf(BACKOFF_CAP_MS, d * 2) }
        return minOf(d, BACKOFF_CAP_MS)
    }

    /** The effect to run for [job] right now. A pure function of the job. */
    fun effectFor(job: UploadJob, nowMs: Long): UploadEffect {
        if (job.terminal || job.state == UploadState.BLOCKED) return UploadEffect.None
        if (nowMs < job.notBeforeMs) return UploadEffect.Wait(job.notBeforeMs)
        val size = job.request.size
        return when (job.state) {
            UploadState.QUEUED, UploadState.OPENING -> UploadEffect.Open(job.request)
            UploadState.UPLOADING -> {
                val id = job.uploadId ?: return UploadEffect.Open(job.request)
                when {
                    !job.offsetVerified -> UploadEffect.QueryOffset(id)
                    job.offset >= size -> UploadEffect.Commit(id)
                    else -> UploadEffect.Append(id, job.offset, size)
                }
            }
            UploadState.COMMITTING -> UploadEffect.LookupOp(job.request.opId, job.commitSentAtSec)
            UploadState.CHECKING -> UploadEffect.LookupOp(job.request.opId, job.commitSentAtSec)
            else -> UploadEffect.None
        }
    }

    /** The transition function. Total: an event that makes no sense for the state leaves the job as it is. */
    fun reduce(job: UploadJob, e: UploadEvent): UploadJob {
        if (job.terminal) return job
        return when (e) {
            is UploadEvent.Cancel -> job.copy(state = UploadState.CANCELLED)
            is UploadEvent.Retry ->
                if (job.state != UploadState.BLOCKED) job
                else when (job.blocked) {
                    // the answer is still unknown: check again rather than send blindly
                    BlockReason.OP_EXPIRED -> job.copy(state = UploadState.CHECKING, blocked = null, attempts = 0, notBeforeMs = 0)
                    // the SAME request would fail the same way: a person changes the request (see `resolve`)
                    BlockReason.INTERNAL, BlockReason.CONFLICT, BlockReason.NAME_COLLISION, BlockReason.INVALID_NAME,
                    BlockReason.TOO_LARGE, BlockReason.UNSUPPORTED -> job
                    // quota, sign-in, forbidden, gave up: nothing was stored under the id (the server records an operation only
                    // when it succeeds), so the same request may be sent again
                    else -> job.copy(state = if (job.uploadId != null) UploadState.UPLOADING else UploadState.QUEUED, blocked = null, attempts = 0, mismatches = 0, offsetVerified = false, notBeforeMs = e.nowMs)
                }
            is UploadEvent.Restarted -> when (job.state) {
                // the answer of a commit may have been lost: ask before doing anything
                UploadState.COMMITTING -> job.copy(state = UploadState.CHECKING)
                UploadState.OPENING -> job.copy(state = UploadState.QUEUED)
                UploadState.UPLOADING -> job.copy(offsetVerified = false)
                else -> job
            }
            is UploadEvent.Begin -> when {
                job.state == UploadState.QUEUED -> job.copy(state = UploadState.OPENING)
                job.state == UploadState.UPLOADING && job.offsetVerified && job.offset >= job.request.size ->
                    job.copy(state = UploadState.COMMITTING, commitSentAtSec = job.commitSentAtSec ?: (e.nowMs / 1000))
                else -> job
            }
            is UploadEvent.Opened -> job.copy(state = UploadState.UPLOADING, uploadId = e.handle.id, offset = e.handle.offset, offsetVerified = true, attempts = 0, lastError = null)
            is UploadEvent.OffsetIs -> when {
                job.state != UploadState.UPLOADING -> job
                e.offset > job.request.size -> restartSession(job)
                else -> job.copy(offset = e.offset, offsetVerified = true, lastError = null)
            }
            // a chunk the server took: whatever failed before is over (a screen must not keep saying "waiting for the network")
            is UploadEvent.Appended -> if (job.state == UploadState.UPLOADING) job.copy(offset = e.offset, offsetVerified = true, attempts = 0, lastError = null) else job
            is UploadEvent.Committed -> job.copy(state = UploadState.DONE, resultItemId = e.item.id, lastError = null)
            is UploadEvent.OpAnswer -> when (val s = e.status) {
                is OpStatus.Applied -> job.copy(state = UploadState.DONE, resultItemId = s.record.item, lastError = null)
                // never applied: the session may still be there. Verify the offset; a 404 then reopens.
                is OpStatus.NotApplied ->
                    if (job.uploadId != null && job.lastError != "not_found") job.copy(state = UploadState.UPLOADING, offsetVerified = false, commitSentAtSec = null)
                    else restartSession(job)
                is OpStatus.Expired -> block(job, BlockReason.OP_EXPIRED, "op_expired")
            }
            is UploadEvent.Failed -> fail(job, e.error, e.nowMs)
        }
    }

    /**
     * A person settled a blocked job ("keep both" = another path, "replace" = another base, "skip" = no new request). The old job is
     * cancelled (the driver aborts its session if it has one) and the new one carries a DIFFERENT request under a FRESH operation id:
     * an id is bound to one request. Returns null when the job is not blocked for a reason a person can settle this way.
     */
    fun resolve(job: UploadJob, newRequest: UploadRequest, newLocalId: String, nowMs: Long): Pair<UploadJob, UploadJob>? {
        if (job.state != UploadState.BLOCKED) return null
        if (newRequest.opId == job.request.opId) return null
        val fresh = job.copy(localId = newLocalId, request = newRequest, enqueuedAtMs = nowMs, state = UploadState.QUEUED, uploadId = null, offset = 0,
            offsetVerified = false, attempts = 0, notBeforeMs = 0, lastError = null, blocked = null, commitSentAtSec = null, resultItemId = null)
        return job.copy(state = UploadState.CANCELLED) to fresh
    }

    private fun restartSession(job: UploadJob) =
        job.copy(state = UploadState.QUEUED, uploadId = null, offset = 0, offsetVerified = false, commitSentAtSec = null)

    private fun block(job: UploadJob, why: BlockReason, code: String) = job.copy(state = UploadState.BLOCKED, blocked = why, lastError = code)

    private fun fail(job: UploadJob, err: FilesError, nowMs: Long): UploadJob {
        val j = job.copy(lastError = err.code)
        return when (err) {
            is FilesError.Stale, is FilesError.ItemMismatch, is FilesError.ExternalChange -> block(j, BlockReason.CONFLICT, err.code)
            is FilesError.NameExists -> block(j, BlockReason.NAME_COLLISION, err.code)
            is FilesError.InvalidName -> block(j, BlockReason.INVALID_NAME, err.code)
            is FilesError.Quota -> block(j, BlockReason.QUOTA, err.code)
            is FilesError.TooLarge -> block(j, BlockReason.TOO_LARGE, err.code)
            is FilesError.Unauthorized -> block(j, BlockReason.AUTH, err.code)
            is FilesError.Forbidden -> block(j, BlockReason.FORBIDDEN, err.code)
            is FilesError.OpIdReused -> block(j, BlockReason.INTERNAL, err.code)
            is FilesError.CapabilityMissing, is FilesError.Unsupported -> block(j, BlockReason.UNSUPPORTED, err.code)
            is FilesError.OffsetMismatch -> if (j.state == UploadState.UPLOADING) j.copy(offset = err.offset, offsetVerified = true) else j
            // a commit that did not answer, or a session that vanished: it MAY have been applied. Look up first.
            is FilesError.NotFound ->
                if (j.state == UploadState.UPLOADING || j.state == UploadState.COMMITTING)
                    j.copy(state = UploadState.CHECKING)
                else retryLater(j, err, nowMs)
            is FilesError.SizeMismatch, is FilesError.HashMismatch -> {
                // the bytes the server staged are not the bytes we declared: start the session again (bounded)
                val r = restartSession(j).copy(attempts = j.attempts + 1, mismatches = j.mismatches + 1)
                // a session that opens fine resets `attempts`, so a file that changes under the upload would loop for ever: count these apart
                if (r.attempts >= MAX_ATTEMPTS || r.mismatches >= MAX_MISMATCHES) block(r, BlockReason.GAVE_UP, err.code) else r.copy(notBeforeMs = nowMs + backoffMs(r.attempts))
            }
            else -> retryLater(j, err, nowMs)
        }
    }

    private fun retryLater(j: UploadJob, err: FilesError, nowMs: Long): UploadJob {
        if (err.retry == Retry.NEVER) return block(j, BlockReason.GAVE_UP, err.code)
        // a lost connection does not count against the attempts: it is not the request's fault
        val counts = err !is FilesError.Unreachable && err !is FilesError.Timeout
        val attempts = if (counts) j.attempts + 1 else j.attempts
        if (attempts >= MAX_ATTEMPTS) return block(j.copy(attempts = attempts), BlockReason.GAVE_UP, err.code)
        val next = when (j.state) {
            UploadState.COMMITTING -> UploadState.CHECKING      // unknown outcome
            UploadState.OPENING -> UploadState.QUEUED
            else -> j.state
        }
        return j.copy(state = next, attempts = attempts, offsetVerified = if (next == UploadState.UPLOADING) false else j.offsetVerified, notBeforeMs = nowMs + backoffMs(maxOf(attempts, 1) - 1))
    }
}

/** Where jobs live between runs. The platform implements it (SQLite in `:core:store`); [MemoryUploadStore] is for tests. */
interface UploadStore {
    fun load(): List<UploadJob>
    /** One job; a store may answer without reading the whole queue. */
    fun get(localId: String): UploadJob? = load().firstOrNull { it.localId == localId }
    fun save(job: UploadJob)
    fun remove(localId: String)
}

class MemoryUploadStore : UploadStore {
    private val jobs = LinkedHashMap<String, UploadJob>()
    override fun load(): List<UploadJob> = jobs.values.toList()
    override fun save(job: UploadJob) { jobs[job.localId] = job }
    override fun remove(localId: String) { jobs.remove(localId) }
}

/** Constraints the driver reports; the scheduler never reads a system service itself. */
data class RunConditions(val online: Boolean, val metered: Boolean = false, val allowMetered: Boolean = true) {
    val canTransfer: Boolean get() = online && (!metered || allowMetered)
}

sealed interface EnqueueResult {
    data class Queued(val job: UploadJob, val superseded: List<String> = emptyList()) : EnqueueResult
    data class Rejected(val reason: BlockReason, val with: String? = null) : EnqueueResult {
        /** What to tell the person: the phone's own storage failed (the queue could not be written), or a name problem. */
        fun error(): FilesError = if (reason == BlockReason.INTERNAL) FilesError.LocalCopy("the upload queue could not be saved") else FilesError.NameExists()
    }
}

/**
 * The scheduler over a set of jobs (a snapshot of the store). Rules that live here, not in the driver:
 *  - a path is valid, and no two active jobs in the same folder collide on the name key (`A.txt` and `a.txt`);
 *  - one active job per path: a new edit supersedes a job that never reached a commit, and waits behind one that did;
 *  - FIFO, and a job whose path is held by an EARLIER active job on the same path does not run (`dependsOn`).
 */
class UploadQueue(private val jobs: List<UploadJob>, private val names: NameNormalizer = NoNormalizer) {
    val all: List<UploadJob> get() = jobs

    fun enqueue(job: UploadJob, existingNamesInFolder: Collection<String> = emptyList()): EnqueueResult {
        val req = job.request
        if (FilePath.problem(req.path) != null) return EnqueueResult.Rejected(BlockReason.INVALID_NAME)
        val folder = FilePath.parent(req.path)
        val name = FilePath.name(req.path)
        // a different spelling of the same name already there (and not the very same name: that is a replace)
        val clash = existingNamesInFolder.filter { it != name && FilesNames.collide(it, name, names) }
        if (clash.isNotEmpty()) return EnqueueResult.Rejected(BlockReason.NAME_COLLISION)
        val rivals = jobs.filter { it.active && it.space == job.space && FilePath.parent(it.request.path) == folder }
        rivals.firstOrNull { it.request.path != req.path && FilesNames.collide(FilePath.name(it.request.path), name, names) }
            ?.let { return EnqueueResult.Rejected(BlockReason.NAME_COLLISION, it.localId) }
        return EnqueueResult.Queued(job)
    }

    /** Ids of the jobs a new job for the same space and path replaces: those that never reached a commit. */
    fun supersededBy(job: UploadJob): List<String> = jobs.filter {
        it.active && it.space == job.space && it.request.path == job.request.path && it.localId != job.localId && it.state in setOf(UploadState.QUEUED, UploadState.OPENING, UploadState.UPLOADING)
    }.map { it.localId }

    /** A job waits for an earlier active job on the same space and path (including one blocked for a person). */
    fun dependsOn(job: UploadJob): String? = jobs.firstOrNull {
        it.active && it.localId != job.localId && it.space == job.space && it.request.path == job.request.path &&
            (it.enqueuedAtMs < job.enqueuedAtMs || (it.enqueuedAtMs == job.enqueuedAtMs && it.localId < job.localId))
    }?.localId

    /** The jobs the driver may run now, oldest first, at most [limit]. */
    fun runnable(nowMs: Long, cond: RunConditions, limit: Int = 2): List<UploadJob> {
        if (!cond.canTransfer) return emptyList()
        return jobs.filter { it.active && it.state != UploadState.BLOCKED && it.notBeforeMs <= nowMs && dependsOn(it) == null }
            .sortedWith(compareBy({ it.enqueuedAtMs }, { it.localId })).take(limit)
    }

    /** Apply [Restarted] to every job: what the driver calls once at process start. */
    fun afterRestart(): List<UploadJob> = jobs.map { UploadMachine.reduce(it, UploadEvent.Restarted) }

    /** Earliest moment something becomes runnable (to schedule the next wake-up), or null. */
    fun nextWakeMs(nowMs: Long): Long? =
        jobs.filter { it.active && it.state != UploadState.BLOCKED && it.notBeforeMs > nowMs }.minOfOrNull { it.notBeforeMs }
}
