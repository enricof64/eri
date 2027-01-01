// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import io.github.enricof64.eri.files.UploadState
import io.github.enricof64.eri.files.UploadWorkPlan
import io.github.enricof64.eri.files.WorkNext
import io.github.enricof64.eri.files.R
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import java.util.concurrent.TimeUnit

/**
 * Scheduling of the upload queue. ONE kind of work per profile, appended (a kick during a run is not lost: it runs after, and finds
 * nothing to do if the first run already took it) and needing a network. Backoff of a failed run is exponential; the queue has its own
 * backoff per job, which the worker reads from [UploadWorkPlan].
 */
object UploadWork {
    private const val OWNER = "owner"

    private fun request(owner: String, delayMs: Long) = OneTimeWorkRequestBuilder<UploadWorker>()
        .setInputData(workDataOf(OWNER to owner))
        .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
        .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
        .apply { if (delayMs > 0) setInitialDelay(delayMs, TimeUnit.MILLISECONDS) }
        .build()

    private fun unique(owner: String) = "files-upload-$owner"

    /** Something was queued (or the app opened with jobs waiting): run the queue now. */
    fun kick(context: Context, owner: String) {
        WorkManager.getInstance(context).enqueueUniqueWork(unique(owner), ExistingWorkPolicy.APPEND_OR_REPLACE, request(owner, 0))
    }

    /**
     * A job is in a long backoff: come back when it is due, without holding a worker. Its OWN name, replaced by the next one: on the
     * chain of [kick] a delayed request would make every new upload wait behind it.
     */
    fun later(context: Context, owner: String, delayMs: Long) {
        WorkManager.getInstance(context).enqueueUniqueWork(unique(owner) + "-later", ExistingWorkPolicy.REPLACE, request(owner, delayMs))
    }

    /** The profile signed out: its queued runs must not start again. */
    fun cancel(context: Context, owner: String) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(unique(owner))
        wm.cancelUniqueWork(unique(owner) + "-later")
    }

    internal fun owner(d: Data): String? = d.getString(OWNER)
}

/** Runs the profile's upload queue with the app closed. All the decisions are in `UploadManager` and `UploadWorkPlan` (JVM-tested); this is the Android wrapper. */
class UploadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun getForegroundInfo(): ForegroundInfo = info(0)

    override suspend fun doWork(): Result {
        val owner = UploadWork.owner(inputData) ?: return Result.success()
        val container = applicationContext.filesContainer
        val mgr = container.uploadsFor(owner) ?: return Result.success()   // the profile is gone: nothing to upload for it
        mgr.start()
        if (!mgr.hasPending()) {            // nothing to do: no notification, only the housekeeping
            mgr.dismissFinished(); container.sweepIncoming()
            return Result.success()
        }
        // a visible notification keeps a long upload alive; when the system refuses (restricted background start) the run goes on as plain work
        foreground(mgr.jobs.value.count { it.active })
        try {
            var rounds = 0
            while (true) {
                val before = mgr.jobs.value
                val wake = mgr.drain()
                val now = System.currentTimeMillis()
                when (val next = UploadWorkPlan.after(before, mgr.jobs.value, wake, now)) {
                    WorkNext.Finished -> break
                    is WorkNext.WaitHere -> delay(next.ms)
                    is WorkNext.WakeLater -> { UploadWork.later(applicationContext, owner, next.ms); break }
                }
                if (++rounds > 500) { UploadWork.later(applicationContext, owner, 60_000); break }
                foreground(mgr.jobs.value.count { it.active })
            }
        } catch (e: CancellationException) {
            // stopped mid-request (the system, or no network any more)
            // (the manager already put the job that was cut in the state that asks the server first)
            throw e
        } catch (e: Exception) {
            // not a server answer and not a job's own problem (the queue already stops a job whose file is gone): come back later, on
            // its own work name, so new uploads are not held behind a retry of this chain
            UploadWork.later(applicationContext, owner, 60_000)
            return Result.success()
        }
        mgr.dismissFinished()
        container.sweepIncoming()
        notifyBlocked(mgr.jobs.value.count { it.state == UploadState.BLOCKED })
        return Result.success()
    }

    /**
     * Files that stopped and wait for a person (quota, a name clash, access, a source that is gone) would otherwise be found only by
     * opening that folder again: one quiet notification says how many, and opens the app. It goes away when nothing is blocked.
     */
    private fun notifyBlocked(count: Int) {
        val nm = applicationContext.getSystemService(NotificationManager::class.java)
        if (count == 0) { nm.cancel(BLOCKED_ID); return }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm.getNotificationChannel(BLOCKED_CHANNEL) == null) {
                nm.createNotificationChannel(
                    NotificationChannel(BLOCKED_CHANNEL, applicationContext.getString(R.string.upload_blocked_channel), NotificationManager.IMPORTANCE_DEFAULT),
                )
            }
            val open = applicationContext.packageManager.getLaunchIntentForPackage(applicationContext.packageName)
            val pending = open?.let { PendingIntent.getActivity(applicationContext, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT) }
            val n = NotificationCompat.Builder(applicationContext, BLOCKED_CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_files)
                .setContentTitle(applicationContext.getString(R.string.upload_blocked_title))
                .setContentText(applicationContext.getString(R.string.upload_blocked_text, count))
                .setContentIntent(pending).setAutoCancel(true).setOnlyAlertOnce(true)
                .build()
            nm.notify(BLOCKED_ID, n)
        } catch (e: SecurityException) { /* notifications are not allowed: nothing to do */ }
    }

    private suspend fun foreground(left: Int) {
        try { setForeground(info(left)) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* not allowed right now: go on as plain work */ }
    }

    private fun info(left: Int): ForegroundInfo {
        val nm = applicationContext.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, applicationContext.getString(R.string.upload_channel_name), NotificationManager.IMPORTANCE_LOW)
                    .apply { description = applicationContext.getString(R.string.upload_channel_desc) },
            )
        }
        val n = NotificationCompat.Builder(applicationContext, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_files)
            .setContentTitle(applicationContext.getString(R.string.upload_notif_title))
            .setContentText(applicationContext.getString(R.string.upload_notif_text, left))
            .setOngoing(true).setOnlyAlertOnce(true).setSilent(true)
            .setProgress(0, 0, true)
            .build()
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) ForegroundInfo(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC) else ForegroundInfo(NOTIFICATION_ID, n)
    }

    private companion object {
        const val CHANNEL = "uploads"
        const val NOTIFICATION_ID = 7301
        const val BLOCKED_CHANNEL = "uploads-blocked"
        const val BLOCKED_ID = 7302
    }
}
