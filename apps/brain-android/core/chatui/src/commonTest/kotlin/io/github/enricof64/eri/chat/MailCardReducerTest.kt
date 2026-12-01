// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.mail.MailCardRef
import io.github.enricof64.eri.shared.model.ServerMessage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC §263: the email card ref reaches the message live (`done`) and from the archive; a malformed ref never does. */
class MailCardReducerTest {
    private val ref = MailCardRef("mc_" + "1".repeat(32), "2".repeat(32))

    private fun live(): ConversationState =
        ConversationState(messages = listOf(UiMessage("local-a-t1", Role.ASSISTANT, "Draft ready", streaming = true, turnId = "t1")), busy = true, turnId = "t1")

    @Test fun doneAttachesTheRefToTheTurnsMessage() {
        val s = ConversationReducer.onServer(live(), ServerMessage.Done(turnId = "t1", messageId = "m9", mailCard = ref))
        assertEquals(ref, s.messages.single().mailCard)
    }

    @Test fun aMalformedRefInDoneIsDropped() {
        val s = ConversationReducer.onServer(live(), ServerMessage.Done(turnId = "t1", mailCard = MailCardRef("nope", "x")))
        assertNull(s.messages.single().mailCard)
    }

    @Test fun theArchiveKeepsItAfterAReload() {
        val u = ConversationReducer.fromArchive(HistoryMessage(id = "m9", role = "assistant", content = "Draft ready", mailCard = ref))
        assertEquals(ref, u.mailCard)
        assertNull(ConversationReducer.fromArchive(HistoryMessage(id = "m8", role = "assistant", mailCard = MailCardRef("bad", ""))).mailCard)
    }
}
