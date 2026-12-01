// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/**
 * P2 (SPEC §189.9): ERI Telefono as the default dialer. The calls Telecom hands
 * to the InCallService, reduced to what the screen needs, and the decisions
 * about them (which call is on screen, which buttons exist) — pure, so they
 * are unit-tested without a phone. The `android.telecom.Call` integers are
 * mapped here (constants are inlined at compile time, the tests use them).
 */
enum class CallState { NEW, DIALING, RINGING, HOLDING, ACTIVE, DISCONNECTING, DISCONNECTED, CONNECTING, SELECT_ACCOUNT, OTHER }

enum class AudioRoute { EARPIECE, SPEAKER, BLUETOOTH, WIRED }

data class CallUi(
    val id: String,
    val number: String,
    val name: String?,
    val state: CallState,
    val incoming: Boolean,
    /** When it became active (epoch milliseconds), 0 = not yet. */
    val connectedAtMillis: Long = 0,
    val canHold: Boolean = false,
    val canMerge: Boolean = false,
    val canSwap: Boolean = false,
    val canMute: Boolean = true,
    val conference: Boolean = false,
    val emergency: Boolean = false,
    /** The SIM / account label when the phone has more than one. */
    val account: String? = null,
    val disconnectCause: String? = null,
    /** android.telecom.DisconnectCause code (for the delay before «Dopo la chiamata», G16). */
    val disconnectCode: Int = -1,
    /** A participant of a conference: its parent's id (G6). Children never take the screen. */
    val parentId: String? = null,
    /** Post-dial tones waiting for «Invia» (`onPostDialWait`, G9), e.g. «;1234#». */
    val postDialWait: String? = null,
    /** On Wi-Fi calling (Call.Details.PROPERTY_WIFI): its audio cannot be recorded (§189.26). */
    val onWifi: Boolean = false,
) {
    val title: String get() = name?.takeIf { it.isNotBlank() } ?: number.ifBlank { "?" }
    val live: Boolean get() = state != CallState.DISCONNECTED
}

data class AudioUi(
    val route: AudioRoute = AudioRoute.EARPIECE,
    val available: Set<AudioRoute> = setOf(AudioRoute.EARPIECE, AudioRoute.SPEAKER),
    val muted: Boolean = false,
    /** Name of the Bluetooth device in use (the car, the earbuds), when known. */
    val bluetoothName: String? = null,
)

object CallModel {
    // android.telecom.Call.STATE_* (stable public API values)
    fun state(telecom: Int): CallState = when (telecom) {
        0 -> CallState.NEW
        1 -> CallState.DIALING
        2, 13 -> CallState.RINGING          // RINGING, SIMULATED_RINGING
        3 -> CallState.HOLDING
        4 -> CallState.ACTIVE
        7 -> CallState.DISCONNECTED
        8 -> CallState.SELECT_ACCOUNT
        9, 11 -> CallState.CONNECTING       // CONNECTING, PULLING_CALL
        10 -> CallState.DISCONNECTING
        else -> CallState.OTHER             // AUDIO_PROCESSING and future states
    }

    // android.telecom.Call.Details.CAPABILITY_* bits
    const val CAP_HOLD = 0x00000001
    const val CAP_SUPPORT_HOLD = 0x00000002
    const val CAP_MERGE_CONFERENCE = 0x00000004
    const val CAP_SWAP_CONFERENCE = 0x00000008
    const val CAP_MUTE = 0x00000040

    /** AOSP incallui: hold is offered only when the call SUPPORTS hold AND can be held now (G10). */
    fun canHold(caps: Int) = caps and CAP_HOLD != 0 && caps and CAP_SUPPORT_HOLD != 0

    // android.telecom.CallAudioState.ROUTE_* bits
    fun route(bit: Int): AudioRoute = when (bit) {
        2 -> AudioRoute.BLUETOOTH
        4 -> AudioRoute.WIRED
        8 -> AudioRoute.SPEAKER
        else -> AudioRoute.EARPIECE
    }

    /**
     * Earpiece and wired headset are asked as ROUTE_WIRED_OR_EARPIECE (5), as AOSP does:
     * Telecom picks the headset when one is plugged in (G7).
     */
    fun routeBit(r: AudioRoute): Int = when (r) {
        AudioRoute.EARPIECE -> 5
        AudioRoute.BLUETOOTH -> 2
        AudioRoute.WIRED -> 5
        AudioRoute.SPEAKER -> 8
    }

    fun routes(mask: Int): Set<AudioRoute> = listOf(1, 2, 4, 8).filter { mask and it != 0 }.map { route(it) }.toSet()

    /**
     * The «Altoparlante» button: with only earpiece/wired + speaker it toggles;
     * with Bluetooth too it opens the chooser (null = show the chooser).
     */
    fun speakerTap(a: AudioUi): AudioRoute? = when {
        AudioRoute.BLUETOOTH in a.available -> null
        a.route == AudioRoute.SPEAKER -> if (AudioRoute.WIRED in a.available) AudioRoute.WIRED else AudioRoute.EARPIECE
        else -> AudioRoute.SPEAKER
    }

