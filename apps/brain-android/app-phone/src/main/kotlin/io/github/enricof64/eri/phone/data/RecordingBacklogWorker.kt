// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.domain.RecordingBacklog
import io.github.enricof64.eri.phone.domain.RecordingBacklog.Action
import io.github.enricof64.eri.phone.domain.RecordingMeta
import io.github.enricof64.eri.phone.phoneContainerOrNull
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * Housekeeping for the recordings folder: retries what a failed upload left, deletes what is too old or too short, and
 * refreshes the «never record» list. Runs at app start and every few hours when a network exists. The choices are made by
 * the pure [RecordingBacklog]; this class only lists, sends and deletes. Logs only counts, never file names.
 */
object RecordingBacklogSweep {
    private val lock = Mutex()

    suspend fun run(app: PhoneContainer, now: () -> Long = System::currentTimeMillis): Boolean = lock.withLock {
        runCatching { app.refreshNeverRecord() }
        val dir = app.recordingsDir()
        val files = withContext(Dispatchers.IO) { dir.listFiles()?.filter { it.isFile }.orEmpty() }
        if (files.isEmpty()) return@withLock true
        // the recording being made or being sent right now: its start time is in its file name
        val busy = app.recorder.state.value?.startedAtMillis
        val steps = RecordingBacklog.plan(files.map { RecordingBacklog.FileInfo(it.name, it.length()) }, now(), busy)
        var sent = 0; var failed = 0; var deleted = 0
        for (st in steps) {
            val f = File(dir, st.name)
            when (st.action) {
                Action.KEEP -> Unit
                Action.DELETE -> withContext(Dispatchers.IO) {
                    f.delete(); RecordingBacklog.startedAt(st.name)?.let { File(dir, RecordingBacklog.metaName(it)).delete() }
                    deleted++
                }
                Action.RETRY -> {
                    val t = RecordingBacklog.startedAt(st.name) ?: continue
                    val metaFile = File(dir, RecordingBacklog.metaName(t))
                    val meta = withContext(Dispatchers.IO) { runCatching { RecordingMeta.decode(metaFile.readText()) }.getOrNull() }
                    if (meta == null) { failed++; continue }
                    if (app.sendRecording(f, t, meta)) {
                        withContext(Dispatchers.IO) { f.delete(); metaFile.delete() }
                        sent++
                    } else failed++
                }
            }
        }
        if (sent + failed + deleted > 0) Log.i("EriRecBacklog", "sent=$sent failed=$failed deleted=$deleted")
        failed == 0
    }
}

/** WorkManager entry: every few hours, only with a network. A failure waits for the next period (no tight retry loop). */
class RecordingBacklogWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext.phoneContainerOrNull ?: return Result.success()
        runCatching { RecordingBacklogSweep.run(app) }
        return Result.success()
    }

    companion object {
        private const val NAME = "recordings-backlog"

        fun schedule(context: Context) {
            val req = PeriodicWorkRequestBuilder<RecordingBacklogWorker>(6, TimeUnit.HOURS)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.KEEP, req)
        }
    }
}
