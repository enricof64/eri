// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.sync

import io.github.enricof64.eri.core.sync.SyncCounts
import io.github.enricof64.eri.core.sync.SyncLoop
import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.dirty
import kotlinx.coroutines.CoroutineScope

/** What the settings page and the top bar show (`lastSyncAt` in epoch ms). */
typealias SyncStatus = io.github.enricof64.eri.core.sync.SyncStatus

/**
 * One per profile: runs [SyncEngine] through the family's [SyncLoop]
 * (debounce, reachability, status); [onSynced] after every sync that reached
 * the server (widget, reminders).
 */
class SyncCoordinator(
    private val store: TaskStore,
    private val engine: SyncEngine,
    reachability: ServerReachability?,
    scope: CoroutineScope,
    /** Delay between a local edit and the sync it triggers (several quick edits, one sync). */
    debounceMs: Long = 1_500,
    private val onSynced: () -> Unit = {},
) : SyncLoop<SyncEngine.Report>(reachability, scope, debounceMs) {
    override suspend fun runSync() = engine.sync()

    override suspend fun counts() = SyncCounts(
        pending = store.dirty().size,
        lastSyncAt = store.meta(SyncEngine.META_LAST_SYNC)?.toLongOrNull(),
        error = store.meta(SyncEngine.META_LAST_ERROR),
    )

    override fun onReport(report: SyncEngine.Report) {
        if (!report.offline) onSynced()
    }
}
