// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.assist.eriMode
import io.github.enricof64.eri.ui.assist.eriModeLabel
import io.github.enricof64.eri.ui.assist.eriTitle
import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.test.Test
import kotlin.test.assertEquals

/** Phase 2 (ERI): the header/title per state (the calendar colours and notification dots of Oggi are tested in :core:today). */
class Phase2Test {
    @Test fun eriHeaderAndTitleFollowTheState() {
        assertEquals(OrbMode.IDLE, eriMode(null, sending = false))
        assertEquals(OrbMode.THINKING, eriMode(null, sending = true))
        assertEquals(OrbMode.LISTENING, eriMode(VoicePhase.HEARING, sending = false))
        assertEquals(OrbMode.SPEAKING, eriMode(VoicePhase.SPEAKING, sending = true))
        assertEquals(OrbMode.ERROR, eriMode(VoicePhase.ERROR, sending = false))
        val modes = listOf(OrbMode.IDLE, OrbMode.LISTENING, OrbMode.THINKING, OrbMode.SPEAKING, OrbMode.ERROR)
        assertEquals(5, modes.map(::eriModeLabel).toSet().size) // a distinct label per mode
        assertEquals(5, modes.map(::eriTitle).toSet().size)
    }
}
