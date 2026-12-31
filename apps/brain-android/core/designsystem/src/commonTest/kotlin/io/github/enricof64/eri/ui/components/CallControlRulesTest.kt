// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class CallControlRulesTest {
    @Test fun sideNeverBelowTouchTarget() {
        assertEquals(48.dp, CallControlRules.side(30.dp))
        assertEquals(48.dp, CallControlRules.side(48.dp))
        assertEquals(76.dp, CallControlRules.side(76.dp))
    }

    @Test fun dimmedControlIsDisabledUnlessOverridden() {
        assertFalse(CallControlRules.enabled(dim = true))
        assertTrue(CallControlRules.enabled(dim = false))
        assertTrue(CallControlRules.enabled(dim = true, enabledOverride = true))
        assertFalse(CallControlRules.enabled(dim = false, enabledOverride = false))
    }

    @Test fun togglesAreSwitchesAndActionsAreButtons() {
        assertEquals(Role.Switch, CallControlRules.role(true))
        assertEquals(Role.Button, CallControlRules.role(false))
    }
}
