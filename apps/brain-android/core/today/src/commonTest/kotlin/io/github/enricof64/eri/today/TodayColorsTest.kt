// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.ui.theme.DarkPalette
import io.github.enricof64.eri.ui.theme.LightPalette
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals

/** Moved from androidApp's Phase2Test (SPEC 551): calendar colours and notification dots. */
class TodayColorsTest {
    @Test fun calendarsMapOntoTheDesignsDataColours() {
        assertEquals(CalendarColors.Kind.FAMILY, CalendarColors.kind("Family Calendar"))
        assertEquals(CalendarColors.Kind.FAMILY, CalendarColors.kind("Famiglia"))
        assertEquals(CalendarColors.Kind.WORK, CalendarColors.kind("Lavoro"))
        assertEquals(CalendarColors.Kind.WORK, CalendarColors.kind("work@company"))
        assertEquals(CalendarColors.Kind.PERSONAL, CalendarColors.kind("Personale"))
        assertEquals(CalendarColors.Kind.PERSONAL, CalendarColors.kind(null))
        assertEquals(DarkPalette.aqua, CalendarColors.color("Family", DarkPalette))
        assertEquals(LightPalette.lilac, CalendarColors.color("Lavoro", LightPalette))
        assertEquals(LightPalette.amber, CalendarColors.color("", LightPalette))
    }

    @Test fun notificationDotsUseAccentsByCategory() {
        assertEquals(DarkPalette.rose, notificationColor(InboxCategory.ALERT, DarkPalette))
        assertEquals(DarkPalette.amber, notificationColor(InboxCategory.BRIEFING, DarkPalette))
        assertNotEquals(notificationColor(InboxCategory.REMINDER, DarkPalette), notificationColor(InboxCategory.MESSAGE, DarkPalette))
    }

    @Test fun coordinatesHaveFourDecimalsAndADot() {
        assertEquals("12.3456, 7.8900", coordinate(12.3456, 7.89))
        assertEquals("-0.5000, 12.0000", coordinate(-0.5, 12.0))
        assertEquals("0.0000, 0.0000", coordinate(0.0, -0.00001))
    }

    @Test fun commonFormatsKeepTheIosSpelling() {
        assertEquals("1,234", groupDigits(1234, ","))
        assertEquals("-12.345.678", groupDigits(-12345678, "."))
        assertEquals("1.3", oneDecimal(1.26, "."))
        assertEquals("72", CommonTodayFormats.score(72.04))
        assertEquals("6.5", CommonTodayFormats.score(6.5))
        assertEquals("—", CommonTodayFormats.score(null))
    }
}
