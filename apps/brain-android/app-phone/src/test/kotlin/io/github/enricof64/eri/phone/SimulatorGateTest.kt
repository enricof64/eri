// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.SimulatorGate
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** p2.8 (SPEC §189.30): the debug simulator page never offers a scenario Android will refuse. */
class SimulatorGateTest {
    @Test fun aDisabledAccountShowsTheStepsAndDisablesTheScenarios() {
        val v = SimulatorGate.view(enabled = false, refusedNotEnabled = false, isDefault = false, roleAvailable = true)
        assertFalse(v.scenariosEnabled)
        assertTrue(v.showEnableSteps)
    }

    @Test fun anUnreadableFlagKeepsTheButtonsUntilTheFirstRefusal() {
        assertTrue(SimulatorGate.view(null, false, false, true).scenariosEnabled)
        val after = SimulatorGate.view(null, true, false, true)
        assertFalse(after.scenariosEnabled)
        assertTrue(after.showEnableSteps)
        assertTrue(SimulatorGate.view(true, true, false, true).scenariosEnabled)
    }

    @Test fun whileEriIsTheDefaultTheWayBackIsAlwaysShown() {
        val v = SimulatorGate.view(true, false, isDefault = true, roleAvailable = true)
        assertTrue(v.showBackToSamsung)
        assertFalse(v.showTryAsDefault)
        assertTrue(SimulatorGate.view(true, false, false, true).showTryAsDefault)
        assertFalse(SimulatorGate.view(true, false, false, false).showTryAsDefault)
    }

    @Test fun telecomsRefusalIsRecognised() {
        assertTrue(SimulatorGate.isNotEnabled(SecurityException("This PhoneAccountHandle is not enabled for this user!")))
        assertTrue(SimulatorGate.isNotEnabled(IllegalArgumentException("account not enabled")))
        assertFalse(SimulatorGate.isNotEnabled(SecurityException("Neither user 10 nor current process has CALL_PHONE")))
        assertFalse(SimulatorGate.isNotEnabled(RuntimeException("boom")))
    }
}
