// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * What a screen holds to upload: puts picked files in the persistent queue and runs them ([UploadDriver]) while the app is in the
 * foreground. A background worker (WorkManager) calls [drain] the same way; that wrapper is not here yet. [jobs] is the queue as the
 * store has it, refreshed after every change, for the progress list.
 */
class UploadManager(
    backend: FilesBackend,
    private val store: UploadStore,
    source: UploadSource,
    private val nowMs: () -> Long,
    private val newId: () -> String = { OpIds.newId() },
    private val names: NameNormalizer = NoNormalizer,
    chunkBytes: Int = UploadDriver.DEFAULT_CHUNK,
) {
    private var lastProgressMs = Long.MIN_VALUE
    /** While a file is on its way the observed [jobs] follow the saved offsets, at most every [PROGRESS_EVERY_MS] (each refresh reads the store). */
    private val driver = UploadDriver(backend, store, source, nowMs, chunkBytes, onStep = {
        val t = nowMs()
        if (lastProgressMs == Long.MIN_VALUE || t - lastProgressMs >= PROGRESS_EVERY_MS) { lastProgressMs = t; refresh() }
    })
    private val _jobs = MutableStateFlow(store.load())
    val jobs: StateFlow<List<UploadJob>> = _jobs.asStateFlow()
    private val _finished = MutableStateFlow(0)
    /** Counts the jobs that ended DONE since the start: the screen reloads its folder when it changes. */
    val finished: StateFlow<Int> = _finished.asStateFlow()

    private val drainLock = Mutex()
    private var started = false

    /** Once per process (later calls do nothing): what was in flight when the app died is put in the state that asks the server first. */
    fun start() {
        if (started) return
        started = true
        driver.afterRestart(); refresh()
    }

    /** Forgets the jobs that are over (done, cancelled): the screen and the worker call it, so the queue does not grow and every `load()` stays cheap. */
    fun dismissFinished() {
        val over = store.load().filter { it.terminal }
        if (over.isEmpty()) return
        over.forEach { store.remove(it.localId) }
        refresh()
    }

    /** Whether a job is waiting to run or running (a BLOCKED one waits for a person and does not count). */
    fun hasPending(): Boolean = store.load().any { it.active && it.state != UploadState.BLOCKED }

    /**
     * Files sent from another app (the share sheet): all to `folderPath` of [space]. A name that is taken is NOT refused: it gets a number
     * (`report (2).pdf`), also against what is already queued for that folder. Returns how many were queued.
     */
    fun enqueueIncoming(space: String, folderPath: String, files: List<IncomingFile>, existingNames: Collection<String> = emptyList()): Int =
        enqueueIncomingJobs(space, folderPath, files, existingNames).size

    /** As [enqueueIncoming], but returns the jobs made, so a screen can follow them (see [ShareTrack]). */
    fun enqueueIncomingJobs(space: String, folderPath: String, files: List<IncomingFile>, existingNames: Collection<String> = emptyList()): List<UploadJob> {
        val made = ArrayList<UploadJob>()
        val taken = ArrayList(existingNames)
        taken += store.load().filter { it.active && it.space == space && FilePath.parent(it.request.path) == FilePath.split(folderPath).joinToString("/") }
            .map { FilePath.name(it.request.path) }
        for (f in files) {
            val name = FilesNames.uniqueName(f.name.ifBlank { "file" }, taken, names)
            if (FilesNames.problem(name) != null) continue
            val r = enqueue(space, folderPath, name, f.size, f.ref, taken)
            if (r is EnqueueResult.Queued) { taken += name; made += r.job }
        }
        return made
    }

    /** A picked file goes at `folderPath/name`. [existingNames] are the names of that folder as listed (a different spelling is refused before any request). */
    fun enqueue(space: String, folderPath: String, name: String, size: Long, sourceRef: String, existingNames: Collection<String> = emptyList()): EnqueueResult {
        val request = UploadRequest(opId = newId(), path = FilePath.child(folderPath, name), size = size, createOnly = true)
        val job = UploadJob(localId = newId(), space = space, request = request, source = sourceRef, enqueuedAtMs = nowMs())
        val q = UploadQueue(store.load(), names)
        val r = q.enqueue(job, existingNames)
        if (r is EnqueueResult.Queued) {
            // a newer pick of the same path replaces a job that never reached a commit
            val old = q.supersededBy(job)
            // a full disk or a damaged database: the person is told, nothing half-queued is left (the new job is saved before the old ones are cancelled)
            try { store.save(job) } catch (e: CancellationException) { throw e } catch (e: Exception) { return EnqueueResult.Rejected(BlockReason.INTERNAL) }
            old.forEach { id -> store.load().firstOrNull { it.localId == id }?.let { store.save(UploadMachine.reduce(it, UploadEvent.Cancel)) } }
            refresh()
            return EnqueueResult.Queued(job, old)
        }
        return r
    }

    /**
     * Drives the queue until the caller's scope ends, for a platform with no background worker of its own: drains, forgets what is over,
     * then waits for the next backoff (or [idleMs] when nothing waits). Runs from the moment the app shows Files, not only while a folder is open,
     * so a file queued from the spaces list leaves at once.
     */
    suspend fun pump(idleMs: Long = 3_000L) {
        start()
        while (currentCoroutineContext().isActive) {
            val wake = drain()
            store.load().filter { it.state == UploadState.DONE || it.state == UploadState.CANCELLED }.forEach { dismiss(it.localId) }
            delay(if (wake == null) idleMs else (wake - nowMs()).coerceIn(500L, 30_000L))
        }
    }

    /** Runs what can run now, one job at a time. Returns when the next job may run (a backoff), or null when nothing is waiting. */
    suspend fun drain(conditions: RunConditions = RunConditions(online = true)): Long? = drainLock.withLock { drainLocked(conditions) }

    private suspend fun drainLocked(conditions: RunConditions): Long? {
        val now = nowMs()
        for (j in UploadQueue(store.load(), names).runnable(now, conditions, limit = 8)) {
            val before = store.load().firstOrNull { it.localId == j.localId }?.state
            try {
                driver.run(j.localId)
            } catch (e: CancellationException) {
                // a stopped worker (the system, no network): THIS job was cut inside a request, so it asks the server before it acts again.
                // Only this one: another worker may have a different job in flight.
                store.load().firstOrNull { it.localId == j.localId }?.let { cur -> UploadMachine.reduce(cur, UploadEvent.Restarted).let { if (it != cur) store.save(it) } }
                refresh()
                throw e
            } catch (e: Exception) {
                // something that is not a server answer (a local file that is gone, a lost grant): that job stops for a person, the others go on.
                // A job in the middle of a commit is looked up instead (retryable error), never failed.
                store.load().firstOrNull { it.localId == j.localId }?.let { cur ->
                    val err = if (cur.state == UploadState.COMMITTING || cur.state == UploadState.CHECKING) FilesError.Unreachable(e.message.orEmpty(), e)
                    else FilesError.BadRequest("source_gone", e.message.orEmpty())
                    store.save(UploadMachine.reduce(cur, UploadEvent.Failed(err, nowMs())))
                }
            }
            if (before != UploadState.DONE && store.load().firstOrNull { it.localId == j.localId }?.state == UploadState.DONE) _finished.value = _finished.value + 1
            refresh()
        }
        return UploadQueue(store.load(), names).nextWakeMs(nowMs())
    }

    suspend fun cancel(localId: String) { driver.cancel(localId); refresh() }

    /** A person taps retry on a blocked job. */
    fun retry(localId: String) {
        store.load().firstOrNull { it.localId == localId }?.let { store.save(UploadMachine.reduce(it, UploadEvent.Retry(nowMs()))) }
        refresh()
    }

    /**
     * "Keep both" on a job blocked because another item stands at its path: the same bytes go again under a free name (`photo (2).jpg`), the
     * blocked job goes. Nothing is ever overwritten. [existingNames] are the names of that folder as listed. False when there was nothing to do.
     */
    fun keepBoth(localId: String, existingNames: Collection<String>): Boolean {
        val j = store.load().firstOrNull { it.localId == localId && it.state == UploadState.BLOCKED && it.blocked == BlockReason.CONFLICT } ?: return false
        val folder = FilePath.parent(j.request.path)
        val taken = ArrayList(existingNames)
        taken += store.load().filter { it.active && it.localId != localId && it.space == j.space && FilePath.parent(it.request.path) == folder }.map { FilePath.name(it.request.path) }
        val name = FilesNames.uniqueName(FilePath.name(j.request.path), taken, names)
        if (enqueue(j.space, folder, name, j.request.size, j.source, taken) !is EnqueueResult.Queued) return false
        store.remove(localId); refresh()
        return true
    }

    /** Forgets a job that is over (done, cancelled) or that the person gives up on. A job in doubt (committing, checking) stays. */
    fun dismiss(localId: String) {
        val j = store.load().firstOrNull { it.localId == localId } ?: return
        if (j.state == UploadState.COMMITTING || j.state == UploadState.CHECKING) return
        store.remove(localId); refresh()
    }

    private fun refresh() { _jobs.value = store.load() }

    companion object { const val PROGRESS_EVERY_MS = 250L }
}

/** A file another app sent: [ref] is what [UploadSource.read] reads (the platform copied it to private storage first: the sender's grant ends with the receiving screen). */
class IncomingFile(val name: String, val size: Long, val ref: String)
