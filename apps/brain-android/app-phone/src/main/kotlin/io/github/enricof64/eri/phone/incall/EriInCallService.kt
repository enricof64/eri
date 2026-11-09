package io.github.enricof64.eri.phone.incall

import android.content.Intent
import android.telecom.Call
import android.telecom.CallAudioState
import android.telecom.CallScreeningService
import android.telecom.InCallService
import android.util.Log
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.phoneContainer
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * ERI Telefono's InCallService (P2, SPEC §189.9): Telecom binds it only while the app
 * holds ROLE_DIALER. Calls stay on the carrier's ConnectionService; this is the UI. A
 * crash here does not stop a call (Telecom keeps it); for emergency calls Telecom also
 * binds the system dialer's UI if ours does not come up.
 */
class EriInCallService : InCallService() {
    override fun onCreate() {
        super.onCreate()
        CallsRegistry.attach(this)
        CallsRegistry.isEmergency = { phoneContainer.calls.isEmergency(it) }
        CallNotifications.channels(this)
        CallsRegistry.onChanged = { calls -> CallNotifications.update(this, calls); stopRecordingIfOver(calls) }
    }

    override fun onCallAdded(call: Call) {
        super.onCallAdded(call)
        CallsRegistry.add(call)
        val ringing = CallModel.state(call.details.state) == CallState.RINGING
        // incoming: the full-screen notification shows the screen (lock screen) or a heads-up;
        // outgoing: the screen right away (the person just pressed «Chiama» somewhere)
        if (!ringing) runCatching {
            startActivity(Intent(this, InCallActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }.onFailure { Log.w(TAG, "in-call screen not started", it) }
    }

    override fun onCallRemoved(call: Call) {
        super.onCallRemoved(call)
        CallsRegistry.remove(call)
    }

    @Deprecated("CallAudioState is still the only route API on Android 12–13")
    @Suppress("DEPRECATION")
    override fun onCallAudioStateChanged(audioState: CallAudioState?) {
        super.onCallAudioStateChanged(audioState)
        CallsRegistry.audio(audioState)
    }

    override fun onDestroy() {
        CallsRegistry.onChanged = null
        CallsRegistry.detach()
        CallNotifications.cancelCall(this)
        phoneContainer.recorder.stop()
        super.onDestroy()
    }

    /** The recording ends with the call it records (the uploader sends it). */
    private fun stopRecordingIfOver(calls: List<CallUi>) {
        if (calls.none { it.state == CallState.ACTIVE || it.state == CallState.HOLDING }) phoneContainer.recorder.stop()
    }

    private companion object { const val TAG = "EriInCall" }
}

/**
 * Hybrid mode (SPEC §189.12): with ROLE_CALL_SCREENING only — Samsung Phone stays the
 * default dialer with Bixby Text Call, Smart Call and its recorder — ERI is told about
 * each incoming call before it rings. It ALWAYS lets the call through at once (the answer
 * is due within seconds and ERI never blocks on a guess); then, for a number that is not
 * a contact and only if «Cerca online» is on, it looks it up and posts what it found.
 */
class EriScreeningService : CallScreeningService() {
    override fun onScreenCall(callDetails: Call.Details) {
        respondToCall(callDetails, CallResponse.Builder().build())
        if (callDetails.callDirection != Call.Details.DIRECTION_INCOMING) return
        val number = callDetails.handle?.schemeSpecificPart?.takeIf { it.isNotBlank() } ?: return
        val app = phoneContainer
        if (app.calls.isEmergency(number) || app.provider.isContact(number)) return
        app.scope.launch {
            val r = withTimeoutOrNull(6_000) { app.lookup(number) } ?: return@launch
            val title = when (r.verdict) {
                "spam" -> getString(R.string.screen_spam)
                "likely_spam" -> getString(R.string.screen_likely_spam)
                "business" -> r.label ?: getString(R.string.screen_business)
                else -> return@launch
            }
            CallNotifications.screening(this@EriScreeningService, title, "$number · ${r.label ?: r.sources.firstOrNull()?.host.orEmpty()}")
        }
    }
}
