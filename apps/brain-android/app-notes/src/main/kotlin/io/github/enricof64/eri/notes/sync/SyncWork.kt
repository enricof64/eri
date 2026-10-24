package io.github.enricof64.eri.notes.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.notes.notesContainer
import java.util.concurrent.TimeUnit

/**
 * Background sync with WorkManager (no GMS): Android starts it when the
 * network is there, also with the app closed — so a note written in airplane
 * mode reaches the server as soon as the phone is back online.
 */
class NotesSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val sync = applicationContext.notesContainer.activeSync() ?: return Result.success()
        // Android saw a network: try even if the shared rule still says "offline".
        val report = sync.syncNow(force = true) ?: return Result.retry()
        return when {
            report.offline -> Result.retry()
            else -> Result.success()
        }
    }
}

object SyncScheduler {
    private const val CHANGE = "notes-sync-change"
    private const val PERIODIC = "notes-sync-periodic"

    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** After a local edit: one sync when there is a network (replaces a queued one). */
    fun afterLocalChange(context: Context) {
        val req = OneTimeWorkRequestBuilder<NotesSyncWorker>()
            .setConstraints(online)
            .setInitialDelay(5, TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(CHANGE, ExistingWorkPolicy.REPLACE, req)
    }

    /** Logout of the last profile: nothing left to sync in the background. */
    fun cancelAll(context: Context) {
        WorkManager.getInstance(context).cancelUniqueWork(CHANGE)
        WorkManager.getInstance(context).cancelUniqueWork(PERIODIC)
    }

    /** Pulls what changed on other devices now and then, even if the app is never opened. */
    fun schedulePeriodic(context: Context) {
        val req = PeriodicWorkRequestBuilder<NotesSyncWorker>(1, TimeUnit.HOURS)
            .setConstraints(online)
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, req)
    }
}
