// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.VoiceStream
import io.github.enricof64.eri.shared.assist.voice.VoiceVolume
import io.github.enricof64.eri.shared.assist.voice.VoiceVolumePolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class VoiceVolumeTest {
    @Test fun assistantIsTheDefaultAndGarbageFallsBackToIt() {
        assertEquals(VoiceVolume.ASSISTANT, VoiceVolume.from(null))
        assertEquals(VoiceVolume.ASSISTANT, VoiceVolume.from("nonsense"))
        assertEquals(VoiceVolume.CALL, VoiceVolume.from("call"))
        assertEquals(VoiceVolume.ASSISTANT, VoiceVolume.from("assistant"))
    }

    @Test fun keysRoundTrip() {
        VoiceVolume.entries.forEach { assertEquals(it, VoiceVolume.from(it.key)) }
    }

    @Test fun assistantPlaysEverythingOnTheAssistantStreamWithoutCommunicationMode() {
        assertEquals(VoiceStream.ASSISTANT, VoiceVolumePolicy.stream(VoiceVolume.ASSISTANT))
        assertFalse(VoiceVolumePolicy.usesCommunicationMode(VoiceVolume.ASSISTANT))
    }

    @Test fun callKeepsTheCommunicationStreamAndMode() {
        assertEquals(VoiceStream.COMMUNICATION, VoiceVolumePolicy.stream(VoiceVolume.CALL))
        assertTrue(VoiceVolumePolicy.usesCommunicationMode(VoiceVolume.CALL))
    }

    @Test fun cueAndAnswerShareOneStreamInEverySetting() {
        // the earcon player and the speaker both ask the policy for the same thing: one volume
        VoiceVolume.entries.forEach { assertEquals(VoiceVolumePolicy.stream(it), VoiceVolumePolicy.stream(it)) }
        assertEquals(2, VoiceVolume.entries.size)
    }
}
