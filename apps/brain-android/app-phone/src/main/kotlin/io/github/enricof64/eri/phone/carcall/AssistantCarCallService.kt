// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.Manifest
import android.app.Notification
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.util.Log
import android.telecom.DisconnectCause
import io.github.enricof64.eri.phone.assistantcall.AssistantCall
import io.github.enricof64.eri.phone.assistantcall.AssistantCallHost
import io.github.enricof64.eri.phone.assistantcall.AssistantCallLifecycle
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.profile.assistantName
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Owns the voice session of EVERY live call with the assistant: the in-app call (Favourites row, [AssistantCallActivity] only renders
 * it through [AssistantCallHost]) and the Telecom one (car, Bluetooth, the assistant ringing). Foreground (phoneCall + microphone)
 * for as long as the call lasts, with the ongoing-call notification (name, elapsed time, hang-up, tap = back to the call screen).
 * The call therefore survives rotation, folding, another app and the screen off; it ends only on hang-up, the assistant, the
 * existing watchdog, or the link lost for good (the session retries by itself first). The audio route is Telecom's only when the
 * call is a Telecom one ([AssistantCall] with `telecomManaged`). Logcat tag `EriCarCall`.
 */
class AssistantCarCallService : Service() {
    private var call: AssistantCall? = null
    private var inApp = false
    private var scope: CoroutineScope? = null

    fun setMuted(m: Boolean) { call?.setMuted(m) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_HANGUP) { AssistantCarCall.hangUp(this); return START_NOT_STICKY }
        val app = phoneContainerOrNull
        val wantsInApp = intent?.getBooleanExtra(EXTRA_IN_APP, false) == true
        val callId = intent?.getStringExtra(AssistantCarCall.EXTRA_CALL_ID)
        val name = AssistantFavourite.displayName(app?.profiles?.assistantName())
        val existing = call
        if (existing != null && !AssistantCallLifecycle.replaceOnStart(existing.active, wantsInApp == inApp, callId != null)) {
            return START_NOT_STICKY // the same call is already running: the screen attaches to it
        }
        // Android 14+: a microphone foreground service may only start with the permission granted; without it, never open the mic
        val micOk = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        val n: Notification = AssistantCarNotifications.ongoing(this, name, hangUp = hangUpIntent(this), startedAtMs = System.currentTimeMillis())
        try {
            val type = ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL or (if (micOk) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)
            startForeground(AssistantCarNotifications.ID_ONGOING, n, type)
        } catch (e: Exception) {
            Log.w(TAG, "foreground refused: ${e.javaClass.simpleName}")
            AssistantCarCall.hangUp(this, DisconnectCause.ERROR); return START_NOT_STICKY
        }
        if (app == null || !micOk) {
            Log.w(TAG, "cannot run the call: no account or no microphone permission")
            AssistantCarCall.hangUp(this, DisconnectCause.ERROR); return START_NOT_STICKY
        }
        // a replaced or stale call: give back its socket, microphone and audio focus before the new one takes them
        endCall()
        current = this
        inApp = wantsInApp
        val c = AssistantCall(this, app, telecomManaged = !wantsInApp, callId = callId)
        call = c
        c.start()
        AssistantCallHost.publish(c)
        AssistantCarCall.connection?.takeIf { !wantsInApp }?.setActive()
        val s = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        scope = s
        // the session failed for good (its own reconnect window is over): the call ends and says why
        s.launch {
            c.state.collect { st ->
                if (st.voice.phase == VoicePhase.ERROR) {
                    Log.w(TAG, "session failed")
                    AssistantCarNotifications.lost(this@AssistantCarCallService, name)
                    AssistantCarCall.hangUp(this@AssistantCarCallService, DisconnectCause.ERROR)
                }
            }
        }
        return START_NOT_STICKY
    }

    private fun endCall() {
        scope?.cancel(); scope = null
        call?.let { AssistantCallHost.clear(it); it.end() }
        call = null
    }

    override fun onDestroy() {
        endCall()
        if (current === this) current = null
        AssistantCarCall.onServiceGone()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "EriCarCall"
        private const val ACTION_HANGUP = "io.github.enricof64.eri.phone.carcall.HANGUP"
        private const val EXTRA_IN_APP = "io.github.enricof64.eri.phone.extra.IN_APP_CALL"
        @Volatile var current: AssistantCarCallService? = null
            private set

        fun startIntent(ctx: Context, callId: String? = null) =
            Intent(ctx, AssistantCarCallService::class.java).apply { callId?.let { putExtra(AssistantCarCall.EXTRA_CALL_ID, it) } }
        /** The call started from the Favourites row: no Telecom, the app's own audio route. */
        fun inAppIntent(ctx: Context) = Intent(ctx, AssistantCarCallService::class.java).putExtra(EXTRA_IN_APP, true)
        fun hangUpIntent(ctx: Context) = Intent(ctx, AssistantCarCallService::class.java).setAction(ACTION_HANGUP)
        fun stop(ctx: Context) { ctx.stopService(startIntent(ctx)) }
    }
}
