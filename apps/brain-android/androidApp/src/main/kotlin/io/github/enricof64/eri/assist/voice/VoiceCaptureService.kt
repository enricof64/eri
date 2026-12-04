// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.util.Log
import io.github.enricof64.eri.R

/**
 * Servizio in primo piano di tipo `microphone` (obbligatorio da Android 14 per
 * usare il microfono con un servizio in primo piano): tiene vivo l'ascolto
 * mentre la conversazione continua anche se l'Assist perde la finestra per un
 * attimo — per esempio dopo `open_app` o `navigate`, che portano davanti
 * un'altra app.
 *
 * È un di più, non una condizione: finché il pannello dell'Assist o la chat
 * sono visibili, il microfono funziona anche senza. Se il sistema rifiuta
 * l'avvio (avvio da background non consentito, permesso tolto) lo si scrive
 * nel log e la voce continua lo stesso.
 */
class VoiceCaptureService : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, getString(io.github.enricof64.eri.R.string.ch_voice_name), NotificationManager.IMPORTANCE_LOW).apply {
                    description = getString(io.github.enricof64.eri.R.string.ch_voice_desc)
                    setShowBadge(false)
                },
            )
        }
        val n = PillNotification.build(this, CHANNEL)
        try {
            startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } catch (e: Exception) {
            // ForegroundServiceStartNotAllowedException / SecurityException (Android 14)
            Log.w(VoiceController.TAG, "servizio microfono rifiutato dal sistema: ${e.message}")
            stopSelf()
        }
        return START_NOT_STICKY
    }

    companion object {
        private const val CHANNEL = "voce"
        private const val NOTIFICATION_ID = 4207

        // startService e NON startForegroundService: con quest'ultimo, se il
        // servizio si ferma prima di startForeground (microfono aperto e chiuso
        // in un attimo, o startForeground rifiutato) Android uccide l'app con
        // «did not then call Service.startForeground()». Così invece un rifiuto
        // resta un rifiuto, catturato e scritto nel log.
        fun start(context: Context) {
            try {
                context.startService(Intent(context, VoiceCaptureService::class.java))
            } catch (e: Exception) {
                Log.w(VoiceController.TAG, "servizio microfono non avviato: ${e.message}")
            }
        }

        fun stop(context: Context) {
            runCatching { context.stopService(Intent(context, VoiceCaptureService::class.java)) }
        }
    }
}
