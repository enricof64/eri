// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.CalendarOption
import io.github.enricof64.eri.shared.model.CalendarPicker
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class CalendarPickerTest {
    private val all = listOf(
        CalendarOption("Tasks", account = "Acme"),
        CalendarOption("Work", writable = false, reason = "read_only", account = "Corp"),
        CalendarOption("Family", account = "Acme"),
        CalendarOption("Personal", account = "ERI"),
        CalendarOption("Contact birthdays", account = "Acme"),
        CalendarOption("Family", account = "ERI"),
        CalendarOption("Holidays", writable = false, reason = "subscribed"),
    )

    @Test fun hidesReadOnlyAndHelperCalendarsAndPutsTheNativeAccountFirst() {
        val c = CalendarPicker.choices(all)
        assertEquals(listOf("Family" to "ERI", "Personal" to "ERI", "Family" to "Acme"), c.usable.map { it.name to it.account })
        assertTrue(c.disabled.isEmpty())
        assertEquals(setOf("Family"), c.ambiguousNames)
        assertEquals("Family", c.selected)
    }

    @Test fun rememberedChoiceWinsWhileUsableElseFirst() {
        assertEquals("Personal", CalendarPicker.choices(all, preferred = listOf("Personal")).selected)
        assertEquals("Family", CalendarPicker.choices(all, preferred = listOf("Work", "")).selected)
        assertEquals("Family", CalendarPicker.choices(all, preferred = listOf("Gone")).selected)
    }

    @Test fun refusedCalendarsLeaveTheList() {
        val c = CalendarPicker.choices(all, refused = setOf("Personal"))
        assertTrue(c.usable.none { it.name == "Personal" })
    }

    @Test fun listsDisabledOnlyWhenNothingIsWritable() {
        val onlyRo = listOf(CalendarOption("Work", writable = false), CalendarOption("Tasks"))
        val c = CalendarPicker.choices(onlyRo)
        assertTrue(c.usable.isEmpty())
        assertEquals(listOf("Work"), c.disabled.map { it.name })
        assertEquals("", c.selected)
        assertTrue(CalendarPicker.choices(emptyList()).isEmpty)
    }

    @Test fun colourIsTheCalendarsOwnOrStable() {
        assertEquals(0xFF112233L, CalendarPicker.dotColor(CalendarOption("A", color = "#112233")))
        val a = CalendarPicker.dotColor(CalendarOption("Personal"))
        assertEquals(a, CalendarPicker.dotColor(CalendarOption("Personal", color = "bad")))
        assertEquals(null, CalendarPicker.parseColor("#12"))
    }

    @Test fun helperDetection() {
        assertTrue(CalendarPicker.isHelper(CalendarOption("Reminders")))
        assertTrue(CalendarPicker.isHelper(CalendarOption("Contact birthdays")))
        assertTrue(!CalendarPicker.isHelper(CalendarOption("Personal")))
    }
}
