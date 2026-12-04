// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.download

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.os.SystemClock
import android.util.Log
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.MainActivity
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.download.DownloadState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Servizio in primo piano (`dataSync`) acceso finché [DownloadCenter] ha un
 * download in corso: tiene vivo il processo con lo schermo spento o l'app in
 * background, e mostra la notifica con avanzamento, «Pausa» (tiene il `.part`)
 * e «Annulla» (lo cancella). Il lavoro vero gira nello scope dell'app; qui c'è
 * solo la notifica. Si ferma da solo quando non resta nulla.
 */
class DownloadService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var watching: Job? = null
    private var lastNotify = 0L
    @Volatile private var lastStartId = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStartId = startId
        val center = container.downloads
        // startForeground PRIMA di tutto: avviato con startForegroundService, va chiamato entro pochi secondi.
        try {
            startForeground(NOTIFICATION_ID, notification(center.items.value.values.toList()), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } catch (e: Exception) {
            // Android 12+ può rifiutare un servizio avviato dal background: il download va avanti lo stesso, solo meno protetto.
            Log.w(TAG, "servizio in primo piano rifiutato: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        val id = intent?.getStringExtra(EXTRA_ID)
        when (intent?.action) {
            ACTION_PAUSE -> id?.let(center::pause)
            ACTION_CANCEL -> id?.let(center::cancel)
        }
        if (watching == null) {
            watching = scope.launch {
                center.items.collect { items ->
                    if (items.isEmpty()) {
                        // stopSelfResult con l'ULTIMO avvio: se nel frattempo è partito un altro download, si resta su.
                        stopForeground(STOP_FOREGROUND_REMOVE)
                        stopSelfResult(lastStartId)
                        return@collect
                    }
                    // Al più un aggiornamento al secondo: la notifica non deve rallentare il download.
                    val now = SystemClock.elapsedRealtime()
                    if (now - lastNotify >= 1_000) {
                        lastNotify = now
                        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification(items.values.toList()))
                    }
                }
            }
        }
        return START_NOT_STICKY
    }

    /** Android 15+: limite di 6 ore al giorno per `dataSync`. Si mette in pausa (il `.part` resta). */
    override fun onTimeout(startId: Int, fgsType: Int) {
        Log.w(TAG, "limite di tempo del servizio dataSync raggiunto: metto in pausa")
        container.downloads.items.value.keys.forEach(container.downloads::pause)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private fun notification(items: List<DownloadCenter.Item>): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, getString(io.github.enricof64.eri.R.string.ch_download_name), NotificationManager.IMPORTANCE_LOW).apply {
                    description = getString(io.github.enricof64.eri.R.string.ch_download_desc)
                    setShowBadge(false)
                },
            )
        }
        val first = items.firstOrNull()
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE,
        )
        val b = Notification.Builder(this, CHANNEL)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_PROGRESS)
            .setContentIntent(open)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
        if (first == null) return b.setContentTitle(getString(io.github.enricof64.eri.R.string.download_preparing)).build()
        val more = if (items.size > 1) " (+${items.size - 1})" else ""
        b.setContentTitle("${first.title}$more")
        when (val st = first.state) {
            is DownloadState.Running -> b.setContentText(getString(io.github.enricof64.eri.R.string.download_progress, (st.fraction * 100).toInt(), mb(st.done), mb(st.total)))
                .setProgress(1000, (st.fraction * 1000).toInt(), false)
            is DownloadState.Waiting -> b.setContentText(st.message).setProgress(1000, (st.fraction * 1000).toInt(), false)
            DownloadState.Verifying -> b.setContentText(getString(io.github.enricof64.eri.R.string.download_verifying)).setProgress(0, 0, true)
            is DownloadState.Done -> b.setContentText(first.phase ?: getString(io.github.enricof64.eri.R.string.download_done)).setProgress(0, 0, true)
            is DownloadState.Failed -> b.setContentText(st.message)
            null -> b.setContentText(first.phase ?: getString(io.github.enricof64.eri.R.string.download_starting)).setProgress(0, 0, true)
        }
        first.phase?.let { if (first.state !is DownloadState.Done) b.setSubText(it) }
        b.addAction(Notification.Action.Builder(null, "Pausa", action(ACTION_PAUSE, first.id, 1)).build())
        b.addAction(Notification.Action.Builder(null, "Annulla", action(ACTION_CANCEL, first.id, 2)).build())
        return b.build()
    }

    private fun action(action: String, id: String, req: Int): PendingIntent = PendingIntent.getService(
        this, req, Intent(this, DownloadService::class.java).setAction(action).putExtra(EXTRA_ID, id),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun mb(b: Long) = b / 1_048_576

    companion object {
        private const val TAG = "BrainDownload"
        private const val CHANNEL = "download_modelli"
        private const val NOTIFICATION_ID = 4320
        private const val ACTION_PAUSE = "io.github.enricof64.eri.DOWNLOAD_PAUSE"
        private const val ACTION_CANCEL = "io.github.enricof64.eri.DOWNLOAD_CANCEL"
        private const val EXTRA_ID = "id"

        fun start(context: Context) {
            try {
                ContextCompat.startForegroundService(context, Intent(context, DownloadService::class.java))
            } catch (e: Exception) {
                Log.w(TAG, "servizio di download non avviato (il download prosegue senza): ${e.message}")
            }
        }
    }
}
