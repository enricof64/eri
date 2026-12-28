// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import kotlin.test.Test
import kotlin.test.assertEquals

class MailFormatTest {
    private val now = 1_798_000_000_000L   // 2026-12-23T04:26:40Z

    @Test fun todayShowsTheLocalTimeOtherDaysTheDate() {
        assertEquals(WhenLabel.Time("03:00"), MailFormat.whenLabel("2026-12-23T03:00:00+00:00", now, 0))
        assertEquals(WhenLabel.Time("05:00"), MailFormat.whenLabel("2026-12-23T03:00:00+00:00", now, 120), "two hours east of UTC")
        assertEquals(WhenLabel.Day(22, 12), MailFormat.whenLabel("2026-12-22T23:00:00+00:00", now, 0))
        assertEquals(WhenLabel.Time("01:00"), MailFormat.whenLabel("2026-12-22T23:00:00+00:00", now, 120), "late yesterday UTC is already today at +2")
        assertEquals(WhenLabel.DayYear(1, 12, 2025), MailFormat.whenLabel("2025-12-01T10:36:00+00:00", now, 0))
        assertEquals(WhenLabel.None, MailFormat.whenLabel("", now, 0))
    }

    @Test fun initialsAndSenders() {
        assertEquals("B", MailFormat.initial("bob rossi")); assertEquals("3", MailFormat.initial("  3rd")); assertEquals("?", MailFormat.initial("")); assertEquals("?", MailFormat.initial("<>"))
        assertEquals("(none)", MailFormat.senders(emptyList(), "(none)")); assertEquals("Bob, Carla", MailFormat.senders(listOf("Bob", "Carla"), "x"))
        assertEquals("Bob, Carla +2", MailFormat.senders(listOf("Bob", "Carla", "Dana", "Eli"), "x"))
    }

    @Test fun aTemplateGreetsByFirstNameNeverByAddress() {
        assertEquals("Luna", firstName("Luna Rossi")); assertEquals("Luna", firstName("  Luna ")); assertEquals("", firstName("luna@example.org")); assertEquals("", firstName(""))
    }
}
