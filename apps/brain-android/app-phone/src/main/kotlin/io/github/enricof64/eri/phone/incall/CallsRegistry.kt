package io.github.enricof64.eri.phone.incall

import android.Manifest
import android.annotation.SuppressLint
import android.content.pm.PackageManager
import android.telecom.Call
import android.telecom.CallAudioState
import android.telecom.InCallService
import android.telecom.VideoProfile
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.AudioUi
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The calls Telecom gives ERI Telefono while it is the default dialer (P2, SPEC
 * §189.9), as StateFlows for the screen and the notifications, and the actions on
 * them. Process-wide: the InCallService fills it, InCallActivity and the
 * notification receivers read it. Every action is a no-op on a call that is gone.
 */
@SuppressLint("StaticFieldLeak") // the service is dropped in detach() (onDestroy)
object CallsRegistry {
    private val calls = LinkedHashMap<String, Call>()
    private val connectedAt = HashMap<String, Long>()
    private var service: InCallService? = null

    private val _calls = MutableStateFlow<List<CallUi>>(emptyList())
    val ui: StateFlow<List<CallUi>> = _calls.asStateFlow()
    private val _audio = MutableStateFlow(AudioUi())
    val audio: StateFlow<AudioUi> = _audio.asStateFlow()

    /** Set by the service: the SIM's emergency check plus the built-in list. */
    var isEmergency: (String) -> Boolean = { io.github.enricof64.eri.phone.domain.EmergencyNumbers.known(it) }

    /** Called on every change: the service updates its notifications from here. */
    var onChanged: ((List<CallUi>) -> Unit)? = null

    private val callback = object : Call.Callback() {
        override fun onStateChanged(call: Call, state: Int) = publish()
        override fun onDetailsChanged(call: Call, details: Call.Details) = publish()
        override fun onConferenceableCallsChanged(call: Call, conferenceableCalls: MutableList<Call>) = publish()
        override fun onCallDestroyed(call: Call) { remove(call) }
    }

    private fun id(c: Call): String = System.identityHashCode(c).toString()

    internal fun attach(s: InCallService) { service = s }
    internal fun detach() { service = null; calls.values.forEach { it.unregisterCallback(callback) }; calls.clear(); publish() }

    internal fun add(c: Call) {
        calls[id(c)] = c
        c.registerCallback(callback)
        publish()
    }

    internal fun remove(c: Call) {
        c.unregisterCallback(callback)
        calls.remove(id(c)); connectedAt.remove(id(c))
        publish()
    }

    @Suppress("DEPRECATION") // CallAudioState: the only route API on Android 12–13 (minSdk 31)
    internal fun audio(state: CallAudioState?) {
        state ?: return
        _audio.value = AudioUi(
            route = CallModel.route(state.route),
            available = CallModel.routes(state.supportedRouteMask),
            muted = state.isMuted,
            bluetoothName = btName(state),
        )
    }

    /** The car's / earbuds' name, only with BLUETOOTH_CONNECT (otherwise «Bluetooth»). */
    @SuppressLint("MissingPermission") // checked just above
    @Suppress("DEPRECATION")
    private fun btName(state: CallAudioState): String? {
        val s = service ?: return null
        if (s.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) return null
        return runCatching { state.activeBluetoothDevice?.name }.getOrNull()
    }

    private fun publish() {
        val list = calls.map { (k, c) -> toUi(k, c) }
        _calls.value = list
        onChanged?.invoke(list)
    }

    private fun toUi(id: String, c: Call): CallUi {
        val d = c.details
        val state = CallModel.state(c.details.state)
        if (state == CallState.ACTIVE && id !in connectedAt) {
            connectedAt[id] = d.connectTimeMillis.takeIf { it > 0 } ?: System.currentTimeMillis()
        }
        val caps = d.callCapabilities
        return CallUi(
            id = id,
            number = d.handle?.schemeSpecificPart.orEmpty(),
            name = d.contactDisplayName?.takeIf { it.isNotBlank() } ?: d.callerDisplayName?.takeIf { it.isNotBlank() },
            state = state,
            incoming = d.callDirection == Call.Details.DIRECTION_INCOMING,
            connectedAtMillis = connectedAt[id] ?: 0,
            canHold = CallModel.canHold(caps),
            canMerge = caps and CallModel.CAP_MERGE_CONFERENCE != 0 || c.conferenceableCalls.isNotEmpty(),
            canSwap = caps and CallModel.CAP_SWAP_CONFERENCE != 0,
            canMute = caps and CallModel.CAP_MUTE != 0,
            conference = d.hasProperty(Call.Details.PROPERTY_CONFERENCE),
            emergency = d.hasProperty(Call.Details.PROPERTY_EMERGENCY_CALLBACK_MODE) ||
                d.hasProperty(Call.Details.PROPERTY_NETWORK_IDENTIFIED_EMERGENCY_CALL) ||
                isEmergency(d.handle?.schemeSpecificPart.orEmpty()),
            account = d.accountHandle?.id,
            disconnectCause = d.disconnectCause?.label?.toString(),
        )
    }

    private fun call(id: String?): Call? = id?.let { calls[it] }

    /**
     * A call waiting for its SIM (STATE_SELECT_PHONE_ACCOUNT: «chiedi ogni volta», or a call from
     * another app): the accounts Telecom offers, else every call-capable one.
     */
    @Suppress("DEPRECATION")
    fun accountsFor(id: String): List<android.telecom.PhoneAccountHandle> {
        val c = call(id) ?: return emptyList()
        val offered = runCatching {
            c.details.intentExtras?.getParcelableArrayList<android.telecom.PhoneAccountHandle>(Call.AVAILABLE_PHONE_ACCOUNTS)
        }.getOrNull()
        return offered?.takeIf { it.isNotEmpty() } ?: emptyList()
    }

    fun selectAccount(id: String, handle: android.telecom.PhoneAccountHandle) { call(id)?.phoneAccountSelected(handle, false) }

    fun answer(id: String) { call(id)?.answer(VideoProfile.STATE_AUDIO_ONLY) }
    fun reject(id: String) { call(id)?.reject(false, null) }
    /** «Rifiuta con messaggio»: Telecom sends the SMS (respond-via-message of the carrier). */
    fun rejectWithMessage(id: String, text: String) { call(id)?.reject(true, text) }
    fun end(id: String) { call(id)?.let { if (CallModel.state(it.details.state) == CallState.RINGING) it.reject(false, null) else it.disconnect() } }
    fun hold(id: String) { call(id)?.hold() }
    fun unhold(id: String) { call(id)?.unhold() }
    fun dtmf(id: String, c: Char) { call(id)?.let { it.playDtmfTone(c); it.stopDtmfTone() } }

    /** Merge the call on screen with a held one (operator conference). */
    fun merge(id: String) {
        val c = call(id) ?: return
        val other = c.conferenceableCalls.firstOrNull()
        if (other != null) c.conference(other) else c.mergeConference()
    }

    /** Swap: the held call becomes active (Telecom holds the other one). */
    fun swap(activeId: String, heldId: String) {
        val a = call(activeId); val h = call(heldId) ?: return
        if (a?.parent != null || h.parent != null) a?.swapConference() else h.unhold()
    }

    fun mute(on: Boolean) { service?.setMuted(on) }

    @Suppress("DEPRECATION")
    fun route(r: AudioRoute) { service?.setAudioRoute(CallModel.routeBit(r)) }

    /** Hang up everything (the notification's «Termina» while no screen is open). */
    fun endAll() { calls.values.toList().forEach { it.disconnect() } }
}
