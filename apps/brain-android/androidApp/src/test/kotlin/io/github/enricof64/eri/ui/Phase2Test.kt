package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.ui.assist.eriMode
import io.github.enricof64.eri.ui.assist.eriModeLabel
import io.github.enricof64.eri.ui.assist.eriTitle
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.DarkPalette
import io.github.enricof64.eri.ui.theme.LightPalette
import io.github.enricof64.eri.ui.today.CalendarColors
import io.github.enricof64.eri.ui.today.notificationColor
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals

/** Phase 2 (Oggi + ERI): calendar colours, notification dots, ERI's header/title per state. */
class Phase2Test {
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

    @Test fun eriHeaderAndTitleFollowTheState() {
        assertEquals(OrbMode.IDLE, eriMode(null, sending = false))
        assertEquals(OrbMode.THINKING, eriMode(null, sending = true))
        assertEquals(OrbMode.LISTENING, eriMode(VoicePhase.HEARING, sending = false))
        assertEquals(OrbMode.SPEAKING, eriMode(VoicePhase.SPEAKING, sending = true))
        assertEquals(OrbMode.ERROR, eriMode(VoicePhase.ERROR, sending = false))
        assertEquals(
            listOf("PRONTA", "TI ASCOLTO", "STO PENSANDO", "STA PARLANDO", "OFFLINE"),
            listOf(OrbMode.IDLE, OrbMode.LISTENING, OrbMode.THINKING, OrbMode.SPEAKING, OrbMode.ERROR).map(::eriModeLabel),
        )
        assertEquals("Chiedi a ERI", eriTitle(OrbMode.IDLE))
        assertEquals("ERI non è raggiungibile", eriTitle(OrbMode.ERROR))
    }
}
