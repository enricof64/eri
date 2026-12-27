// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.offline

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class WakeWordHealthTest {
    private fun v(on: Boolean, running: Boolean, mic: Boolean = true, model: Boolean = true) =
        WakeWordHealth.verdict(on, running, mic, model)

    @Test fun offIsNeverWatched() {
        assertEquals(WakeVerdict.OFF, v(on = false, running = false))
        assertEquals(WakeVerdict.OFF, v(on = false, running = true))
    }

    @Test fun runningIsHealthy() = assertEquals(WakeVerdict.HEALTHY, v(on = true, running = true))

    @Test fun onButNotRunningIsDead() = assertEquals(WakeVerdict.DEAD, v(on = true, running = false))

    @Test fun missingMicOrModelIsAPrerequisiteNotADeath() {
        assertEquals(WakeVerdict.PREREQUISITE_MISSING, v(on = true, running = false, mic = false))
        assertEquals(WakeVerdict.PREREQUISITE_MISSING, v(on = true, running = false, model = false))
    }

    @Test fun reasonIsNoneWhenOffOrRunning() {
        assertEquals(WakeStopReason.NONE, WakeWordHealth.inferReason(false, false, true, WakeStopReason.START_REFUSED))
        assertEquals(WakeStopReason.NONE, WakeWordHealth.inferReason(true, true, true, WakeStopReason.START_REFUSED))
    }

    @Test fun aStoredReasonWins() =
        assertEquals(WakeStopReason.PROBE_GUARD, WakeWordHealth.inferReason(true, false, true, WakeStopReason.PROBE_GUARD))

    @Test fun uncleanPersistedRunningMeansKilled() =
        assertEquals(WakeStopReason.PROCESS_KILLED, WakeWordHealth.inferReason(true, false, true, WakeStopReason.NONE))

    @Test fun neverRunningMeansNotStarted() =
        assertEquals(WakeStopReason.NOT_STARTED, WakeWordHealth.inferReason(true, false, false, WakeStopReason.NONE))

    @Test fun crashGuardPauseIsNotAutoRestarted() {
        assertFalse(WakeWordHealth.mayAutoStart(WakeStopReason.PROBE_GUARD))
        assertTrue(WakeWordHealth.mayAutoStart(WakeStopReason.PROCESS_KILLED))
        assertTrue(WakeWordHealth.mayAutoStart(WakeStopReason.START_REFUSED))
    }

    @Test fun reasonCodesAreStableAndUnique() {
        val codes = WakeStopReason.entries.map { it.code }
        assertEquals(codes.size, codes.toSet().size)
        WakeStopReason.entries.forEach { assertEquals(it, WakeStopReason.fromCode(it.code)) }
        assertEquals(WakeStopReason.NONE, WakeStopReason.fromCode("garbage"))
        assertEquals(WakeStopReason.NONE, WakeStopReason.fromCode(null))
    }

    @Test fun onlyPermissionAndModelNeedAPrerequisite() {
        assertEquals(setOf(WakeStopReason.NO_PERMISSION, WakeStopReason.MODEL_MISSING), WakeStopReason.entries.filter { it.needsPrerequisite }.toSet())
    }
}
