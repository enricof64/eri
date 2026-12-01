// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.Adts
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.AudioUi
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.domain.CrashLoop
import io.github.enricof64.eri.phone.domain.Dtmf
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The gaps of SPEC §189.23 that are logic, not Android: G1, G6, G7, G8, G10, G12, G16. */
class GapsTest {
    private fun call(id: String, s: CallState, parent: String? = null, conference: Boolean = false, caps: Int = 3) =
        CallUi(id, "0639980001", null, s, incoming = false, canHold = CallModel.canHold(caps), parentId = parent, conference = conference)

    @Test fun g1CrashLoop() {
        val now = 1_000_000_000L
        assertFalse(CrashLoop.looping(CrashLoop.record(emptyList(), now), now))
        val two = CrashLoop.record(CrashLoop.record(emptyList(), now - 60_000), now)
        assertTrue(CrashLoop.looping(two, now))
        // an old crash does not count
        assertFalse(CrashLoop.looping(CrashLoop.record(listOf(now - 11 * 60_000), now), now))
        assertEquals(5, (1..9).fold(emptyList<Long>()) { acc, i -> CrashLoop.record(acc, now + i) }.size)
    }

    @Test fun g6ConferenceChildrenNeverTakeTheScreen() {
        val conf = call("c", CallState.ACTIVE, conference = true)
        val kids = listOf(call("a", CallState.ACTIVE, parent = "c"), call("b", CallState.ACTIVE, parent = "c"))
        val all = kids + conf
        assertEquals("c", CallModel.primary(all)?.id)
        assertNull(CallModel.background(all))
        assertEquals(listOf("a", "b"), CallModel.children(all, "c").map { it.id })
    }

    @Test fun g7SpeakerOffGoesToWiredOrEarpiece() {
        assertEquals(5, CallModel.routeBit(AudioRoute.EARPIECE))
        assertEquals(5, CallModel.routeBit(CallModel.speakerTap(AudioUi(AudioRoute.SPEAKER))!!))
        assertEquals(8, CallModel.routeBit(AudioRoute.SPEAKER))
    }

    @Test fun g8Dtmf() {
        for (c in "0123456789*#") assertTrue(Dtmf.is12Key(c))
        for (c in "ABCD,;+p") assertFalse(Dtmf.is12Key(c))
        assertTrue(Dtmf.MIN_MS in 120..150)
    }

    @Test fun g10HoldNeedsSupportAndCapabilityAndSwapReplacesIt() {
        assertTrue(CallModel.canHold(CallModel.CAP_HOLD or CallModel.CAP_SUPPORT_HOLD))
        assertFalse(CallModel.canHold(CallModel.CAP_SUPPORT_HOLD))
        assertFalse(CallModel.canHold(CallModel.CAP_HOLD))
        val one = CallModel.actions(listOf(call("a", CallState.ACTIVE)))
        assertTrue(one.hold && !one.swap)
        val two = CallModel.actions(listOf(call("a", CallState.ACTIVE), call("h", CallState.HOLDING)))
        assertTrue(two.swap && !two.hold)
    }

    @Test fun g12AdtsHeader() {
        val h = Adts.header(100, 16_000, 2)
        assertEquals(0xFF, h[0].toInt() and 0xFF)
        assertEquals(0xF1, h[1].toInt() and 0xFF)
        // profile LC (1), sampling index 8 (16 kHz), channel config 2
        assertEquals((1 shl 6) or (8 shl 2), h[2].toInt() and 0xFF)
        val len = ((h[3].toInt() and 3) shl 11) or ((h[4].toInt() and 0xFF) shl 3) or ((h[5].toInt() and 0xFF) ushr 5)
        assertEquals(107, len)
        assertEquals(2, ((h[3].toInt() and 0xFF) ushr 6) or ((h[2].toInt() and 1) shl 2))
    }

    @Test fun g16EndDelayByCause() {
        assertEquals(200, CallModel.endDelayMs(2))     // LOCAL
        assertEquals(2_000, CallModel.endDelayMs(3))   // REMOTE
        assertEquals(2_000, CallModel.endDelayMs(1))   // ERROR
        assertEquals(0, CallModel.endDelayMs(5))       // MISSED
        assertEquals(5_000, CallModel.endDelayMs(7))   // BUSY
    }

