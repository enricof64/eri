// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.core.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/**
 * Background sync with WorkManager (no GMS): Android starts it when the
 * network is there, also with the app closed — so what was written in
 * airplane mode reaches the server as soon as the phone is back online.
 * Each app subclasses it (WorkManager instantiates the class by name).
 */
abstract class BackgroundSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    /** The active profile's sync, null when there is none (nothing to do). */
    protected abstract fun activeSync(): SyncLoop<*>?

    override suspend fun doWork(): Result {
        val sync = activeSync() ?: return Result.success()
        // Android saw a network: try even if the shared rule still says "offline".
        val report = sync.syncNow(force = true) ?: return Result.retry()
        return if (report.offline) Result.retry() else Result.success()
    }
}

/**
 * The two unique WorkManager jobs of an app's sync: one after a local change
 * (replaces a queued one) and a periodic pull. The job names are the app's
 * own and must not change (WorkManager keeps them across updates).
 */
open class SyncSchedule(
    private val changeWork: String,
    private val periodicWork: String,
    private val periodMinutes: Long,
    private val worker: Class<out BackgroundSyncWorker>,
) {
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** After a local edit: one sync when there is a network (replaces a queued one). */
    fun afterLocalChange(context: Context) {
        val req = OneTimeWorkRequest.Builder(worker)
            .setConstraints(online)
            .setInitialDelay(5, TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(changeWork, ExistingWorkPolicy.REPLACE, req)
    }

    /** Logout of the last profile: nothing left to sync in the background. */
    fun cancelAll(context: Context) {
        WorkManager.getInstance(context).cancelUniqueWork(changeWork)
        WorkManager.getInstance(context).cancelUniqueWork(periodicWork)
    }

    /** Pulls what changed elsewhere now and then, even if the app is never opened (only with a network). */
    fun schedulePeriodic(context: Context) {
        val req = PeriodicWorkRequest.Builder(worker, periodMinutes, TimeUnit.MINUTES).setConstraints(online).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(periodicWork, ExistingPeriodicWorkPolicy.KEEP, req)
    }
}
