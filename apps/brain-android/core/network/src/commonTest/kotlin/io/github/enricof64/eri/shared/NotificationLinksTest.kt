// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.BrainSection
import io.github.enricof64.eri.shared.nav.section
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * 21/10: toccare un briefing (`brain://chat/<id>`, conversazione «ERI Agenda»)
 * nelle Notifiche di Second Brain mostrava «Questa sezione arriva presto
 * nell'app: intanto apro Oggi.». Ogni link che il server manda deve avere una
 * destinazione vera: qui i link di brain-assist (notify, job, check-in, task
 * condivisi, lavori in background), nessuno deve restare `Unknown`.
 */
class NotificationLinksTest {
    private val cid = "0123456789abcdef0123456789abcdef"

    private val serverLinks = listOf(
        "brain://today", "brain://eri", "brain://eri?task_id=bg_1", "brain://chat/$cid",
        "brain://chat/$cid?space=ws_01J9Z8Y7X6W5V4T3S2R1Q0P9N8", "brain://code/$cid",
        "brain://contacts", "brain://checkin/42", "brain://notes", "brain://tasks",
        "brain://tasks/list/spesa", "brain://approvals/ap_1", "brain://notifications/n1",
        "brain://calls/c1", "brain://caller?number=%2B33100000000",
        "brain://work/ws_01J9Z8Y7X6W5V4T3S2R1Q0P9N8/tickets/tk_01J9Z8Y7X6W5V4T3S2R1Q0P9N8",
    )

    @Test fun everyServerLinkHasADestination() {
        for (link in serverLinks) {
            val r = assertNotNull(BrainRoute.parse(link), link)
            assertTrue(r !is BrainRoute.Unknown, "senza destinazione: $link")
        }
    }

    @Test fun briefingOpensItsConversation() {
        val r = assertIs<BrainRoute.Chat>(BrainRoute.parse("brain://chat/$cid"))
        assertEquals(cid, r.conversationId)
    }

    @Test fun sectionsWithoutAScreenOfTheirOwn() {
        assertEquals(BrainSection.MEMORIE, BrainRoute.parse("brain://memorie")!!.section)
        assertEquals(BrainSection.DIARIO, BrainRoute.parse("brain://journal")!!.section)
        assertEquals(BrainSection.TASK, BrainRoute.parse("brain://tasks/list/spesa")!!.section)
        assertEquals(BrainSection.CONTATTI, BrainRoute.parse("brain://contacts")!!.section)
        assertEquals(BrainSection.DOCUMENTI, BrainRoute.parse("brain://notes")!!.section)
        assertEquals(BrainRoute.Checkin("42"), BrainRoute.parse("brain://checkin/42"))
        assertEquals(null, BrainRoute.parse("brain://chat/$cid")!!.section)
    }
}
