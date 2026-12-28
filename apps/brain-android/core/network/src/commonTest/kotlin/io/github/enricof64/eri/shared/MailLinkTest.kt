// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.MailLink
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** `brain://mail`: the link of a new-mail notification. Opaque ids only; ERI Brain does not swallow it as «unknown». */
class MailLinkTest {
    @Test fun theBareLinkIsTheInbox() {
        assertEquals(BrainRoute.Mail(MailLink()), BrainRoute.parse("brain://mail"))
    }

    @Test fun aMailboxAndAConversationAreCarried() {
        assertEquals(MailLink("box-1"), MailLink.parse("brain://mail?mailbox=box-1"))
        assertEquals(MailLink("box-1", "c9"), MailLink.parse("brain://mail/box-1/c9"))
        assertEquals(BrainRoute.Mail(MailLink("box-1", "c9")), BrainRoute.parse("brain://mail/box-1/c9"))
    }

    @Test fun idsWithSpecialCharactersRoundTrip() {
        val l = MailLink("a.b", "x:y?z")
        assertEquals(l, MailLink.parse(l.toUri()))
        assertEquals(MailLink("m"), MailLink.parse(MailLink("m").toUri()))
    }

    @Test fun aBadIdIsDroppedAndTheLinkOpensTheInbox() {
        assertEquals(MailLink(), MailLink.parse("brain://mail?mailbox=%0A"))
        assertEquals(MailLink("m"), MailLink.parse("brain://mail/m/%20"))
        assertEquals(MailLink(), MailLink.parse("brain://mail?mailbox=" + "a".repeat(400)))
    }

    @Test fun otherLinksAreNotMailLinks() {
        assertNull(MailLink.parse("brain://today"))
        assertNull(MailLink.parse(null))
        assertNull(MailLink.parse("https://mail"))
    }
}
