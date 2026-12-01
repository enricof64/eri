// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.PhoneTimer
import io.github.enricof64.eri.chatui.phone.PhoneTimerTool
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §400: iOS declares the same `set_timer` as Android, so the server sees one tool whatever the phone. */
class PhoneTimerContractTest {
    @Test fun iosAndAndroidDeclareTheSameSetTimer() {
        assertEquals(PhoneTimer.SPEC, PhoneTimerTool.SPEC)
        assertEquals(PhoneTimer.NAME, PhoneTimerTool.NAME)
        assertEquals(PhoneTimer.MAX_SECONDS, PhoneTimerTool.MAX_SECONDS)
    }
}
