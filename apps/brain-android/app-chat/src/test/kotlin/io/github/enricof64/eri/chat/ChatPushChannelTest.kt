// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.push.ChatPushChannel
import io.github.enricof64.eri.shared.push.ChannelImportance
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ChatPushChannelTest {
    @Test fun approvalsAndOutcomesGoToTheApprovalsChannel() {
        assertEquals(ChatPushChannel.APPROVALS, ChatPushChannel.forMessage("approval", null, "brain://approvals/x"))
        assertEquals(ChatPushChannel.APPROVALS, ChatPushChannel.forMessage("approval_result", "warning", null))
    }

    @Test fun chatAnswersAndCodeSessionsPopUp() {
        assertEquals(ChatPushChannel.ANSWERS, ChatPushChannel.forMessage("assist", null, "brain://chat/c1"))
        assertEquals(ChatPushChannel.ANSWERS, ChatPushChannel.forMessage("system", null, "brain://code/s1"))
        assertEquals(ChatPushChannel.ANSWERS, ChatPushChannel.forMessage("system", "critical", null))
        assertEquals(ChatPushChannel.OTHER, ChatPushChannel.forMessage("system", "info", "brain://today"))
    }

    @Test fun answersAndApprovalsAreHeadsUpAndIdsAreVersioned() {
        assertEquals(ChannelImportance.HIGH, ChatPushChannel.ANSWERS.importance)
        assertEquals(ChannelImportance.HIGH, ChatPushChannel.APPROVALS.importance)
        assertEquals(ChannelImportance.DEFAULT, ChatPushChannel.OTHER.importance)
        assertTrue(ChatPushChannel.entries.all { it.id.matches(Regex("chat_[a-z]+_v\\d+")) })
    }
}
