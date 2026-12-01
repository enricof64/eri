// SPDX-License-Identifier: AGPL-3.0-only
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

class SimChipTest {
    private val fr = SimUi("1", "FR", 1, SimState.OK, isDefault = true)
    private val itNoAccount = SimUi("sub:2", "IT", 0, SimState.EMERGENCY_ONLY)

    @Test fun theChipShowsWithTwoSimsEvenIfOneCannotCall() {
        val sims = SimPicker.merge(listOf(fr), listOf(itNoAccount))
        assertEquals(listOf("IT", "FR"), sims.map { it.label })   // by slot
        kotlin.test.assertTrue(SimPicker.showChip(sims))
        // like Samsung: one SIM is enough for the chip; no SIM, no chip
        kotlin.test.assertTrue(SimPicker.showChip(listOf(fr)))
        kotlin.test.assertFalse(SimPicker.showChip(emptyList()))
        assertEquals("FR · auto", SimPicker.chipLabel(sims, null))
        assertEquals("FR", SimPicker.chipLabel(sims, "1"))
        // choosing the unusable one never sticks: the chip says what a call would use
        assertEquals("FR · auto", SimPicker.chipLabel(sims, "sub:2"))
        assertEquals("1", SimPicker.resolve(sims, "sub:2"))
    }

    @Test fun aSubscriptionWithAnAccountIsNotDuplicated() {
        assertEquals(1, SimPicker.merge(listOf(fr), listOf(SimUi("sub:1", "FR", 1, SimState.EMERGENCY_ONLY))).size)
    }
}


class SimSlotsTest {
    @Test fun aDeactivatedSlotIsListedAsOffAndNeverPicked() {
        val fr = SimUi("1", "FR", 1, SimState.OK, isDefault = true)
        val slot0 = SimUi("slot:0", "", 0, SimState.OFF)
        val sims = SimPicker.merge(listOf(fr), listOf(slot0))
        assertEquals(listOf("SIM 1", "FR"), sims.map { SimPicker.short(it) })
        assertEquals("1", SimPicker.resolve(sims, "slot:0"))
        assertEquals("FR · auto", SimPicker.chipLabel(sims, null))
    }
}
