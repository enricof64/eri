package io.github.enricof64.eri.notes.sync

import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the settings page and the autosave indicator show. */
data class SyncStatus(
    val running: Boolean = false,
    /** Seconds since the epoch of the last complete sync. */
    val lastSyncAt: Long? = null,
    /** Notes with changes not on the server yet (tombstones included). */
    val pending: Int = 0,
    /** Conflict copies not resolved yet. */
    val conflicts: Int = 0,
    /** Last server error code that stopped a sync (`notes.not_configured`, …), null when fine. */
    val error: String? = null,
    /** The last attempt could not reach the server. */
    val offline: Boolean = false,
)

/**
 * One per profile: runs [SyncEngine] for the UI, the WorkManager job and the
 * "network is back" signal, one sync at a time (the engine's own lock), and
 * feeds the family's shared reachability rule (`core:network`): an
 * unreachable server is marked, a successful sync clears it.
 */
class SyncCoordinator(
    private val store: NoteStore,
    private val engine: SyncEngine,
    private val reachability: ServerReachability?,
    private val scope: CoroutineScope,
    /** Delay between a local edit and the sync it triggers (typing does not sync every keystroke). */
    private val debounceMs: Long = 2_000,
) {
    private val _status = MutableStateFlow(SyncStatus())
    val status: StateFlow<SyncStatus> = _status.asStateFlow()

    private val _conflicts = MutableSharedFlow<List<String>>(extraBufferCapacity = 4)
    /** Local ids of conflict copies, each time a sync makes some (the UI says so once). */
    val conflictsMade: SharedFlow<List<String>> = _conflicts.asSharedFlow()

    private var pendingJob: Job? = null

    /** Re-reads counters and the last sync time from the store. */
    suspend fun refresh() {
        val dirty = store.dirty().size
        val conflicts = store.list(NoteQuery()).count { it.conflict }
        val last = store.meta(SyncEngine.META_LAST_SYNC)?.toLongOrNull()
        val err = store.meta(SyncEngine.META_LAST_ERROR)
        _status.update { it.copy(pending = dirty, conflicts = conflicts, lastSyncAt = last, error = err) }
    }

    /**
     * Syncs now. [force] = also when the shared rule says "offline" (the
     * "Sync now" button, the WorkManager job that Android started because the
     * network is there). Returns null when skipped.
     */
    suspend fun syncNow(force: Boolean = false): SyncEngine.Report? {
        if (!force && reachability?.online() == false) {
            refresh()
            return null
        }
        _status.update { it.copy(running = true) }
        val report = try {
            engine.sync()
        } catch (e: CancellationException) {
            _status.update { it.copy(running = false) }
            throw e
        }
        if (report.offline) reachability?.markServerFailure() else reachability?.markServerOk()
        _status.update { it.copy(running = false, offline = report.offline) }
        refresh()
        if (report.conflictCopies.isNotEmpty()) _conflicts.tryEmit(report.conflictCopies)
        return report
    }

    /** Logout: drop a queued sync (a running one ends by itself; nothing new starts from here). */
    fun stop() {
        pendingJob?.cancel()
        pendingJob = null
    }

    /**
     * A local edit: sync shortly, unless offline (then the WorkManager job waits for the network).
     * Typing again restarts the wait, never a sync already running: that one is launched on its
     * own, outside [pendingJob] (cancelling it mid-write is what made false conflicts).
     */
    fun requestSoon() {
        pendingJob?.cancel()
        pendingJob = scope.launch {
            refresh()
            delay(debounceMs)
            scope.launch { syncNow() }
        }
    }
}
