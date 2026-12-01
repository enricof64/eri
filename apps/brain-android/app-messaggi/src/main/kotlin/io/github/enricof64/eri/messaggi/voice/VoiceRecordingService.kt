// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.voice

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import androidx.core.app.NotificationCompat
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.VoiceCapturePhase
import io.github.enricof64.eri.messaggi.messaggiContainer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Foreground service of type `microphone` that exists only while a voice note is being recorded.
 * It owns NO recorder: the recording lives in the process-level `VoiceCaptureController`; this
 * service's job is to make Android keep the process and its microphone alive when the screen goes
 * off or the app goes to the background, and to show the discreet ongoing notification with
 * Pause/Resume and Finish. Started and stopped by the controller. If notification permission
 * (Android 13+) is denied the service still runs and keeps the microphone legal; only the
 * notification is not shown, nothing else changes.
 */
class VoiceRecordingService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var watcher: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, getString(R.string.voice_rec_channel_name), NotificationManager.IMPORTANCE_LOW).apply {
                setShowBadge(false)
            },
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val session = applicationContext.messaggiContainer.voiceCapture.session
        when (intent?.action) {
            ACTION_TOGGLE_PAUSE -> if (session.state.value.phase == VoiceCapturePhase.PAUSED) session.resume() else session.pause()
            ACTION_FINISH -> session.finish()
        }
        // Must always reach startForeground once startForegroundService was called, even if the
        // session has just ended; the stop below then removes it again.
        val phase = session.state.value.phase
        startForeground(NOTIFICATION_ID, build(phase), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        if (phase == VoiceCapturePhase.IDLE) {
            stopSelf()
            return START_NOT_STICKY
        }
        watcher?.cancel()
        watcher = scope.launch {
            session.state.collect { st ->
                if (st.phase == VoiceCapturePhase.IDLE) {
                    stopSelf()
                } else {
                    getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, build(st.phase))
                }
            }
        }
        // Not sticky: a restarted service with no live recorder would only show a false notification.
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private fun build(phase: VoiceCapturePhase): Notification {
        val paused = phase == VoiceCapturePhase.PAUSED
        val open = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        fun action(code: String, label: Int, req: Int) = NotificationCompat.Action.Builder(
            0, getString(label),
            PendingIntent.getService(
                this, req, Intent(this, VoiceRecordingService::class.java).setAction(code),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            ),
        ).build()
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(getString(if (paused) R.string.voice_rec_notif_paused else R.string.voice_rec_notif_title))
            .setContentIntent(open)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .addAction(action(ACTION_TOGGLE_PAUSE, if (paused) R.string.recording_resume_label else R.string.recording_pause_label, 1))
            .addAction(action(ACTION_FINISH, R.string.voice_rec_notif_finish, 2))
            .build()
    }

    companion object {
        private const val CHANNEL_ID = "voice_recording_v1"
        private const val NOTIFICATION_ID = 4711
        private const val ACTION_TOGGLE_PAUSE = "io.github.enricof64.eri.messaggi.voice.TOGGLE_PAUSE"
        private const val ACTION_FINISH = "io.github.enricof64.eri.messaggi.voice.FINISH"
    }
}
