// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ReplySuggestionLogicTest {
    private val now = 1_800_000_000_000L
    private val min = 60_000L
    private fun msg(body: String, mine: Boolean = false, ageMin: Long = 45, type: String = "m.text") = ChatMessage(
        eventId = "e-$body-$ageMin", roomId = "!r:x", sender = if (mine) "me" else "them", senderName = "x",
        body = body, timestampMillis = now - ageMin * min, mine = mine, msgtype = type,
    )

    @Test fun anOldEnoughQuestionFromTheOtherPersonIsOffered() {
        assertEquals("Are you coming?", unansweredQuestion(listOf(msg("hi", ageMin = 90), msg("Are you coming?")), now)?.body)
    }

    @Test fun nothingWhenAnsweredTooFreshTooOldOrNotAQuestion() {
        assertNull(unansweredQuestion(listOf(msg("Are you coming?", ageMin = 50), msg("yes", mine = true, ageMin = 40)), now))
        assertNull(unansweredQuestion(listOf(msg("Are you coming?", ageMin = 5)), now))
        assertNull(unansweredQuestion(listOf(msg("Are you coming?", ageMin = 4 * 24 * 60)), now))
        assertNull(unansweredQuestion(listOf(msg("see you there")), now))
        assertNull(unansweredQuestion(emptyList(), now))
    }

    @Test fun mediaAfterTheQuestionDoesNotHideIt() {
        assertEquals("Are you coming?", unansweredQuestion(listOf(msg("Are you coming?", ageMin = 60), msg("photo", ageMin = 50, type = "m.image")), now)?.body)
    }
}
