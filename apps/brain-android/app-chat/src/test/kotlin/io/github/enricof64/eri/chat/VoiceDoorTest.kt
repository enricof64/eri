// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.voice.VoiceDoor
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class VoiceDoorTest {
    @Test fun endsOnceAfterTheDoor() {
        val d = VoiceDoor()
        d.arm()
        assertTrue(d.consumeOnEnd())
        assertFalse(d.consumeOnEnd())
    }

    @Test fun anOrdinaryVoiceChatStaysInChat() = assertFalse(VoiceDoor().consumeOnEnd())

    @Test fun aLaterNewChatForgetsTheDoor() {
        val d = VoiceDoor()
        d.arm(); d.disarm()
        assertFalse(d.consumeOnEnd())
    }
}
