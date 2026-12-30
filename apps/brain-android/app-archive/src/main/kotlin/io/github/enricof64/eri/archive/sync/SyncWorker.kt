// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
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
import io.github.enricof64.eri.archive.app.archiveContainer
import io.github.enricof64.eri.files.FilesEndpoint
import java.util.concurrent.TimeUnit

/**
 * One pass of the engine for the sync folder, from WorkManager (spec 1000.4, docs/dev/eri-files-shared-folders.md section 4).
 * A pass that is not finished (the server did not answer, work is left) asks the system to try again later with a backoff; one that
 * needs the person (a revoked token, a mass delete, a full disk) ends the job and is shown on the home screen.
 */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext.archiveContainer
        val store = SyncStore(AndroidSyncPrefs(applicationContext))
        val folder = store.folder() ?: return Result.success()
        // the profile the folder was paired with, not whichever is active now: a switch of profile must not repoint the folder
        val profile = app.profiles.state.value.profiles.firstOrNull { it.id == folder.profileId } ?: return Result.success()
        val url = FilesEndpoint.resolve(profile) ?: return Result.success()
        val token = app.profiles.token(profile.id).orEmpty()
        // only a pasted device token lives long enough for a background pass: the shared sign-in's session is short and is not renewed here
        if (!token.startsWith("erif_")) return Result.success()
        val settings = store.settings()
        // the file-event request below runs again after every pass, whatever this one decides
        val rearm = { if (inputData.getBoolean(WATCHING, false)) watch(applicationContext, settings, rearm = true) }
        // a large new file on a metered network: only looked for when it can change the answer (Wi-Fi only is off, the network is metered)
        val largePending = !settings.wifiOnly && settings.largeFilesOnWifi && !unmetered() && connected() &&
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                val since = (SyncRunner(NativeSync).status(folder).lastInStep ?: 0L) * 1000
                SyncPaths.hasLargeSince(java.io.File(folder.dir), SyncRules.LARGE_BYTES, since)
            }
        when (SyncRules.mayRun(settings, unmetered(), connected(), charging(), batteryLow(), largePending)) {
            RunDecision.RUN -> Unit
            else -> { rearm(); return Result.retry() } // the constraints below keep this rare; the periodic request runs it again anyway
        }
        val adopt = store.adopt()
        // the pass is blocking C-level work: off the main thread
        val r = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { SyncRunner(NativeSync).run(folder, url, token, adopt) }
        if (r.state != SyncState.NO_ENGINE && r.errorCode == null) store.adoptDone()
        rearm()
        return if (r.retry) Result.retry() else Result.success()
    }

    private fun caps() = applicationContext.getSystemService(ConnectivityManager::class.java)
        ?.let { cm -> cm.activeNetwork?.let { cm.getNetworkCapabilities(it) } }

    private fun connected() = caps()?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
    private fun unmetered() = caps()?.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) == true
    private fun charging() = applicationContext.getSystemService(BatteryManager::class.java)?.isCharging == true
    private fun batteryLow(): Boolean {
        val bm = applicationContext.getSystemService(BatteryManager::class.java) ?: return false
        val level = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        return !bm.isCharging && level in 0..14
    }

    companion object {
        const val PERIODIC = "archive-sync-periodic"
        const val NOW = "archive-sync-now"
        const val WATCH = "archive-sync-watch"
        private const val WATCHING = "watching"

        fun constraints(s: SyncSettings): Constraints = Constraints.Builder()
            .setRequiredNetworkType(if (s.wifiOnly) NetworkType.UNMETERED else NetworkType.CONNECTED)
            .setRequiresCharging(s.chargingOnly)
            .setRequiresBatteryNotLow(true)
            .build()

        /** Every 15 minutes (the WorkManager floor), under the person's rules. */
        fun schedule(context: Context, s: SyncSettings) {
            val req = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
                .setConstraints(constraints(s))
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.UPDATE, req)
            // new rules mean new constraints: the file-event request is made again
            WorkManager.getInstance(context).cancelUniqueWork(WATCH)
            watch(context, s)
        }

        /**
         * The file-event accelerator (slice A7): a pass soon after something new lands in Download, instead of waiting for the next period.
         * WorkManager's content trigger on the media store waits for 2 minutes of quiet (a download in progress is not sent half-written) and
         * never longer than 15 minutes, and obeys the same rules as every pass. The periodic request stays: it is the safety net.
         * The request is armed again after each run ([rearm]).
         */
        fun watch(context: Context, s: SyncSettings, rearm: Boolean = false) {
            val uri = android.provider.MediaStore.Downloads.EXTERNAL_CONTENT_URI
            val c = Constraints.Builder()
                .setRequiredNetworkType(if (s.wifiOnly) NetworkType.UNMETERED else NetworkType.CONNECTED)
                .setRequiresCharging(s.chargingOnly)
                .setRequiresBatteryNotLow(true)
                .addContentUriTrigger(uri, true)
                .setTriggerContentUpdateDelay(2, TimeUnit.MINUTES)
                .setTriggerContentMaxDelay(15, TimeUnit.MINUTES)
                .build()
            val req = OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(c).setInputData(androidx.work.workDataOf(WATCHING to true)).build()
            WorkManager.getInstance(context).enqueueUniqueWork(WATCH, if (rearm) ExistingWorkPolicy.APPEND_OR_REPLACE else ExistingWorkPolicy.KEEP, req)
        }

        /** «Sync now»: one pass at once, still under the person's rules. */
        fun now(context: Context, s: SyncSettings) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(constraints(s)).build()
            WorkManager.getInstance(context).enqueueUniqueWork(NOW, ExistingWorkPolicy.REPLACE, req)
        }

        fun cancel(context: Context) {
            WorkManager.getInstance(context).cancelUniqueWork(PERIODIC)
            WorkManager.getInstance(context).cancelUniqueWork(NOW)
            WorkManager.getInstance(context).cancelUniqueWork(WATCH)
        }
    }
}
