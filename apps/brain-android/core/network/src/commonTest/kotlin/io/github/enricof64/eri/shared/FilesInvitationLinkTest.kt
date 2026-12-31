// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs

/** `brain://files/invitations`: the link of the notification of a share offered in ERI Files. Only a number travels. */
class FilesInvitationLinkTest {
    @Test fun theInboxLinkCarriesOnlyANumericId() {
        assertEquals(BrainRoute.FilesInvitations("42"), BrainRoute.parse("brain://files/invitations?id=42"))
        assertEquals(BrainRoute.FilesInvitations(null), BrainRoute.parse("brain://files/invitations"))
    }

    @Test fun anythingElseInTheIdIsDroppedAndOtherPathsAreUnknown() {
        assertEquals(BrainRoute.FilesInvitations(null), BrainRoute.parse("brain://files/invitations?id=../x"))
        assertEquals(BrainRoute.FilesInvitations(null), BrainRoute.parse("brain://files/invitations?id=1234567890123456789"))
        assertIs<BrainRoute.Unknown>(BrainRoute.parse("brain://files/devices"))
        assertIs<BrainRoute.Unknown>(BrainRoute.parse("brain://files"))
    }
}

class FilesLinkSchemeTest {
    @Test fun bothSchemesOpenTheInbox() {
        assertEquals(true, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations("brain://files/invitations?id=7"))
        assertEquals(true, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations("eri-files://invitations?id=7"))
        assertEquals(true, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations("ERI-FILES://invitations"))
    }

    @Test fun otherLinksAreNotTheInbox() {
        assertEquals(false, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations(null))
        assertEquals(false, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations("eri-files://devices"))
        assertEquals(false, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations("brain://today"))
        assertEquals(false, io.github.enricof64.eri.shared.nav.FilesLink.isInvitations("https://example.org/invitations"))
    }

    @Test fun theNotificationLinkCarriesOnlyANumber() {
        assertEquals("brain://files/invitations?id=42", io.github.enricof64.eri.shared.nav.FilesLink.invitationsLink(42))
        assertEquals("brain://files/invitations", io.github.enricof64.eri.shared.nav.FilesLink.invitationsLink(null))
        assertEquals("brain://files/invitations", io.github.enricof64.eri.shared.nav.FilesLink.invitationsLink(-1))
    }
}
