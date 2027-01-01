// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** A process death in a test: not a [FilesError], so no layer may swallow it. */
class Crash : RuntimeException("crash")

/** Counts the upload calls and the saves and dies at the chosen one, BEFORE it or AFTER it (the answer lost). */
class Chaos(var target: Int = -1, var after: Boolean = false) {
    var count = 0
    fun point(): Boolean { val hit = count == target; count++; return hit }
}

class CrashyBackend(private val inner: FakeBackend, private val chaos: Chaos) : FilesBackend by inner {
    private suspend fun <T> wrap(f: suspend () -> T): T {
        val hit = chaos.point()
        if (hit && !chaos.after) throw Crash()
        val r = f()
        if (hit && chaos.after) throw Crash()
        return r
    }
    override suspend fun openUpload(space: String, request: UploadRequest) = wrap { inner.openUpload(space, request) }
    override suspend fun uploadOffset(space: String, uploadId: String) = wrap { inner.uploadOffset(space, uploadId) }
    override suspend fun appendUpload(space: String, uploadId: String, offset: Long, bytes: ByteArray) = wrap { inner.appendUpload(space, uploadId, offset, bytes) }
    override suspend fun commitUpload(space: String, uploadId: String) = wrap { inner.commitUpload(space, uploadId) }
    override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?) = wrap { inner.opStatus(space, opId, sentAtSec, epoch) }
}

class CrashyStore(private val inner: UploadStore, private val chaos: Chaos) : UploadStore by inner {
    override fun get(localId: String): UploadJob? = inner.get(localId)
    override fun save(job: UploadJob) { if (chaos.point() ) throw Crash(); inner.save(job) }
}

/** What a platform driver does, in 40 lines: write-ahead the state, run the effect, feed the answer back. */
class TestDriver(private val backend: FilesBackend, private val store: UploadStore, private val bytes: ByteArray, private val chunk: Int = 4, var nowMs: Long = 1_800_000_000_000L) {
    /** Runs one effect of one job. False when there was nothing to do now. */
    suspend fun step(localId: String): Boolean {
        val job = store.load().first { it.localId == localId }
        val effect = UploadMachine.effectFor(job, nowMs)
        val space = job.space
        suspend fun answer(f: suspend () -> UploadEvent) {
            val ev = try { f() } catch (e: FilesError) { UploadEvent.Failed(e, nowMs) }
            store.save(UploadMachine.reduce(store.load().first { it.localId == localId }, ev))
        }
        when (effect) {
            is UploadEffect.None -> return false
            is UploadEffect.Wait -> { nowMs = effect.untilMs; return true }
            is UploadEffect.Open -> { store.save(UploadMachine.reduce(job, UploadEvent.Begin(nowMs))); answer { UploadEvent.Opened(backend.openUpload(space, effect.request)) } }
            is UploadEffect.QueryOffset -> answer { UploadEvent.OffsetIs(backend.uploadOffset(space, effect.uploadId)) }
            is UploadEffect.Append -> answer {
                val end = minOf(effect.size, effect.offset + chunk).toInt()
                UploadEvent.Appended(backend.appendUpload(space, effect.uploadId, effect.offset, bytes.copyOfRange(effect.offset.toInt(), end)))
            }
            is UploadEffect.Commit -> { store.save(UploadMachine.reduce(job, UploadEvent.Begin(nowMs))); answer { UploadEvent.Committed(backend.commitUpload(space, effect.uploadId)) } }
            is UploadEffect.LookupOp -> answer { UploadEvent.OpAnswer(backend.opStatus(space, effect.opId, effect.sentAtSec)) }
            is UploadEffect.Abort -> { backend.abortUpload(space, effect.uploadId) }
        }
        return true
    }

    suspend fun runToEnd(localId: String, maxSteps: Int = 500): UploadJob {
        var n = 0
        while (step(localId)) { if (++n > maxSteps) error("no convergence after $maxSteps steps: ${store.load()}") }
        return store.load().first { it.localId == localId }
    }
}
