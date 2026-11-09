package io.github.enricof64.eri.phone.incall

import android.content.Intent
import android.telecom.Call
import android.telecom.CallAudioState
import android.telecom.InCallService
import android.util.Log
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.phoneContainer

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
        CallsRegistry.onChanged = { calls ->
            CallNotifications.update(this, calls, recording = phoneContainer.recorder.state.value?.finished == false)
            autoRecord(calls)
            stopRecordingIfOver(calls)
        }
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
        autoTried.clear()
        CallNotifications.cancelCall(this)
        phoneContainer.recorder.stop()
        super.onDestroy()
    }

    private val autoTried = HashSet<String>()

    /**
     * Automatic recording (SPEC §189.21): once per call, when it first becomes active, if the
     * person's rule says so. If the recorder cannot start (Shizuku off, not allowed, the modem
     * refuses), a notification says why — a silent miss would be the worst outcome.
     */
    private fun autoRecord(calls: List<CallUi>) {
        val app = phoneContainer
        val p = CallModel.primary(calls) ?: return
        if (p.state != CallState.ACTIVE || !autoTried.add(p.id)) return
        val rule = app.autoRecord
        if (!io.github.enricof64.eri.phone.domain.AutoRecord.should(rule.mode.value, p.number, app.provider.isContact(p.number),
                p.emergency, rule.chosen.value)) return
        app.recorder.refresh()
        val avail = app.recorder.availability.value
        if (avail != io.github.enricof64.eri.phone.domain.RecorderAvailability.READY) {
            CallNotifications.recordingFailed(this, getString(io.github.enricof64.eri.phone.ui.recorderReason(avail)))
            return
        }
        if (app.recorder.state.value?.finished == false) return
        app.recorder.start(p.number, outgoing = !p.incoming) { mode ->
            if (mode == io.github.enricof64.eri.phone.domain.CaptureMode.FAILED) {
                CallNotifications.recordingFailed(this, getString(io.github.enricof64.eri.phone.R.string.recording_failed_start))
            } else CallNotifications.update(this, CallsRegistry.ui.value, recording = true)
        }
    }

    /** The recording ends with the call it records (the uploader sends it). */
    private fun stopRecordingIfOver(calls: List<CallUi>) {
        if (calls.none { it.state == CallState.ACTIVE || it.state == CallState.HOLDING }) phoneContainer.recorder.stop()
    }

    private companion object { const val TAG = "EriInCall" }
}
