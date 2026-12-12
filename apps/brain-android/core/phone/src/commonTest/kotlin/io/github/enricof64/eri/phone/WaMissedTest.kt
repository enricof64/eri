// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.WaMissed
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class WaMissedTest {
    private val wa = "com.whatsapp"

    @Test fun nameInTitleAndPhraseInText() {
        val e = WaMissed.parse(wa, null, "Lucia", "Chiamata persa", 1_000L)
        assertNotNull(e); assertEquals("Lucia", e.name); assertFalse(e.video); assertEquals(1_000L, e.atMillis)
    }

    @Test fun phraseInTitleNameInText() {
        val e = WaMissed.parse(wa, null, "Missed voice call", "Lucia", 5L)
        assertNotNull(e); assertEquals("Lucia", e.name)
    }

    @Test fun videoIsRecognised() {
        assertTrue(WaMissed.parse(wa, null, "Luca", "Videochiamata persa", 1L)!!.video)
        assertTrue(WaMissed.parse("com.whatsapp.w4b", null, "Anna", "Missed video call", 1L)!!.video)
        assertEquals("Marc", WaMissed.parse(wa, null, "Marc", "Appel vidéo manqué", 1L)!!.name)
    }

    @Test fun categoryAloneIsEnough() {
        assertNotNull(WaMissed.parse(wa, "missed_call", "Lucia", "", 1L))
    }

    @Test fun messagesAndOtherAppsAreIgnored() {
        assertNull(WaMissed.parse(wa, "msg", "Lucia", "ci vediamo alle otto?", 1L))
        assertNull(WaMissed.parse(wa, null, "Lucia", "ti ho cercato: chiamata persa?", 1L))
        assertNull(WaMissed.parse("com.other.app", "missed_call", "Lucia", "Chiamata persa", 1L))
        assertNull(WaMissed.parse(null, null, "Lucia", "Chiamata persa", 1L))
    }

    @Test fun aSummaryWithoutAnyNameIsDropped() {
        assertNull(WaMissed.parse(wa, null, "Chiamata persa", "", 1L))
    }

    @Test fun theRowIsAMissedWhatsAppCallWithNoNumber() {
        val r = WaMissed.parse(wa, null, "Lucia", "Chiamata persa", 9L)!!.toRecentCall()
        assertEquals(RecentKind.MISSED, r.kind); assertEquals("", r.number); assertEquals("whatsapp", r.source)
        assertTrue(WaMissed.isWaRow(r.id)); assertFalse(WaMissed.isWaRow(42L))
    }

    @Test fun groupingNeverMergesTwoNamelessNumbersNorWhatsAppWithTheCallLog() {
        val a = WaMissed.parse(wa, null, "Lucia", "Chiamata persa", 3_000L)!!.toRecentCall()
        val b = WaMissed.parse(wa, null, "Matteo", "Chiamata persa", 2_000L)!!.toRecentCall()
        val c = WaMissed.parse(wa, null, "Matteo", "Chiamata persa", 1_000L)!!.toRecentCall()
        val sim = RecentCall(7, "", "Matteo", RecentKind.MISSED, 500L, 0)
        val g = Recents.group(listOf(a, b, c, sim))
        assertEquals(listOf(1, 2, 1), g.map { it.count })
    }
}
