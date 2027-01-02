// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * A new version of a file that already exists: an upload with `createOnly = false` and the revisions the edit started from, so a change
 * made meanwhile is a 412 (the job is BLOCKED as a conflict, the person chooses), never a blind overwrite. The queue's own `enqueue`
 * makes create-only jobs; a platform that edits a file in place (the documents provider) saves this job straight into the store, and
 * the same driver and worker run it.
 */
object ReplaceUpload {
    fun job(
        space: String, path: String, size: Long, source: String, baseContentRev: Long, basePlaceRev: Long,
        opId: String, localId: String, nowMs: Long,
    ): UploadJob = UploadJob(
        localId = localId, space = space, source = source, enqueuedAtMs = nowMs,
        request = UploadRequest(opId = opId, path = path, size = size, createOnly = false, baseContentRev = baseContentRev, basePlaceRev = basePlaceRev),
    )

    /**
     * Saves the job and cancels the earlier replace jobs of the same path that never reached a commit: two saves of one editor would
     * otherwise carry the SAME base, and the second would end as a false conflict when the first commits. The new job is saved first.
     */
    fun save(
        store: UploadStore, space: String, path: String, size: Long, source: String, baseContentRev: Long, basePlaceRev: Long,
        nowMs: Long, newId: () -> String = { OpIds.newId() },
    ): UploadJob {
        val job = job(space, path, size, source, baseContentRev, basePlaceRev, newId(), newId(), nowMs)
        val old = UploadQueue(store.load()).supersededBy(job).filter { id -> store.get(id)?.request?.createOnly == false }
        store.save(job)
        old.forEach { id -> store.get(id)?.let { store.save(UploadMachine.reduce(it, UploadEvent.Cancel)) } }
        return job
    }
}
