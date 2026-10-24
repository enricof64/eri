package io.github.enricof64.eri.tasks.sync

import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.dirty
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the settings page and the top bar show. */
data class SyncStatus(
    val running: Boolean = false,
    /** Epoch ms of the last complete sync. */
    val lastSyncAt: Long? = null,
    /** Tasks with changes not on the server yet (tombstones included). */
    val pending: Int = 0,
    /** Last server error code that stopped a sync (`tasks.not_configured`, …), null when fine. */
    val error: String? = null,
    /** The last attempt could not reach the server. */
    val offline: Boolean = false,
)

/**
 * One per profile: runs [SyncEngine] for the UI, the WorkManager job and the
 * "network is back" signal, one sync at a time (the engine's lock), and feeds
 * the family's shared reachability rule (`core:network`).
 */
class SyncCoordinator(
    private val store: TaskStore,
    private val engine: SyncEngine,
    private val reachability: ServerReachability?,
    private val scope: CoroutineScope,
    /** Delay between a local edit and the sync it triggers (several quick edits, one sync). */
    private val debounceMs: Long = 1_500,
    private val onSynced: () -> Unit = {},
) {
    private val _status = MutableStateFlow(SyncStatus())
    val status: StateFlow<SyncStatus> = _status.asStateFlow()
    private var pendingJob: Job? = null

    suspend fun refresh() {
        val dirty = store.dirty().size
        val last = store.meta(SyncEngine.META_LAST_SYNC)?.toLongOrNull()
        val err = store.meta(SyncEngine.META_LAST_ERROR)
        _status.update { it.copy(pending = dirty, lastSyncAt = last, error = err) }
    }

    /** Syncs now. [force] = also when the shared rule says "offline". Null when skipped. */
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
        if (!report.offline) onSynced()
        return report
    }

    fun stop() {
        pendingJob?.cancel()
        pendingJob = null
    }

    /** A local edit: sync shortly, unless offline (then the WorkManager job waits for the network). */
    fun requestSoon() {
        pendingJob?.cancel()
        pendingJob = scope.launch {
            refresh()
            delay(debounceMs)
            syncNow()
        }
    }
}