    // §189.34: the screen must never go blank for the up-to-5s G16 window between the last
    // call disconnecting and the after-call sheet being ready (the owner's "black screen" bug).
    @Test fun afterCallViewIsNeverBlankOnceACallHappened() {
        assertEquals(CallModel.AfterCallView.ON_CALL, CallModel.afterCallView(callsEmpty = false, hadACall = true, lostControl = false, sheetReady = false))
        // the gap: calls just went empty, the end-delay/once-check have not decided yet
        assertEquals(CallModel.AfterCallView.BACKDROP, CallModel.afterCallView(callsEmpty = true, hadACall = true, lostControl = false, sheetReady = false))
        assertEquals(CallModel.AfterCallView.BACKDROP_WITH_SHEET, CallModel.afterCallView(callsEmpty = true, hadACall = true, lostControl = false, sheetReady = true))
        // G17: Telecom took the call away (emergency) — close quietly, no backdrop to show
        assertEquals(CallModel.AfterCallView.NOTHING, CallModel.afterCallView(callsEmpty = true, hadACall = true, lostControl = true, sheetReady = false))
        // no call was ever placed/received in this activity instance: nothing to show a backdrop of
        assertEquals(CallModel.AfterCallView.NOTHING, CallModel.afterCallView(callsEmpty = true, hadACall = false, lostControl = false, sheetReady = false))
    }

    // Bug report 2026-11-10: a call rejected while RINGING or cancelled while DIALING never
    // reaches ACTIVE. InCallActivity used to track only an ACTIVE primary call, so `hadACall`
    // stayed false for the whole BUSY/REJECTED end-delay (5s, the longest — g16EndDelayByCause
    // above) — a black screen. CallModel.lastShown fixes this by following ANY primary call;
    // CallModel.lastConnected keeps the old ACTIVE-only behavior for the once-per-call sheet,
    // which a call that never connected has nothing to offer.
    private fun fold(states: List<CallUi?>): Pair<CallUi?, CallUi?> {
        var shown: CallUi? = null
        var connected: CallUi? = null
        for (p in states) {
            shown = CallModel.lastShown(shown, p)
            connected = CallModel.lastConnected(connected, p)
        }
        return shown to connected
    }

    @Test fun lastShownFixesTheBlackScreenForARejectedRingingCall() {
        val (shown, connected) = fold(listOf(call("a", CallState.RINGING), null))
        assertEquals("a", shown?.id)
        assertNull(connected)
        // the actual regression: on the old ACTIVE-only tracking shown would have been null too
        // (hadACall = false), and afterCallView would have returned NOTHING instead of BACKDROP
        assertEquals(CallModel.AfterCallView.BACKDROP,
            CallModel.afterCallView(callsEmpty = true, hadACall = shown != null, lostControl = false, sheetReady = false))
    }

    @Test fun lastShownFixesTheBlackScreenForACancelledDialingCall() {
        val (shown, connected) = fold(listOf(call("a", CallState.DIALING), null))
        assertEquals("a", shown?.id)
        assertNull(connected)
        assertEquals(CallModel.AfterCallView.BACKDROP,
            CallModel.afterCallView(callsEmpty = true, hadACall = shown != null, lostControl = false, sheetReady = false))
    }

    @Test fun answeredCallStillGetsTheSheetNoRegression() {
        val (shown, connected) = fold(listOf(call("a", CallState.ACTIVE), null))
        assertEquals("a", shown?.id)
        assertEquals("a", connected?.id)
        assertEquals(CallModel.AfterCallView.BACKDROP_WITH_SHEET,
            CallModel.afterCallView(callsEmpty = true, hadACall = shown != null, lostControl = false, sheetReady = connected != null))
    }

    // Call waiting: A connects, B rings in and becomes primary, A is ended, then B is rejected.
    // lastShown follows the screen (ends on B); lastConnected must stay on A — the call that
    // actually happened — so its sheet is the one offered, not a sheet-less B's.
    @Test fun lastConnectedSurvivesAPrimarySwapToAnUnconnectedCall() {
        val (shown, connected) = fold(listOf(call("a", CallState.ACTIVE), call("b", CallState.RINGING), null))
        assertEquals("b", shown?.id)
        assertEquals("a", connected?.id)
    }
}
