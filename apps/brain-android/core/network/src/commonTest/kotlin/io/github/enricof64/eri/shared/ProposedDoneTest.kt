// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketComment
import io.github.enricof64.eri.shared.work.WorkRules
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §423.3: «proposed done» is the label, or a `review` ticket with the agent's comment; nothing else is inferred. */
class ProposedDoneTest {
    @Test fun theLabelMarksAnOpenTicket() {
        assertTrue(WorkRules.proposedDone(Ticket(statusCategory = "started", labels = listOf("Proposed-Done"))))
    }

    @Test fun aReviewTicketNeedsTheAgentsComment() {
        val c = TicketComment(body = "proposed done: tests are green")
        assertTrue(WorkRules.proposedDone(Ticket(statusCategory = "review", comments = listOf(c))))
        assertEquals("tests are green", WorkRules.proposedDoneNote(Ticket(comments = listOf(c))))
        assertFalse(WorkRules.proposedDone(Ticket(statusCategory = "review")))                  // a plain review ticket is not it
        assertFalse(WorkRules.proposedDone(Ticket(statusCategory = "started", comments = listOf(c))))
    }

    @Test fun aClosedTicketIsNeverProposedDone() {
        assertFalse(WorkRules.proposedDone(Ticket(statusCategory = "done", labels = listOf("proposed-done"))))
    }
}