    /** The call on screen: ringing first (it needs an answer), then the live one, then dialling, then held. */
    fun primary(calls: List<CallUi>): CallUi? {
        val live = calls.filter { it.live && it.parentId == null }
        return live.firstOrNull { it.state == CallState.RINGING && live.none { o -> o.id != it.id && o.state == CallState.ACTIVE } }
            ?: live.firstOrNull { it.state == CallState.ACTIVE }
            ?: live.firstOrNull { it.state in setOf(CallState.DIALING, CallState.CONNECTING, CallState.SELECT_ACCOUNT, CallState.NEW) }
            ?: live.firstOrNull { it.state == CallState.HOLDING }
            ?: live.firstOrNull { it.state == CallState.RINGING }
            ?: live.firstOrNull()
    }

    /** Call waiting: a second call rings while one is active (shown as a banner over the call). */
    fun waiting(calls: List<CallUi>): CallUi? {
        val p = primary(calls) ?: return null
        return calls.firstOrNull { it.live && it.parentId == null && it.id != p.id && it.state == CallState.RINGING }
    }

    /** The other call that is not on screen and not ringing (held, for «Scambia» / «Unisci»). */
    fun background(calls: List<CallUi>): CallUi? {
        val p = primary(calls) ?: return null
        return calls.firstOrNull { it.live && it.parentId == null && it.id != p.id && it.state == CallState.HOLDING }
    }

    /** The participants of a conference (for «Gestisci conferenza»). */
    fun children(calls: List<CallUi>, parentId: String): List<CallUi> = calls.filter { it.live && it.parentId == parentId }

    /**
     * How long «Chiamata terminata» stays before the after-call sheet / closing (G16, AOSP
     * InCallPresenter): hung up here 200 ms, by the other side or an error 2 s, missed 0,
     * anything else (busy, rejected…) 5 s so the reason can be read.
     */
    fun endDelayMs(disconnectCode: Int): Long = when (disconnectCode) {
        2 -> 200        // DisconnectCause.LOCAL
        3, 1 -> 2_000   // REMOTE, ERROR
        5 -> 0          // MISSED
        else -> 5_000
    }

    fun phase(c: CallUi?): CallPhase = when (c?.state) {
        null, CallState.DISCONNECTED, CallState.DISCONNECTING -> CallPhase.ENDED
        CallState.RINGING -> if (c.incoming) CallPhase.INCOMING else CallPhase.DIALING
        CallState.ACTIVE -> CallPhase.ACTIVE
        CallState.HOLDING -> CallPhase.HOLD
        else -> CallPhase.DIALING
    }

    /** Which buttons the screen shows for the call on screen. */
    data class Actions(
        val answer: Boolean, val hold: Boolean, val merge: Boolean, val swap: Boolean,
        val addCall: Boolean, val keypad: Boolean, val mute: Boolean, val record: Boolean,
    )

    fun actions(calls: List<CallUi>): Actions {
        val p = primary(calls) ?: return Actions(false, false, false, false, false, false, false, false)
        val active = p.state == CallState.ACTIVE
        val ringing = p.state == CallState.RINGING && p.incoming
        val other = background(calls)
        return Actions(
            answer = ringing,
            // SWAP replaces HOLD when another call is held (AOSP: never both)
            hold = (active || p.state == CallState.HOLDING) && p.canHold && other == null,
            merge = active && other != null && (p.canMerge || other.canMerge),
            swap = active && other != null,
            addCall = active && other == null && !p.emergency,
            keypad = active || p.state == CallState.DIALING,
            mute = !ringing && p.canMute,
            // never record an emergency call
            record = active && !p.emergency,
        )
    }

    /**
     * §189.34: what the screen shows the instant Telecom drops the last call, while the
     * end-delay ([endDelayMs]) and the once-per-call check still run in the background.
     * `calls.isEmpty()` used to mean "render nothing" for that whole stretch (up to 5 s,
     * typically 2 s) — a black window the owner saw on every hang-up. The backdrop must
     * appear at once; the sheet joins it only once the check decides to offer it.
     */
    enum class AfterCallView { ON_CALL, BACKDROP, BACKDROP_WITH_SHEET, NOTHING }

    fun afterCallView(callsEmpty: Boolean, hadACall: Boolean, lostControl: Boolean, sheetReady: Boolean): AfterCallView = when {
        !callsEmpty -> AfterCallView.ON_CALL
        lostControl || !hadACall -> AfterCallView.NOTHING
        sheetReady -> AfterCallView.BACKDROP_WITH_SHEET
        else -> AfterCallView.BACKDROP
    }

    /**
     * §189.34 gap fix (bug report 2026-11-10): the call "shown" for the after-call backdrop —
     * ANY primary call, not only one that reached ACTIVE. A call rejected while RINGING or
     * cancelled while DIALING never reaches ACTIVE, so tracking only ACTIVE calls left this null
     * for the whole end-delay (BUSY/REJECTED's 5s, the longest — [endDelayMs]) — a black screen.
     * Kept across recompositions by the caller; `primary` null (calls just went empty) keeps `prev`.
     */
    fun lastShown(prev: CallUi?, primary: CallUi?): CallUi? = primary ?: prev

    /**
     * §189.32: the call eligible for the once-per-call «Dopo la chiamata» sheet — unchanged from
     * before the [lastShown] widening above: only a call that reached ACTIVE has something to
     * follow up on. Tracked separately so a call-waiting scenario (A connects and ends, B then
     * rings and is rejected) still offers A's sheet, not a sheet-less B's.
     */
    fun lastConnected(prev: CallUi?, primary: CallUi?): CallUi? = if (primary?.state == CallState.ACTIVE) primary else prev
}
