// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CallLog
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.R
import io.github.enricof64.eri.download.NetworkWatcher
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.calls.LoggedCall
import io.github.enricof64.eri.shared.calls.RecorderWatch
import io.github.enricof64.eri.shared.download.DownloadError
import kotlinx.coroutines.delay
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit

/**
 * Pianificazione di P7 con WorkManager:
 * - `calls-periodic` ogni ora (recupero: chiamate finite a telefono spento,
 *   upload rimandati per il Wi-Fi, indice della rubrica vecchio di 12 h);
 * - `calls-scan` una volta, ~20 s dopo la fine di una chiamata (REPLACE: due
 *   chiamate di fila = una scansione sola).
 */
object CallsWork {
    private const val PERIODIC = "calls-periodic"
    private const val ONCE = "calls-scan"

    private fun constraints() = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** All'avvio dell'app e a ogni cambio delle impostazioni: periodico acceso solo se serve. */
    fun ensure(context: Context) {
        val s = CallSettings.get(context)
        val wm = WorkManager.getInstance(context)
        if (s.importEnabled || s.cardEnabled) {
            wm.enqueueUniquePeriodicWork(
                PERIODIC, ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<CallsWorker>(1, TimeUnit.HOURS).setConstraints(constraints()).build(),
            )
        } else {
            wm.cancelUniqueWork(PERIODIC)
        }
    }

    fun scanSoon(context: Context, delaySeconds: Long = 0) {
        WorkManager.getInstance(context).enqueueUniqueWork(
            ONCE, ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<CallsWorker>()
                .setInitialDelay(delaySeconds, TimeUnit.SECONDS)
                .setConstraints(constraints()).build(),
        )
    }

    // Uno solo per processo: si registra ai callback di rete una volta.
    @Volatile private var watcher: NetworkWatcher? = null

    /** null = si può caricare; altrimenti il motivo per aspettare (VPN-aware, come i download). */
    suspend fun networkBlock(context: Context, wifiOnly: Boolean): DownloadError? {
        val w = watcher ?: synchronized(this) {
            watcher ?: NetworkWatcher(context.applicationContext).also { watcher = it }
        }.also { delay(1_500) }   // appena creato: lascia arrivare i callback delle reti fisiche
        return w.block(wifiOnly)
    }

    /** Un giro completo (worker, «Scansiona ora», hook di debug). Ritorna true se va ripetuto. */
    suspend fun runOnce(context: Context): Boolean {
        val s = CallSettings.get(context)
        if ((s.cardEnabled || s.importEnabled) && CallsCore.indexStale(context)) CallsCore.syncIndex(context)
        if (!s.importEnabled || s.treeUri == null) return false
        val block = networkBlock(context, s.wifiOnly)
        val retry = if (block != null) {
            s.lastScanResult = if (block == DownloadError.METERED) "In attesa del Wi-Fi" else "Senza rete"
            true
        } else {
            val out = RecordingsScanner.scan(context)
            s.lastScanResult = out.message
            Log.i(CallsCore.TAG, "scansione: ${out.message}")
            out.retry
        }
        s.lastScanAt = System.currentTimeMillis()
        checkRecorder(context)
        return retry
    }

    /** «Il registratore sembra spento»: al massimo una notifica al giorno. */
    private fun checkRecorder(context: Context) {
        val s = CallSettings.get(context)
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALL_LOG) != PackageManager.PERMISSION_GRANTED) return
        val now = System.currentTimeMillis()
        val calls = mutableListOf<LoggedCall>()
        runCatching {
            context.contentResolver.query(
                CallLog.Calls.CONTENT_URI,
                arrayOf(CallLog.Calls.DATE, CallLog.Calls.DURATION, CallLog.Calls.TYPE),
                "${CallLog.Calls.DATE} > ?", arrayOf((now - 72 * 3_600_000L).toString()), null,
            )?.use { c ->
                while (c.moveToNext()) {
                    val start = c.getLong(0); val dur = c.getLong(1); val type = c.getInt(2)
                    val answered = (type == CallLog.Calls.INCOMING_TYPE || type == CallLog.Calls.OUTGOING_TYPE) && dur > 0
                    calls += LoggedCall(start + dur * 1000, dur, answered)
                }
            }
        }.onFailure { Log.w(CallsCore.TAG, "registro chiamate illeggibile: ${it.message}"); return }
        val newest = s.newestRecordingMillis.takeIf { it > 0 }
        val w = RecorderWatch.check(newest, calls, now)
        if (w == null) { s.recorderWarning = null; return }
        val since = newest?.let { " dal " + SimpleDateFormat("d MMMM", Locale.getDefault()).format(Date(it)) } ?: ""
        val text = "${w.missedCalls} chiamate senza registrazione$since. Controlla ShizuCallRecorder " +
            "(registrazione automatica accesa?) e Shizuku: dopo un riavvio va riattivato."
        s.recorderWarning = text
        if (now - s.recorderWarnedAt < 24 * 3_600_000L || !Notifier.canNotify(context)) return
        s.recorderWarnedAt = now
        val pi = PendingIntent.getActivity(context, 0x7a12, Notifier.openIntent(context, "brain://calls"),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = NotificationCompat.Builder(context, CallerCard.CHANNEL_ID)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setContentTitle("Il registratore delle chiamate sembra spento")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(pi).setAutoCancel(true)
            .build()
        try { NotificationManagerCompat.from(context).notify(0x7a12, n) } catch (_: SecurityException) { }
    }
}

class CallsWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        if (CallsWork.runOnce(applicationContext) && runAttemptCount < 5) Result.retry() else Result.success()
    } catch (e: Exception) {
        Log.w(CallsCore.TAG, "giro delle chiamate fallito: $e")
        if (runAttemptCount < 3) Result.retry() else Result.failure()
    }
}
