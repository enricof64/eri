// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import java.time.LocalDate
import java.time.OffsetDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ScheduleCardLogicTest {
    private val now = 1_800_000_000_000L
    private fun msg(body: String, mine: Boolean = false, at: Long = now, phone: Boolean = false, type: String = "m.text") = ChatMessage(
        eventId = "e$at$body", roomId = "!r:x", sender = if (mine) "me" else "them", senderName = "x",
        body = body, timestampMillis = at, mine = mine, msgtype = type, fromPhone = phone,
    )

    @Test fun phoneSmsAndNonTextNeverLeave() {
        val out = buildScheduleMessages(
            listOf(msg("ci vediamo domani alle 10", phone = true), msg("photo", type = "m.image"), msg("ok domani alle 10"), msg("  ")), now,
        )
        assertEquals(listOf("ok domani alle 10"), out.map { it.text })
    }

    @Test fun sendersAreMeAndThemAndAreCapped() {
        val many = (1..20).map { msg("m$it", mine = it % 2 == 0, at = now + it) }
        val out = buildScheduleMessages(many, now + 20)
        assertEquals(8, out.size)
        assertEquals(listOf("them", "me"), out.takeLast(2).map { it.sender })
        assertEquals("me", out.last().sender)
    }

    @Test fun oldConversationsAreNotChecked() {
        assertTrue(buildScheduleMessages(listOf(msg("domani alle 10", at = now - 4 * 24 * 3600 * 1000L)), now).isEmpty())
    }

    @Test fun triggerOnlyOnProposals() {
        val yes = buildScheduleMessages(listOf(msg("ci vediamo domani alle 10")), now)
        val no = buildScheduleMessages(listOf(msg("grazie mille")), now)
        assertTrue(scheduleTrigger(yes) != null)
        assertNull(scheduleTrigger(no))
    }

    @Test fun relativeDaysAndSlotShift() {
        val start = OffsetDateTime.parse("2026-11-19T10:00:00+01:00")
        assertEquals(1, relativeDay(start, LocalDate.of(2026, 11, 18)))
        assertEquals(0, relativeDay(start, LocalDate.of(2026, 11, 19)))
        assertNull(relativeDay(start, LocalDate.of(2026, 11, 10)))
        val (a, b) = shiftSlot(start, start.plusMinutes(90), LocalDate.of(2026, 11, 21), 19, 30)
        assertEquals("2026-11-21T19:30+01:00", a.toString())
        assertEquals("2026-11-21T21:00+01:00", b.toString())
    }
}
