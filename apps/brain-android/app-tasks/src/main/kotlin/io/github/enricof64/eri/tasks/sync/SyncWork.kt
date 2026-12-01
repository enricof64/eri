// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.sync

import android.content.Context
import androidx.work.WorkerParameters
import io.github.enricof64.eri.core.sync.BackgroundSyncWorker
import io.github.enricof64.eri.core.sync.SyncSchedule
import io.github.enricof64.eri.tasks.tasksContainer

/**
 * Background sync (WorkManager): a task added in airplane mode reaches the
 * server once online, and tasks created by ERI's agents arrive (and get
 * their reminders) without opening the app.
 */
class TasksSyncWorker(context: Context, params: WorkerParameters) : BackgroundSyncWorker(context, params) {
    override fun activeSync() = applicationContext.tasksContainer.activeSync()
}

/** After a local edit, and every 30 minutes (agents' tasks, other devices), only with a network. */
object SyncScheduler : SyncSchedule("tasks-sync-change", "tasks-sync-periodic", 30, TasksSyncWorker::class.java)
