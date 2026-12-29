// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class OrbAnimationGateTest {
    @Test fun runsOnlyWhenRequestedAllowedAndMotionNotReduced() {
        assertTrue(VoiceOrbMotion.runs(requested = true, allowed = true, reduceMotion = false))
        assertFalse(VoiceOrbMotion.runs(requested = false, allowed = true, reduceMotion = false))
        assertFalse(VoiceOrbMotion.runs(requested = true, allowed = false, reduceMotion = false))
        assertFalse(VoiceOrbMotion.runs(requested = true, allowed = true, reduceMotion = true))
    }
}
