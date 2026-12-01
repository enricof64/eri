// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ApprovalNotes
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.model.ApprovalCard
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertSame

/** SPEC §393: the `mcp_approval` note hides behind the outcome card; otherwise only its first line shows. */
class ApprovalNotesTest {
    private val note = UiMessage("n1", Role.ASSISTANT, "Done: Create the collection\n\n{\"id\":\"x\",\"titles\":[\"A\"]}",
        kind = "mcp_approval", approvalId = "ap1")
    private val answer = UiMessage("a1", Role.ASSISTANT, "Here you go\nsecond line")
    private val outcome = UiMessage("o1", Role.USER, "[outcome]", kind = "approval_outcome", outcomeApprovalIds = listOf("ap0", "ap1"))

    @Test fun hiddenWhenTheCardIsInTheConversation() {
        val out = ApprovalNotes.visible(listOf(answer, note), listOf(ApprovalCard(id = "ap1", status = "executed")))
        assertEquals(listOf("a1"), out.map { it.id })
    }

    @Test fun hiddenWhenItsOutcomeEntryIsThere() {
        assertEquals(listOf("a1", "o1"), ApprovalNotes.visible(listOf(answer, note, outcome), emptyList()).map { it.id })
    }

    @Test fun firstLineOnlyWhenNoCardIsAvailable() {
        val out = ApprovalNotes.visible(listOf(note), listOf(ApprovalCard(id = "other")))
        assertEquals("Done: Create the collection", out.single().text)
    }

    @Test fun otherMessagesAreUntouched() {
        val list = listOf(answer, outcome)
        assertSame(list, ApprovalNotes.visible(list, listOf(ApprovalCard(id = "ap1"))))
        val other = UiMessage("n2", Role.ASSISTANT, "Done: x\n\nraw", kind = "background_task")
        assertEquals(other, ApprovalNotes.visible(listOf(other, note), emptyList()).first())
    }

    @Test fun indexFollowsTheHiddenOnes() {
        val all = listOf(note, answer, outcome)
        val vis = ApprovalNotes.visible(all, emptyList())
        assertEquals(1, ApprovalNotes.shiftedIndex(all, vis, 2))
    }
}
