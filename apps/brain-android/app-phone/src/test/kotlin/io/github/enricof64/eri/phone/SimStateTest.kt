package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.domain.SimState
import io.github.enricof64.eri.phone.domain.SimUi
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** §189.25, from the owner's Fold: FR (eSIM, default) works, IT is «solo chiamate di emergenza». */
class SimStateTest {
    private val fr = SimUi("1", "FR", 1, SimState.OK, isDefault = true)
    private val it = SimUi("2", "IT", 0, SimState.EMERGENCY_ONLY)

    @Test fun anEmergencyOnlySimIsNeverPicked() {
        assertEquals("1", SimPicker.resolve(listOf(fr, it), "2"))     // chosen on the chip but cannot call
        assertEquals("1", SimPicker.resolve(listOf(fr, it), null))    // the system's default
        assertEquals("1", SimPicker.resolve(listOf(fr, it), "1"))
        // the chip cycles only through SIMs that can call
        assertEquals("1", SimPicker.next(listOf(fr, it), null))
        assertNull(SimPicker.next(listOf(fr, it), "1"))
    }

    @Test fun alwaysAnExplicitAccountWhenOneIsKnown() {
        // one SIM: its account, not «none»
        assertEquals("1", SimPicker.resolve(listOf(fr), null))
        // two usable, no default: the person's choice, else Telecom asks
        val a = SimUi("a", "A", 0); val b = SimUi("b", "B", 1)
        assertEquals("b", SimPicker.resolve(listOf(a, b), "b"))
        assertNull(SimPicker.resolve(listOf(a, b), null))
        // nothing usable: Telecom decides (an emergency number still goes out)
        assertNull(SimPicker.resolve(listOf(it), null))
    }
}

class WifiRecordTest {
    @Test fun wifiCallsAskOrExplain() {
        assertEquals(io.github.enricof64.eri.phone.domain.WifiRecord.Plan.RECORD, io.github.enricof64.eri.phone.domain.WifiRecord.plan(false, false))
        assertEquals(io.github.enricof64.eri.phone.domain.WifiRecord.Plan.ASK_SWITCH, io.github.enricof64.eri.phone.domain.WifiRecord.plan(true, true))
        assertEquals(io.github.enricof64.eri.phone.domain.WifiRecord.Plan.CANNOT, io.github.enricof64.eri.phone.domain.WifiRecord.plan(true, false))
    }

    @Test fun switchBeforeACallOnlyWhenAllAgree() {
        val w = io.github.enricof64.eri.phone.domain.WifiRecord
        kotlin.test.assertTrue(w.switchBeforeCall(willRecord = true, autoSwitch = true, wifiCallingOn = true))
        kotlin.test.assertFalse(w.switchBeforeCall(true, true, false))   // already off: nothing to restore later
        kotlin.test.assertFalse(w.switchBeforeCall(true, true, null))    // unknown (Shizuku off): never toggle blindly
        kotlin.test.assertFalse(w.switchBeforeCall(true, false, true))   // the person's switch is off (default)
        kotlin.test.assertFalse(w.switchBeforeCall(false, true, true))   // not a recorded call
    }
}
