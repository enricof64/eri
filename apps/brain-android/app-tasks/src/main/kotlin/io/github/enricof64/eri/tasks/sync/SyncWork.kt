package io.github.enricof64.eri.tasks.sync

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
import io.github.enricof64.eri.tasks.tasksContainer
import java.util.concurrent.TimeUnit

/**
 * Background sync with WorkManager (no GMS): a task added in airplane mode
 * reaches the server as soon as the phone is online, and tasks created by
 * ERI's agents arrive (and get their reminders) without opening the app.
 */
class TasksSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val sync = applicationContext.tasksContainer.activeSync() ?: return Result.success()
        val report = sync.syncNow(force = true) ?: return Result.retry()
        return if (report.offline) Result.retry() else Result.success()
    }
}

object SyncScheduler {
    private const val CHANGE = "tasks-sync-change"
    private const val PERIODIC = "tasks-sync-periodic"

    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    fun afterLocalChange(context: Context) {
        val req = OneTimeWorkRequestBuilder<TasksSyncWorker>()
            .setConstraints(online)
            .setInitialDelay(5, TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(CHANGE, ExistingWorkPolicy.REPLACE, req)
    }

    fun cancelAll(context: Context) {
        WorkManager.getInstance(context).cancelUniqueWork(CHANGE)
        WorkManager.getInstance(context).cancelUniqueWork(PERIODIC)
    }

    /** Every 30 minutes (agents' tasks, other devices), only with a network. */
    fun schedulePeriodic(context: Context) {
        val req = PeriodicWorkRequestBuilder<TasksSyncWorker>(30, TimeUnit.MINUTES).setConstraints(online).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, req)
    }
}
