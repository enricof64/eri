// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.voice

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.IBinder
import io.github.enricof64.eri.core.designsystem.R as DS
import io.github.enricof64.eri.messaggi.R
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Foreground service of type `mediaPlayback`: exists only while a voice message is loaded. It owns
 * NO player (that is `AudioPlaybackController`, in-process): its job is to make Android keep the
 * process, and therefore the audio, alive when the screen turns off or the app goes to the
 * background, and to expose a MediaSession plus a media notification with play/pause, seek (lock
 * screen / headset buttons) and close. State flows in through [VoicePlaybackBridge]; commands flow
 * back through it. Same shape as [VoiceRecordingService]. With notification permission denied the
 * service still runs and keeps the audio legal; only the notification is hidden.
 */
class VoicePlaybackService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var watcher: Job? = null
    private var session: MediaSession? = null
    private var foreground = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL_ID, getString(R.string.voice_play_channel_name), NotificationManager.IMPORTANCE_LOW).apply {
                setShowBadge(false)
            },
        )
        session = MediaSession(this, "eri-voice").apply {
            setCallback(object : MediaSession.Callback() {
                override fun onPlay() { VoicePlaybackBridge.commands?.play() }
                override fun onPause() { VoicePlaybackBridge.commands?.pause() }
                override fun onSeekTo(pos: Long) { VoicePlaybackBridge.commands?.seekTo(pos.toInt()) }
                override fun onStop() { VoicePlaybackBridge.commands?.stop() }
            })
            isActive = true
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_TOGGLE -> VoicePlaybackBridge.state.value?.let { if (it.playing) VoicePlaybackBridge.commands?.pause() else VoicePlaybackBridge.commands?.play() }
            ACTION_CLOSE -> VoicePlaybackBridge.commands?.stop()
        }
        // startForegroundService() obliges a startForeground() within seconds, even if the note has
        // just ended; the stopSelf below then removes it again.
        val snap = VoicePlaybackBridge.state.value
        enterForeground(build(snap))
        if (snap == null) {
            stopSelf()
            return START_NOT_STICKY
        }
        watcher?.cancel()
        watcher = scope.launch {
            VoicePlaybackBridge.state.collect { s ->
                if (s == null) {
                    stopSelf()
                } else {
                    render(s)
                }
            }
        }
        // Not sticky: a restarted service with no live player would only show a false notification.
        return START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        VoicePlaybackBridge.commands?.stop()
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        scope.cancel()
        session?.let { it.isActive = false; it.release() }
        session = null
        super.onDestroy()
    }

    private fun render(s: VoicePlaybackBridge.Snapshot) {
        session?.setPlaybackState(
            PlaybackState.Builder()
                .setActions(PlaybackState.ACTION_PLAY or PlaybackState.ACTION_PAUSE or PlaybackState.ACTION_PLAY_PAUSE or PlaybackState.ACTION_SEEK_TO or PlaybackState.ACTION_STOP)
                .setState(if (s.playing) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED, s.positionMs.toLong(), if (s.playing) s.speed else 0f)
                .build(),
        )
        val n = build(s)
        if (s.playing) {
            enterForeground(n)
        } else {
            // Paused: no reason to stay foreground; keep the (now dismissible) notification so it can be resumed.
            if (foreground) {
                stopForeground(STOP_FOREGROUND_DETACH)
                foreground = false
            }
            getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, n)
        }
    }

    private fun enterForeground(n: Notification) {
        // From a notification/headset action while the app is in the background this can be refused
        // by the system; the notification is then simply posted and playback is not promoted.
        runCatching {
            startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
            foreground = true
        }.onFailure { getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, n) }
    }

    private fun build(s: VoicePlaybackBridge.Snapshot?): Notification {
        val playing = s?.playing == true
        val open = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        fun action(code: String, icon: Int, label: Int, req: Int) = Notification.Action.Builder(
            Icon.createWithResource(this, icon), getString(label),
            PendingIntent.getService(
                this, req, Intent(this, VoicePlaybackService::class.java).setAction(code),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            ),
        ).build()
        val style = Notification.MediaStyle().setShowActionsInCompactView(0, 1)
        session?.let { style.setMediaSession(it.sessionToken) }
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setContentTitle(s?.title ?: getString(R.string.voice_play_notif_title))
            .setContentText(getString(R.string.voice_play_notif_title))
            .setContentIntent(open)
            .setOngoing(playing)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_TRANSPORT)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .addAction(
                if (playing) action(ACTION_TOGGLE, android.R.drawable.ic_media_pause, R.string.voice_play_notif_pause, 1)
                else action(ACTION_TOGGLE, android.R.drawable.ic_media_play, R.string.voice_play_notif_play, 1),
            )
            .addAction(action(ACTION_CLOSE, android.R.drawable.ic_menu_close_clear_cancel, R.string.voice_play_notif_close, 2))
            .setStyle(style)
            .build()
    }

    companion object {
        private const val CHANNEL_ID = "voice_playback_v1"
        private const val NOTIFICATION_ID = 4712
        private const val ACTION_TOGGLE = "io.github.enricof64.eri.messaggi.voice.PLAYBACK_TOGGLE"
        private const val ACTION_CLOSE = "io.github.enricof64.eri.messaggi.voice.PLAYBACK_CLOSE"
    }
}
