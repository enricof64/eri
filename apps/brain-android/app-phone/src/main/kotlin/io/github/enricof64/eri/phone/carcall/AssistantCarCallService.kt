// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.app.Notification
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.util.Log
import android.telecom.DisconnectCause
import io.github.enricof64.eri.phone.assistantcall.AssistantCall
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
 * Owns the voice session of a Telecom call with the assistant. Foreground (phoneCall + microphone) for as long as the call
 * lasts, with the ongoing-call notification and its hang-up. The audio route is Telecom's ([AssistantCall] with
 * `telecomManaged`). Logcat tag `EriCarCall`.
 */
class AssistantCarCallService : Service() {
    private var call: AssistantCall? = null
    private var scope: CoroutineScope? = null

    fun setMuted(m: Boolean) { call?.setMuted(m) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_HANGUP) { AssistantCarCall.hangUp(this); return START_NOT_STICKY }
        val app = phoneContainerOrNull
        val name = AssistantFavourite.displayName(app?.profiles?.assistantName())
        val n: Notification = AssistantCarNotifications.ongoing(this, name, hangUp = hangUpIntent(this))
        try {
            startForeground(AssistantCarNotifications.ID_ONGOING, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } catch (e: Exception) {
            Log.w(TAG, "foreground refused: ${e.javaClass.simpleName}")
            AssistantCarCall.hangUp(this, DisconnectCause.ERROR); return START_NOT_STICKY
        }
        if (app == null || call != null) return START_NOT_STICKY
        current = this
        val c = AssistantCall(this, app, telecomManaged = true, callId = intent?.getStringExtra(AssistantCarCall.EXTRA_CALL_ID))
        call = c
        c.start()
        AssistantCarCall.connection?.setActive()
        val s = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        scope = s
        // the session failed for good (server unreachable): the call ends, the system and the car see it end
        s.launch { c.state.collect { st -> if (st.voice.phase == VoicePhase.ERROR) { Log.w(TAG, "session failed"); AssistantCarCall.hangUp(this@AssistantCarCallService, DisconnectCause.ERROR) } } }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        call?.end(); call = null
        scope?.cancel(); scope = null
        if (current === this) current = null
        super.onDestroy()
    }

    companion object {
        private const val TAG = "EriCarCall"
        private const val ACTION_HANGUP = "io.github.enricof64.eri.phone.carcall.HANGUP"
        @Volatile var current: AssistantCarCallService? = null
            private set

        fun startIntent(ctx: Context, callId: String? = null) =
            Intent(ctx, AssistantCarCallService::class.java).apply { callId?.let { putExtra(AssistantCarCall.EXTRA_CALL_ID, it) } }
        fun hangUpIntent(ctx: Context) = Intent(ctx, AssistantCarCallService::class.java).setAction(ACTION_HANGUP)
        fun stop(ctx: Context) { ctx.stopService(startIntent(ctx)) }
    }
}
