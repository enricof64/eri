// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.incall

import android.content.Intent
import android.telecom.Call
import android.telecom.CallAudioState
import android.telecom.InCallService
import android.util.Log
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import android.content.pm.ServiceInfo
import io.github.enricof64.eri.phone.data.FullScreen
import io.github.enricof64.eri.phone.phoneContainerOrNull

/**
 * ERI Telefono's InCallService (P2, SPEC §189.9): Telecom binds it only while the app
 * holds ROLE_DIALER. Calls stay on the carrier's ConnectionService; this is the UI. A
 * crash here does not stop a call (Telecom keeps it); for emergency calls Telecom also
 * binds the system dialer's UI if ours does not come up.
 */
class EriInCallService : InCallService() {
    private var foreground = false
    private var wasAlerting = false

    override fun onCreate() {
        super.onCreate()
        CallsRegistry.attach(this)
        // no container needed here (G1): the SIM's check or the built-in list
        CallsRegistry.isEmergency = { n -> phoneContainerOrNull?.calls?.isEmergency(n) ?: io.github.enricof64.eri.phone.domain.EmergencyNumbers.known(n) }
        runCatching { CallNotifications.channels(this) }
        runCatching { SafeMode.warnIfLooping(this) }
        CallsRegistry.onChanged = { calls ->
            showNotification(calls)
            runCatching { autoRecord(calls) }
            runCatching { recorderFollows(calls) }
        }
    }

    /**
     * G5: the call notification is this service's foreground notification (type phoneCall),
     * which CallStyle needs and which keeps the process alive during a call. Switching between
     * an incoming alert and an ongoing call goes through stopForeground so the new incoming
     * call alerts again (heads-up / full screen).
     */
    private fun showNotification(calls: List<CallUi>) {
        val rec = phoneContainerOrNull?.recorder?.state?.value?.finished == false
        val n = runCatching { CallNotifications.build(this, calls, rec) }.getOrNull()
        if (n == null) {
            if (foreground) runCatching { stopForeground(STOP_FOREGROUND_REMOVE) }
            foreground = false
            return
        }
        val alerting = CallNotifications.alerting(calls)
        try {
            if (foreground && alerting != wasAlerting) stopForeground(STOP_FOREGROUND_REMOVE)
            startForeground(CallNotifications.ID_CALL_PUBLIC, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL)
            foreground = true
        } catch (e: Exception) {
            // not allowed as a foreground service: a plain notification still shows the call
            Log.w(TAG, "startForeground refused", e)
            runCatching { CallNotifications.update(this, calls, rec) }
        }
        wasAlerting = alerting
    }

    override fun onCallAdded(call: Call) {
        super.onCallAdded(call)
        // G1: the notification first, each step on its own — a failure in one never blocks the next
        runCatching { CallsRegistry.add(call) }.onFailure { Log.e(TAG, "registry", it) }
        val ringing = runCatching { CallModel.state(call.details.state) == CallState.RINGING }.getOrDefault(true)
        // G4: without the full-screen permission or notifications, start the screen directly
        val needScreen = !ringing || !FullScreen.allowed(this) ||
            !runCatching { androidx.core.app.NotificationManagerCompat.from(this).areNotificationsEnabled() }.getOrDefault(true)
        if (needScreen) openScreen(dialpad = false)
    }

    /** G11: Telecom asks to bring the in-call UI to the front (e.g. «torna alla chiamata» from the system). */
    override fun onBringToForeground(showDialpad: Boolean) {
        super.onBringToForeground(showDialpad)
        openScreen(showDialpad)
    }

    /** G21: in Android Auto / car mode the car shows its own call UI: no phone screen on top. */
    private fun openScreen(dialpad: Boolean) {
        if (io.github.enricof64.eri.phone.data.CarMode.active(this)) return
        runCatching {
            startActivity(Intent(this, InCallActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(InCallActivity.EXTRA_DIALPAD, dialpad))
        }.onFailure { Log.w(TAG, "in-call screen not started", it) }
    }

    override fun onCallRemoved(call: Call) {
        // read before the registry forgets the call; the number stays in memory only
        val missed = runCatching { MissedFallback.isMissed(call) }.getOrDefault(false)
        val number = runCatching { call.details.handle?.schemeSpecificPart }.getOrNull()
        if (missed) runCatching { MissedFallback.schedule(applicationContext, number) }
        super.onCallRemoved(call)
        runCatching { CallsRegistry.remove(call) }
    }

    @Deprecated("CallAudioState is still the only route API on Android 12–13")
    @Suppress("DEPRECATION")
    override fun onCallAudioStateChanged(audioState: CallAudioState?) {
        super.onCallAudioStateChanged(audioState)
        runCatching { CallsRegistry.audio(audioState) }
    }

    override fun onDestroy() {
        CallsRegistry.onChanged = null
        CallsRegistry.detach()
        autoTried.clear()
        runCatching { stopForeground(STOP_FOREGROUND_REMOVE) }
        CallNotifications.cancelCall(this)
        // G17: unbound with live calls (an emergency call: Telecom took over) → the recording
        // of a cut call is dropped, not uploaded as if it were whole. §189.31: in car mode the
        // unbinding is Android Auto taking the call UI — the call goes on, and so does its
        // recording (the shell ends it with the call); the meter stops (no screen to show it).
        phoneContainerOrNull?.recorder?.let { r ->
            if (CallsRegistry.lostControl && io.github.enricof64.eri.phone.data.CarMode.active(this)) r.stopMeter()
            else { if (CallsRegistry.lostControl) r.discardOnStop(); r.stop(); r.stopMeter() }
        }
        super.onDestroy()
    }

    private val autoTried = HashSet<String>()

    /**
     * Automatic recording (SPEC §189.21): once per call, when it first becomes active, if the
     * person's rule says so. If the recorder cannot start (Shizuku off, not allowed, the modem
     * refuses), a notification says why — a silent miss would be the worst outcome.
     */
    private fun autoRecord(calls: List<CallUi>) {
        val app = phoneContainerOrNull ?: return
        if (SafeMode.active(this)) return
        val p = CallModel.primary(calls) ?: return
        if (p.state != CallState.ACTIVE || !autoTried.add(p.id)) return
        val rule = app.autoRecord
        if (!io.github.enricof64.eri.phone.domain.AutoRecord.should(rule.mode.value, p.number, app.provider.isContact(p.number),
                p.emergency, rule.chosen.value, app.neverRecord.get())) return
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

    /** The recording follows the call: paused while held (G12), stopped when it ends. */
    private fun recorderFollows(calls: List<CallUi>) {
        val r = phoneContainerOrNull?.recorder ?: return
        // §189.30: the orb's real levels without recording (opt-in), only on an active call
        r.meterFollows(CallModel.primary(calls)?.state == CallState.ACTIVE)
        if (calls.none { it.state == CallState.ACTIVE || it.state == CallState.HOLDING }) {
            r.stop()
            // §189.26: Wi-Fi calling back on as soon as the calls are over
            if (calls.isEmpty()) phoneContainerOrNull?.let { app -> if (app.wifiGuard.pendingRestore()) kotlin.concurrent.thread { app.wifiGuard.restoreAll() } }
            return
        }
        r.setPaused(CallModel.primary(calls)?.state == CallState.HOLDING)
    }

    private companion object { const val TAG = "EriInCall" }
}
