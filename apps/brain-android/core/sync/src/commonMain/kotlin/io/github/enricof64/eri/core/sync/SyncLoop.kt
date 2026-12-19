// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync

import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What a sync engine's report must tell the loop. */
interface SyncOutcome {
    /** The server was unreachable: the sync stopped, everything is still queued. */
    val offline: Boolean
}

/** What the settings page, the top bar and the autosave indicator show. */
data class SyncStatus(
    val running: Boolean = false,
    /** Time of the last complete sync, in the unit the app's store records (ERI Note: seconds, ERI Task: ms). */
    val lastSyncAt: Long? = null,
    /** Items with changes not on the server yet (tombstones included). */
    val pending: Int = 0,
    /** Conflict copies not resolved yet (ERI Note; 0 elsewhere). */
    val conflicts: Int = 0,
    /** Last server error code that stopped a sync (`notes.not_configured`, …), null when fine. */
    val error: String? = null,
    /** The last attempt could not reach the server. */
    val offline: Boolean = false,
)

/** The counters [SyncLoop.refresh] reads from the app's store. */
data class SyncCounts(val pending: Int, val lastSyncAt: Long?, val error: String?, val conflicts: Int = 0)

/**
 * The part of an offline-first app's sync that does not depend on what is
 * synced (ERI Note, ERI Task): one per profile, it runs the app's engine for
 * the UI, the WorkManager job and the "network is back" signal, one sync at a
 * time (the engine's own lock), and feeds the family's shared reachability
 * rule (`core:network`): an unreachable server is marked, a successful sync
 * clears it.
 */
abstract class SyncLoop<R : SyncOutcome>(
    private val reachability: ServerReachability?,
    private val scope: CoroutineScope,
    /** Delay between a local edit and the sync it triggers (typing does not sync every keystroke). */
    private val debounceMs: Long,
) {
    private val _status = MutableStateFlow(SyncStatus())
    val status: StateFlow<SyncStatus> = _status.asStateFlow()

    private var pendingJob: Job? = null

    /** One full sync by the app's engine. */
    protected abstract suspend fun runSync(): R

    /** Counters and the last sync time, from the app's store. */
    protected abstract suspend fun counts(): SyncCounts

    /** After every sync that ran (not after a skipped one). */
    protected open fun onReport(report: R) {}

    /** Re-reads counters and the last sync time from the store. */
    suspend fun refresh() {
        val c = counts()
        _status.update { it.copy(pending = c.pending, conflicts = c.conflicts, lastSyncAt = c.lastSyncAt, error = c.error) }
    }

    /**
     * Syncs now. [force] = also when the shared rule says "offline" (the
     * "Sync now" button, the WorkManager job that Android started because the
     * network is there). Returns null when skipped.
     */
    suspend fun syncNow(force: Boolean = false): R? {
        if (!force && reachability?.online() == false) {
            refresh()
            return null
        }
        _status.update { it.copy(running = true) }
        val report = try {
            runSync()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // The engine blew up (disk full, locked database, a bug): the indicator must stop and the
            // app must not crash from the launch in requestSoon; the next sync starts clean.
            _status.update { it.copy(error = e::class.simpleName ?: "sync.failed") }
            return null
        } finally {
            _status.update { it.copy(running = false) }
        }
        if (report.offline) reachability?.markServerFailure() else reachability?.markServerOk()
        _status.update { it.copy(offline = report.offline) }
        refresh()
        onReport(report)
        return report
    }

    /** Logout: drop a queued sync (a running one ends by itself; nothing new starts from here). */
    fun stop() {
        pendingJob?.cancel()
        pendingJob = null
    }

    /**
     * A local edit: sync shortly, unless offline (then the WorkManager job waits for the network).
     * Editing again restarts the wait, never a sync already running: that one is launched on its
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
