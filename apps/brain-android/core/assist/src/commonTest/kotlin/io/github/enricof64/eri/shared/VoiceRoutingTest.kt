// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.VoiceOutput
import io.github.enricof64.eri.shared.assist.voice.pickVoiceOutput
import io.github.enricof64.eri.shared.assist.voice.voiceRouteToggleAvailable
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class VoiceRoutingTest {
    private val phone = setOf(VoiceOutput.SPEAKER, VoiceOutput.EARPIECE)

    @Test fun speakerIsTheDefault() = assertEquals(VoiceOutput.SPEAKER, pickVoiceOutput(phone, preferEarpiece = false))

    @Test fun earpieceWhenChosen() = assertEquals(VoiceOutput.EARPIECE, pickVoiceOutput(phone, preferEarpiece = true))

    @Test fun headsetBeatsTheChoice() {
        assertEquals(VoiceOutput.WIRED, pickVoiceOutput(phone + VoiceOutput.WIRED, preferEarpiece = true))
        assertEquals(VoiceOutput.BLUETOOTH, pickVoiceOutput(phone + VoiceOutput.BLUETOOTH, preferEarpiece = true))
        assertEquals(VoiceOutput.WIRED, pickVoiceOutput(phone + VoiceOutput.WIRED + VoiceOutput.BLUETOOTH, preferEarpiece = false))
    }

    @Test fun earpieceChosenButMissingFallsBackToSpeaker() =
        assertEquals(VoiceOutput.SPEAKER, pickVoiceOutput(setOf(VoiceOutput.SPEAKER), preferEarpiece = true))

    @Test fun earpieceOnlyDevice() = assertEquals(VoiceOutput.EARPIECE, pickVoiceOutput(setOf(VoiceOutput.EARPIECE), preferEarpiece = false))

    @Test fun nothingAvailable() = assertNull(pickVoiceOutput(emptySet(), preferEarpiece = true))

    @Test fun toggleHiddenWithAHeadsetOrOnASingleOutput() {
        assertTrue(voiceRouteToggleAvailable(phone))
        assertFalse(voiceRouteToggleAvailable(phone + VoiceOutput.WIRED))
        assertFalse(voiceRouteToggleAvailable(phone + VoiceOutput.BLUETOOTH))
        assertFalse(voiceRouteToggleAvailable(setOf(VoiceOutput.SPEAKER)))
        assertFalse(voiceRouteToggleAvailable(setOf(VoiceOutput.EARPIECE)))
    }
}
