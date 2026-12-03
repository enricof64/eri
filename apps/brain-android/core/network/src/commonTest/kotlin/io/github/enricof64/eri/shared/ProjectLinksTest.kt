// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.ChatLink
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC §832: the links of the shared-folder / project-invitation notifications. */
class ProjectLinksTest {
    private val pid = "01JABCDEFGHJKMNPQRSTVWXYZ0"

    @Test fun invitationLandsOnTheInvitations() {
        assertEquals(BrainRoute.Projects(pid, invites = true), BrainRoute.parse("brain://projects/invites?folder=$pid"))
        assertEquals(BrainRoute.Projects(null, invites = true), BrainRoute.parse("brain://projects/invites"))
        assertEquals(BrainRoute.Projects(null, invites = true), BrainRoute.parse("brain://progetti/inviti"))
    }

    @Test fun answerOpensTheProject() {
        assertEquals(BrainRoute.Projects(pid, invites = false), BrainRoute.parse("brain://projects?folder=$pid"))
        assertEquals(BrainRoute.Projects(null, invites = false), BrainRoute.parse("brain://projects"))
    }

    @Test fun theOldFolderLinkIsAFolderNotAConversation() {
        // it used to parse as the conversation «folder» and fail with history.not_found
        assertEquals(BrainRoute.Projects(pid), BrainRoute.parse("brain://chat/folder/$pid"))
        assertNull(ChatLink.conversationId("brain://chat/folder/$pid"))
        assertEquals(BrainRoute.Projects(null), BrainRoute.parse("brain://chat/folder"))
        // a conversation still parses as one
        assertEquals(BrainRoute.Chat("abc"), BrainRoute.parse("brain://chat/abc"))
    }

    @Test fun malformedIdsAreDropped() {
        assertEquals(BrainRoute.Projects(null, invites = true), BrainRoute.parse("brain://projects/invites?folder=../x"))
        assertEquals(BrainRoute.Projects(null, invites = true), BrainRoute.parse("brain://projects/invites?folder=a%20b"))
        assertEquals(BrainRoute.Projects(null), BrainRoute.parse("brain://chat/folder/a%2Fb"))
    }

    @Test fun handOffLinkRoundTrips() {
        assertEquals("brain://projects/invites?folder=$pid", ChatLink.projectsUri(pid, invites = true))
        assertEquals("brain://projects", ChatLink.projectsUri(null, invites = false))
        assertNull(ChatLink.projectsUri("../x", invites = true))
        assertEquals(BrainRoute.Projects(pid, true), BrainRoute.parse(ChatLink.projectsUri(pid, invites = true)))
    }
}
