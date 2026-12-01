// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.ui.buildChatAssistMessages
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** PRIVACY: nothing read from the phone's SMS provider may reach a server. The assist calls (summary,
 * ask, draft reply) are built only through [buildChatAssistMessages]. */
class SmsPrivacyTest {
    private fun msg(id: String, body: String, fromPhone: Boolean) = ChatMessage(
        eventId = id, roomId = "!r:example.org", sender = "@a:example.org", senderName = "Alice", body = body,
        timestampMillis = 1L, mine = false, fromPhone = fromPhone,
    )

    @Test fun phoneSmsAreNeverPartOfAnAssistPayload() {
        val payload = buildChatAssistMessages(listOf(msg("a", "from the bridge", false), msg("b", "from the phone only", true)))
        assertEquals(listOf("from the bridge"), payload.map { it.body })
    }

    @Test fun aPhoneOnlyConversationProducesNothingToSend() {
        assertTrue(buildChatAssistMessages(listOf(msg("a", "secret otp 123456", true), msg("b", "bank", true))).isEmpty())
    }
}
