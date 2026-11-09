package io.github.enricof64.eri.phone.incall

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioManager
import android.os.IBinder
import android.util.Log
import io.github.enricof64.eri.phone.domain.VoipDetect
import io.github.enricof64.eri.phone.domain.VoipPolicy
import io.github.enricof64.eri.phone.phoneContainerOrNull

/**
 * Watches for VoIP calls of OTHER apps (SPEC §189.27) WITHOUT any overlay. It runs only when
 * «Registra le chiamate delle altre app» is on. It is a foreground service with a silent,
 * low-importance notification (reused as the recording one), listening to the audio mode: when
 * the phone enters MODE_IN_COMMUNICATION and an app other than ERI or a dialer is on a call, it
 * asks the shell which app it is and, per the person's choice, records at once or posts a quiet
 * «Registra» notification. Nothing heads-up, no sound, auto-dismissed when the call ends.
 */
class VoipMonitorService : Service() {
    private lateinit var audio: AudioManager
    private var offered: String? = null
    private var handled = false

    private val modeListener = AudioManager.OnModeChangedListener { onMode(it) }

    override fun onCreate() {
        super.onCreate()
        audio = getSystemService(AudioManager::class.java)
        runCatching { CallNotifications.channels(this) }
        start()
        runCatching { audio.addOnModeChangedListener(mainExecutor, modeListener) }
        onMode(audio.mode)
    }

    private fun start() {
        runCatching {
            startForeground(ID, CallNotifications.monitor(this),
                if (android.os.Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0)
        }.onFailure { Log.w(TAG, "monitor foreground refused", it) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    private fun onMode(mode: Int) {
        if (!VoipDetect.inCommunication(mode)) { // call over
            offered = null; handled = false
            CallNotifications.cancelVoip(this)
            // a VoIP recording ends with the call
            phoneContainerOrNull?.recorder?.let { r -> if (r.state.value?.voipPackage != null && r.state.value?.finished == false) r.stop() }
            return
        }
        if (handled) return
        handled = true
        kotlin.concurrent.thread(name = "eri-voip-detect") { detect() }
    }

    private fun detect() {
        val app = phoneContainerOrNull ?: return
        val own = packageName
        val shizuku = app.recorder.shellReady()
        // the app on the call: the shell's view, else nothing (never guess)
        val pkg = (if (shizuku) app.recorder.activeVoipApp() else null)?.takeIf { !VoipPolicy.ignored(it, own) } ?: return
        offered = pkg
        when (VoipPolicy.onCall(pkg, own, app.voipPrefs.map.value, shizuku)) {
            VoipPolicy.Action.NOTHING -> Unit
            VoipPolicy.Action.RECORD_NOW -> app.recorder.startVoip(pkg) { mode ->
                if (mode == io.github.enricof64.eri.phone.domain.CaptureMode.FAILED) CallNotifications.voipOffer(this, pkg, shizuku = true, failed = true)
                else CallNotifications.voipRecording(this, pkg)
            }
            VoipPolicy.Action.OFFER -> CallNotifications.voipOffer(this, pkg, shizuku = shizuku, failed = false)
        }
    }

    override fun onDestroy() {
        runCatching { audio.removeOnModeChangedListener(modeListener) }
        CallNotifications.cancelVoip(this)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        const val ID = 4106
        private const val TAG = "EriVoipMonitor"

        fun sync(context: Context) {
            val on = context.phoneContainerOrNull?.voipPrefs?.enabled == true
            val i = Intent(context, VoipMonitorService::class.java)
            runCatching { if (on) context.startForegroundService(i) else context.stopService(i) }
        }
    }
}
