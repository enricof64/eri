// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.telecom.TelecomManager
import android.telephony.TelephonyCallback
import android.telephony.TelephonyManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The phone's call state as any app may read it (READ_PHONE_STATE): idle,
 * ringing, off-hook. It is all a secondary dialer knows about a call — no
 * mute, no speaker, no hold — and it is enough for the live companion screen
 * (§189.3) and to stop a recording when the call ends.
 */
class CallWatch(context: Context) {
    private val app = context.applicationContext
    enum class State { IDLE, RINGING, OFFHOOK }

    private val _state = MutableStateFlow(State.IDLE)
    val state: StateFlow<State> = _state.asStateFlow()
    /** When the current off-hook began (0 = not in a call). */
    var offHookSince = 0L
        private set
    private var registered = false

    private val callback = object : TelephonyCallback(), TelephonyCallback.CallStateListener {
        override fun onCallStateChanged(state: Int) {
            val s = when (state) {
                TelephonyManager.CALL_STATE_RINGING -> State.RINGING
                TelephonyManager.CALL_STATE_OFFHOOK -> State.OFFHOOK
                else -> State.IDLE
            }
            if (s == State.OFFHOOK && _state.value != State.OFFHOOK) offHookSince = System.currentTimeMillis()
            if (s == State.IDLE) offHookSince = 0L
            _state.value = s
        }
    }

    fun granted() = app.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED

    /** Idempotent; a no-op without the permission (asked with the others on first start). */
    @SuppressLint("MissingPermission") // checked by granted()
    fun start() {
        if (registered || !granted()) return
        runCatching {
            (app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager).registerTelephonyCallback(app.mainExecutor, callback)
            registered = true
        }
    }

    /** Back to the system's in-call screen (mute, speaker, hold and hang-up live there in P1). */
    @SuppressLint("MissingPermission") // checked by granted()
    fun showSystemInCall() {
        if (!granted()) return
        runCatching { (app.getSystemService(Context.TELECOM_SERVICE) as TelecomManager).showInCallScreen(false) }
    }
}
