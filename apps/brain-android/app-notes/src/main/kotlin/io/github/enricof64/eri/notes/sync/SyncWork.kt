// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.sync

import android.content.Context
import androidx.work.WorkerParameters
import io.github.enricof64.eri.core.sync.BackgroundSyncWorker
import io.github.enricof64.eri.core.sync.SyncSchedule
import io.github.enricof64.eri.notes.notesContainer

/** Background sync (WorkManager): a note written in airplane mode reaches the server once online. */
class NotesSyncWorker(context: Context, params: WorkerParameters) : BackgroundSyncWorker(context, params) {
    override fun activeSync() = applicationContext.notesContainer.activeSync()
}

/** After a local edit, and every hour (what changed on other devices), only with a network. */
object SyncScheduler : SyncSchedule("notes-sync-change", "notes-sync-periodic", 60, NotesSyncWorker::class.java)
