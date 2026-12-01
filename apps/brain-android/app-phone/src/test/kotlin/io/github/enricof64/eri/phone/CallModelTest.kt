// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import android.telecom.Call
import android.telecom.CallAudioState
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.AudioUi
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallPhase
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.domain.EmergencyNumbers
import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.domain.SimUi
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CallModelTest {
    private fun call(id: String, s: CallState, incoming: Boolean = false, hold: Boolean = true, emergency: Boolean = false) =
        CallUi(id, "+33639980001", null, s, incoming, canHold = hold, emergency = emergency)

    @Test fun telecomConstantsMapToStates() {
        // the constants are inlined from android.jar at compile time: this pins our table to the platform's
        assertEquals(CallState.DIALING, CallModel.state(Call.STATE_DIALING))
        assertEquals(CallState.RINGING, CallModel.state(Call.STATE_RINGING))
        assertEquals(CallState.RINGING, CallModel.state(Call.STATE_SIMULATED_RINGING))
        assertEquals(CallState.HOLDING, CallModel.state(Call.STATE_HOLDING))
        assertEquals(CallState.ACTIVE, CallModel.state(Call.STATE_ACTIVE))
        assertEquals(CallState.DISCONNECTED, CallModel.state(Call.STATE_DISCONNECTED))
        assertEquals(CallState.CONNECTING, CallModel.state(Call.STATE_CONNECTING))
        assertEquals(CallState.SELECT_ACCOUNT, CallModel.state(Call.STATE_SELECT_PHONE_ACCOUNT))
        assertEquals(CallState.OTHER, CallModel.state(Call.STATE_AUDIO_PROCESSING))
        assertEquals(Call.Details.CAPABILITY_HOLD, CallModel.CAP_HOLD)
        assertEquals(Call.Details.CAPABILITY_SUPPORT_HOLD, CallModel.CAP_SUPPORT_HOLD)
        assertEquals(Call.Details.CAPABILITY_MERGE_CONFERENCE, CallModel.CAP_MERGE_CONFERENCE)
        assertEquals(Call.Details.CAPABILITY_SWAP_CONFERENCE, CallModel.CAP_SWAP_CONFERENCE)
        assertEquals(Call.Details.CAPABILITY_MUTE, CallModel.CAP_MUTE)
        assertEquals(AudioRoute.SPEAKER, CallModel.route(CallAudioState.ROUTE_SPEAKER))
        assertEquals(AudioRoute.BLUETOOTH, CallModel.route(CallAudioState.ROUTE_BLUETOOTH))
        assertEquals(CallAudioState.ROUTE_WIRED_OR_EARPIECE, CallModel.routeBit(AudioRoute.WIRED))
        assertEquals(setOf(AudioRoute.EARPIECE, AudioRoute.SPEAKER), CallModel.routes(CallAudioState.ROUTE_EARPIECE or CallAudioState.ROUTE_SPEAKER))
    }

    @Test fun primaryWaitingAndBackground() {
        val active = call("a", CallState.ACTIVE)
        val ringing = call("r", CallState.RINGING, incoming = true)
        val held = call("h", CallState.HOLDING)
        // call waiting: the active call stays on screen, the new one is a banner
        assertEquals("a", CallModel.primary(listOf(ringing, active))?.id)
        assertEquals("r", CallModel.waiting(listOf(ringing, active))?.id)
        // a lone ringing call is on screen
        assertEquals("r", CallModel.primary(listOf(ringing))?.id)
        assertEquals("h", CallModel.background(listOf(active, held))?.id)
        assertNull(CallModel.primary(listOf(call("d", CallState.DISCONNECTED))))
        assertEquals(CallPhase.INCOMING, CallModel.phase(ringing))
        assertEquals(CallPhase.ENDED, CallModel.phase(null))
    }

    @Test fun actions() {
        val a = CallModel.actions(listOf(call("a", CallState.ACTIVE)))
        assertTrue(a.hold && a.addCall && a.keypad && a.record && !a.swap && !a.answer)
        val two = CallModel.actions(listOf(call("a", CallState.ACTIVE), call("h", CallState.HOLDING)))
        assertTrue(two.swap && !two.addCall)
        val ring = CallModel.actions(listOf(call("r", CallState.RINGING, incoming = true)))
        assertTrue(ring.answer && !ring.mute && !ring.record)
        // never record an emergency call, never add one to it
        val sos = CallModel.actions(listOf(call("e", CallState.ACTIVE, emergency = true)))
        assertFalse(sos.record || sos.addCall)
        assertFalse(CallModel.actions(listOf(call("a", CallState.ACTIVE, hold = false))).hold)
        assertFalse(CallModel.actions(emptyList()).answer)
    }

    @Test fun speakerButton() {
        assertEquals(AudioRoute.SPEAKER, CallModel.speakerTap(AudioUi(AudioRoute.EARPIECE)))
        assertEquals(AudioRoute.EARPIECE, CallModel.speakerTap(AudioUi(AudioRoute.SPEAKER)))
        assertEquals(AudioRoute.WIRED, CallModel.speakerTap(AudioUi(AudioRoute.SPEAKER, setOf(AudioRoute.WIRED, AudioRoute.SPEAKER))))
        assertNull(CallModel.speakerTap(AudioUi(AudioRoute.BLUETOOTH, setOf(AudioRoute.BLUETOOTH, AudioRoute.EARPIECE, AudioRoute.SPEAKER))))
    }

    @Test fun sims() {
        val s = listOf(SimUi("a", "Free Mobile", 0), SimUi("b", "", 1))
        assertEquals("Free M", SimPicker.short(s[0]))
        assertEquals("SIM 2", SimPicker.short(s[1]))
        assertNull(SimPicker.choose(s.take(1), "a", "a"))          // one SIM: the system decides
        assertEquals("b", SimPicker.choose(s, "b", "a"))           // per call beats per contact
        assertEquals("a", SimPicker.choose(s, null, "a"))
        assertNull(SimPicker.choose(s, "gone", "gone"))            // a removed SIM is ignored
        assertEquals("a", SimPicker.next(s, null))
        assertEquals("b", SimPicker.next(s, "a"))
        assertNull(SimPicker.next(s, "b"))
    }

    @Test fun emergencyNumbersSafetyNet() {
        for (n in listOf("112", "911", " 112 ", "15", "118")) assertTrue(EmergencyNumbers.known(n), n)
        for (n in listOf("1123", "0112", "+39112", "abc112", "")) assertFalse(EmergencyNumbers.known(n), n)
    }
}
