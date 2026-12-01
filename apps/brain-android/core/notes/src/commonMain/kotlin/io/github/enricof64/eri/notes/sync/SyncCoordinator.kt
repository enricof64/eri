// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.sync

import io.github.enricof64.eri.core.sync.SyncCounts
import io.github.enricof64.eri.core.sync.SyncLoop
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow

/** What the settings page and the autosave indicator show (`lastSyncAt` in seconds). */
typealias SyncStatus = io.github.enricof64.eri.core.sync.SyncStatus

/**
 * One per profile: runs [SyncEngine] through the family's [SyncLoop]
 * (debounce, reachability, status); here only what is ERI Note's own — the
 * conflict count and the conflict copies a sync made.
 */
class SyncCoordinator(
    private val store: NoteStore,
    private val engine: SyncEngine,
    reachability: ServerReachability?,
    scope: CoroutineScope,
    /** Delay between a local edit and the sync it triggers (typing does not sync every keystroke). */
    debounceMs: Long = 2_000,
) : SyncLoop<SyncEngine.Report>(reachability, scope, debounceMs) {
    private val _conflicts = MutableSharedFlow<List<String>>(extraBufferCapacity = 4)
    /** Local ids of conflict copies, each time a sync makes some (the UI says so once). */
    val conflictsMade: SharedFlow<List<String>> = _conflicts.asSharedFlow()

    override suspend fun runSync() = engine.sync()

    override suspend fun counts() = SyncCounts(
        pending = store.dirty().size,
        lastSyncAt = store.meta(SyncEngine.META_LAST_SYNC)?.toLongOrNull(),
        error = store.meta(SyncEngine.META_LAST_ERROR),
        conflicts = store.list(NoteQuery()).count { it.conflict },
    )

    override fun onReport(report: SyncEngine.Report) {
        if (report.conflictCopies.isNotEmpty()) _conflicts.tryEmit(report.conflictCopies)
    }
}
