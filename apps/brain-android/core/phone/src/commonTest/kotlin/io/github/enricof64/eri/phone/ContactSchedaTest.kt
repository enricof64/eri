// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.BriefText
import io.github.enricof64.eri.phone.domain.ContactView
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.isIce
import io.github.enricof64.eri.shared.model.CallerBrief
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerTask
import io.github.enricof64.eri.shared.model.ContactNote
import io.github.enricof64.eri.shared.model.LastTalk
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** p2.10 (DESIGN.md §3/§4 «Scheda contatto»): the pure pieces of the restyled contact page. */
class ContactSchedaTest {
    private fun view(groups: List<String> = emptyList()) =
        ContactView(contactId = 1, lookupKey = null, name = "Anna", groups = groups)

    @Test fun iceBadgeMatchesTheRealGroupCaseInsensitively() {
        assertTrue(view(listOf("ICE")).isIce)
        assertTrue(view(listOf("Famiglia", "ice")).isIce)
        assertTrue(!view(listOf("Famiglia")).isIce)
        assertTrue(!view().isIce)
    }

    @Test fun summaryPrefersTheServerBriefThenTheDescriptionThenANote() {
        // BriefText.firstSentence (reused here) trims the trailing period — same as the
        // existing caller-brief lines, so one period style throughout the call screen/scheda.
        val withBrief = CallerContact(brief = CallerBrief(fact = "Allergica alle noci."))
        assertEquals("Allergica alle noci", BriefText.summary(withBrief))
        // an older server (no `brief`) must not lose the last-talk line the pre-redesign card showed
        val withLastTalk = CallerContact(lastTalk = LastTalk(date = "2026-11-09", text = "la caldaia"), description = "Ignorato: il last talk vince prima della descrizione")
        assertEquals("2026-11-09: la caldaia", BriefText.summary(withLastTalk))
        val withDescription = CallerContact(description = "Lavora da casa il venerdì.")
        assertEquals("Lavora da casa il venerdì", BriefText.summary(withDescription))
        val withNoteOnly = CallerContact(notes = listOf(ContactNote(body = "Ama il tè verde.")))
        assertEquals("Ama il tè verde", BriefText.summary(withNoteOnly))
        assertNull(BriefText.summary(CallerContact()))
    }

    @Test fun todoLinesPreferTheServerBriefElseTheOpenTasks() {
        val withBrief = CallerContact(brief = CallerBrief(tasks = listOf("Mandare il preventivo", "Richiamare lunedì")),
            openTasks = listOf(CallerTask(title = "Ignorato: il brief vince")))
        assertEquals(listOf("Mandare il preventivo", "Richiamare lunedì"), BriefText.todoLines(withBrief))
        val withTasksOnly = CallerContact(openTasks = listOf(CallerTask(title = "Portare i documenti", dueDate = "2026-11-20")))
        assertEquals(listOf("Portare i documenti · 2026-11-20"), BriefText.todoLines(withTasksOnly))
        assertEquals(emptyList(), BriefText.todoLines(CallerContact()))
    }

    private fun call(id: Long, n: String) = RecentCall(id, n, null, RecentKind.OUTGOING, id, 10)

    @Test fun ultimeChiamateFiltersByMatchKeyNotRawFormatting() {
        val calls = listOf(
            call(1, "+33 6 39 98 00 01"), // same number as the contact, different formatting
            call(2, "0700000000"), // someone else
        )
        val mine = Recents.forNumbers(calls, listOf("0639980001"))
        assertEquals(listOf(1L), mine.map { it.id })
    }
}
