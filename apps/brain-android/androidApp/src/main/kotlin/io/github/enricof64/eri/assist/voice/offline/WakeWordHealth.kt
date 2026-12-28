// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.offline

import android.content.Context
import android.util.Log
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Why the wake word is not listening although the person left it ON. The setting is NEVER turned
 * off because of one of these: only the person's own toggle / "Turn off" button does that.
 */
enum class WakeStopReason(val code: String) {
    NONE("none"),
    /** ON, but nothing started the service since the process began (reboot, app update). */
    NOT_STARTED("not_started"),
    /** The process died while the service was listening (OS kill, battery manager). */
    PROCESS_KILLED("process_killed"),
    /** The system refused the foreground start (background start rules, Android 12+/14+). */
    START_REFUSED("start_refused"),
    /** The crash guard tripped: the app closed while the model was loading. Needs an explicit retry. */
    PROBE_GUARD("probe_guard"),
    /** The wake-word model threw while running; the service keeps retrying. */
    MODEL_ERROR("model_error"),
    /** Another app holds the microphone (or it cannot be opened); the service keeps retrying. */
    MIC_UNAVAILABLE("mic_unavailable"),
    NO_PERMISSION("no_permission"),
    MODEL_MISSING("model_missing"),
    ;

    /** Reactivating the service cannot fix these: the person has to grant / download something. */
    val needsPrerequisite: Boolean get() = this == NO_PERMISSION || this == MODEL_MISSING

    companion object {
        fun fromCode(code: String?): WakeStopReason = entries.firstOrNull { it.code == code } ?: NONE
    }
}

enum class WakeVerdict {
    /** The setting is OFF: nothing to watch. */
    OFF,
    /** ON and the service is running (a transient reason may still explain a short pause). */
    HEALTHY,
    /** ON, not running, and starting it again can work: offer "Reactivate". */
    DEAD,
    /** ON, not running, and the person must grant the microphone or download the model first. */
    PREREQUISITE_MISSING,
}

/** Pure decisions, kept free of Android types so they are unit-tested on the JVM. */
object WakeWordHealth {
    fun verdict(wantOn: Boolean, serviceRunning: Boolean, micGranted: Boolean, modelAvailable: Boolean): WakeVerdict = when {
        !wantOn -> WakeVerdict.OFF
        serviceRunning -> WakeVerdict.HEALTHY
        !micGranted || !modelAvailable -> WakeVerdict.PREREQUISITE_MISSING
        else -> WakeVerdict.DEAD
    }

    /**
     * The reason to show when ON but not running. [wasRunningPersisted] is the flag the service writes
     * when it starts and clears on a clean destroy: still true in a new process = it died uncleanly.
     */
    fun inferReason(wantOn: Boolean, serviceRunning: Boolean, wasRunningPersisted: Boolean, stored: WakeStopReason): WakeStopReason = when {
        !wantOn || serviceRunning -> WakeStopReason.NONE
        stored != WakeStopReason.NONE -> stored
        wasRunningPersisted -> WakeStopReason.PROCESS_KILLED
        else -> WakeStopReason.NOT_STARTED
    }

    /** True when the app may restart the service by itself (a crash-guard trip needs an explicit tap). */
    fun mayAutoStart(reason: WakeStopReason): Boolean = reason != WakeStopReason.PROBE_GUARD
}

data class WakeStatus(val running: Boolean = false, val reason: WakeStopReason = WakeStopReason.NONE)

/** In-process state (for the voice card) plus the two persisted flags the next process needs. */
object WakeWordStatus {
    private const val TAG = "BrainVoice"
    private const val PREFS = "voce_offline"
    private const val K_REASON = "wake_stop_reason"
    private const val K_RUNNING = "wake_running"

    private val _state = MutableStateFlow(WakeStatus())
    val state: StateFlow<WakeStatus> = _state.asStateFlow()

    private fun prefs(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun storedReason(c: Context): WakeStopReason = WakeStopReason.fromCode(prefs(c).getString(K_REASON, null))
    fun wasRunningPersisted(c: Context): Boolean = prefs(c).getBoolean(K_RUNNING, false)

    /** Load the persisted reason into the in-memory state (app / worker start). */
    fun restore(c: Context) {
        _state.value = _state.value.copy(reason = storedReason(c))
    }

    fun setRunning(c: Context, running: Boolean) {
        prefs(c).edit().putBoolean(K_RUNNING, running).apply()
        _state.value = _state.value.copy(running = running)
        Log.i(TAG, "wake word service running=$running")
    }

    fun setReason(c: Context, reason: WakeStopReason, detail: String? = null) {
        if (reason == WakeStopReason.NONE) {
            if (_state.value.reason == WakeStopReason.NONE && storedReason(c) == WakeStopReason.NONE) return
            Log.i(TAG, "wake word reason cleared (was ${_state.value.reason.code})")
        } else if (_state.value.reason != reason) {
            Log.w(TAG, "wake word not listening: reason=${reason.code}${detail?.let { " detail=$it" } ?: ""}")
        }
        prefs(c).edit().putString(K_REASON, reason.code).apply()
        _state.value = _state.value.copy(reason = reason)
    }
}
