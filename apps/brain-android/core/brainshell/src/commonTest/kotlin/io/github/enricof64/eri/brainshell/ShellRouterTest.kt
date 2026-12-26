// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ShellRouterTest {
    private val pair = "sbpair_" + "a".repeat(20)

    @Test fun startsOnToday() = assertEquals(ShellTab.TODAY, ShellRouter().state.value.tab)

    @Test fun notABrainLinkChangesNothing() {
        val r = ShellRouter()
        assertFalse(r.onLink("https://example.org/x"))
        assertFalse(r.onLink(null))
        assertEquals(ShellState(), r.state.value)
    }

    @Test fun eriOpensANewChat() {
        val r = ShellRouter()
        assertTrue(r.onLink("brain://eri"))
        assertEquals(ShellState(tab = ShellTab.CHAT, newChat = true), r.state.value)
    }

    @Test fun aChatLinkOpensThatConversation() {
        val r = ShellRouter()
        r.onLink("brain://chat/abc123")
        assertEquals(ShellTab.CHAT, r.state.value.tab)
        assertEquals("abc123", r.state.value.openConversation)
        assertFalse(r.state.value.newChat)
        r.chatRequestHandled()
        assertNull(r.state.value.openConversation)
        assertEquals(ShellTab.CHAT, r.state.value.tab)
    }

    @Test fun profilesLinkGoesToSettingsAndTodayLinksToToday() {
        val r = ShellRouter()
        r.onLink("brain://profiles")
        assertEquals(ShellTab.MORE, r.state.value.tab)
        assertEquals(MoreSection.SETTINGS, r.state.value.sub)
        r.onLink("brain://today"); assertEquals(ShellTab.TODAY, r.state.value.tab); assertNull(r.state.value.sub)
        r.onLink("brain://checkin/9"); assertEquals(ShellTab.TODAY, r.state.value.tab)
    }

    @Test fun sectionsTheAppHasOpenWhereAndroidOpensThem() {
        val r = ShellRouter()
        r.onLink("brain://memories"); assertEquals(ShellState(tab = ShellTab.MEMORIES), r.state.value)
        r.onLink("brain://notifications/n1")
        assertEquals(ShellTab.MORE, r.state.value.tab); assertEquals(MoreSection.NOTIFICATIONS, r.state.value.sub)
        assertEquals(ShellTab.MEMORIES, r.state.value.from)
        r.onLink("brain://journal"); assertEquals(MoreSection.JOURNAL, r.state.value.sub)
        assertEquals(ShellTab.MEMORIES, r.state.value.from, "a second section keeps where the first was opened from")
    }

    @Test fun newsOpensItsSection() {
        val r = ShellRouter()
        r.onLink("brain://news"); assertEquals(MoreSection.NEWS, r.state.value.sub)
    }

    @Test fun sectionsTheIosAppDoesNotHaveLandOnToday() {
        val r = ShellRouter()
        r.select(ShellTab.MORE)
        r.onLink("brain://tasks"); assertEquals(ShellState(tab = ShellTab.TODAY), r.state.value)   // ERI Task
        r.select(ShellTab.MEMORIES)
        r.onLink("brain://nothing-we-know"); assertEquals(ShellTab.TODAY, r.state.value.tab)
    }

    @Test fun contactsCallsAndDocumentsHaveTheirSections() {
        val r = ShellRouter()
        r.onLink("brain://contacts"); assertEquals(MoreSection.CONTACTS, r.state.value.sub)
        r.onLink("brain://calls/7"); assertEquals(MoreSection.CALLS, r.state.value.sub)
        r.onLink("brain://notes"); assertEquals(MoreSection.FILES, r.state.value.sub)
        assertEquals(ShellTab.MORE, r.state.value.tab)
    }

    @Test fun backFromASectionReturnsToTheTabItCameFrom() {
        val r = ShellRouter()
        r.select(ShellTab.TODAY)
        r.open(MoreSection.NOTIFICATIONS)          // the bell on Oggi
        assertEquals(ShellState(tab = ShellTab.MORE, sub = MoreSection.NOTIFICATIONS, from = ShellTab.TODAY), r.state.value)
        r.back()
        assertEquals(ShellTab.TODAY, r.state.value.tab); assertNull(r.state.value.sub)
        r.select(ShellTab.MORE); r.open(MoreSection.SETTINGS)   // a tile of the grid
        r.back()
        assertEquals(ShellState(tab = ShellTab.MORE, from = ShellTab.MORE), r.state.value)
        r.back()   // nothing to go back to: stays
        assertEquals(ShellTab.MORE, r.state.value.tab)
    }

    @Test fun aBarTapLeavesTheSectionAndGoesToTheRootOfTheTab() {
        val r = ShellRouter()
        r.open(MoreSection.JOURNAL)
        r.select(ShellTab.AGENDA)
        assertNull(r.state.value.sub); assertEquals(ShellTab.AGENDA, r.state.value.tab)
    }

    @Test fun anInvitationLinkWaitsForTheOnboardingScreen() {
        val r = ShellRouter()
        r.onLink("brain://add-profile?server=https%3A%2F%2Fbrain.example.org&pair=$pair&name=Phone")
        val s = r.state.value
        assertTrue(s.addingProfile)
        assertEquals("https://brain.example.org", s.invite?.server)
        assertEquals(pair, s.invite?.pairingCode)
        // a link must not connect by itself: the onboarding screen asks first
        assertTrue(s.inviteFromLink)
        r.addProfileFinished()
        assertEquals(ShellState(), r.state.value)
    }

    @Test fun anInvitationFromTheQrScannerIsNotMarkedAsFromALink() {
        val r = ShellRouter()
        r.onLink("brain://add-profile?server=https%3A%2F%2Fbrain.example.org&pair=$pair&name=Phone")
        val invite = r.state.value.invite!!
        r.addProfileFinished()
        r.inviteFromQr(invite)
        assertTrue(r.state.value.addingProfile)
        assertFalse(r.state.value.inviteFromLink)
    }

    @Test fun anInvalidInvitationSaysWhyAndOpensNothing() {
        val r = ShellRouter()
        r.onLink("brain://add-profile?server=not-a-url&pair=x")
        val s = r.state.value
        assertFalse(s.addingProfile)
        assertNull(s.invite)
        assertTrue(!s.linkProblem.isNullOrBlank())
        r.linkProblemShown()
        assertNull(r.state.value.linkProblem)
    }

    @Test fun theBriefOpensItsConversationInTheChatTab() {
        val r = ShellRouter()
        r.openConversation("c9")
        assertEquals(ShellState(tab = ShellTab.CHAT, openConversation = "c9"), r.state.value)
    }

    @Test fun settingsCanStartAddingAnotherProfile() {
        val r = ShellRouter()
        r.startAddProfile()
        assertTrue(r.state.value.addingProfile)
        r.addProfileFinished()
        assertFalse(r.state.value.addingProfile)
    }

    // SPEC 626: the links Android handles that iOS used to drop on the floor
    @Test fun aCallLinkOpensThatCall() {
        val r = ShellRouter()
        r.onLink("brain://calls/k7")
        assertEquals(MoreSection.CALLS, r.state.value.sub)
        val a = SectionNav.arg.value
        assertEquals(AppSection.CHIAMATE, a?.section)
        assertEquals("k7", a?.callId)
        SectionNav.consumeArg(a!!)
        r.onLink("brain://calls?id=k8")
        assertEquals("k8", SectionNav.arg.value?.callId)
        SectionNav.consumeArg(SectionNav.arg.value!!)
    }

    @Test fun theCallsLinkWithoutAnIdOnlyOpensTheList() {
        SectionNav.arg.value?.let(SectionNav::consumeArg)
        val r = ShellRouter()
        r.onLink("brain://calls")
        assertEquals(MoreSection.CALLS, r.state.value.sub)
        assertNull(SectionNav.arg.value)
        r.onLink("brain://caller?number=%2B33123456789")
        assertEquals(MoreSection.CALLS, r.state.value.sub)
        assertNull(SectionNav.arg.value)
    }

    @Test fun aNotificationLinkFocusesThatNotification() {
        val r = ShellRouter()
        r.onLink("brain://notifications/n42")
        assertEquals(MoreSection.NOTIFICATIONS, r.state.value.sub)
        val a = SectionNav.arg.value
        assertEquals(AppSection.NOTIFICHE, a?.section)
        assertEquals("n42", a?.notificationId)
        SectionNav.consumeArg(a!!)
    }

    @Test fun anApprovalLinkOpensTheNotificationArchive() {
        val r = ShellRouter()
        r.onLink("brain://approvals/ap1")
        assertEquals(ShellTab.MORE, r.state.value.tab)
        assertEquals(MoreSection.NOTIFICATIONS, r.state.value.sub)
    }

    // SPEC 681.10: work links
    private val ws = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val tk = "tk_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val pr = "pr_01HZY3K4M5N6P7Q8R9S0T1V2W5"

    @Test fun aWorkTicketLinkIsAOneShotRequestForTheLens() {
        val r = ShellRouter()
        assertTrue(r.onLink("brain://work/$ws/tickets/$tk"))
        val l = r.state.value.workLink!!
        assertEquals(ws, l.spaceId); assertEquals(tk, l.ticketId); assertNull(l.projectId)
        assertEquals(ShellTab.TODAY, r.state.value.tab)          // the tab does not move: the lens (or Oggi) draws it
        r.workLinkHandled(); assertNull(r.state.value.workLink)
    }

    @Test fun aWorkProjectLinkAndTheSameLinkTwice() {
        val r = ShellRouter()
        r.onLink("brain://work/projects/$pr?space=$ws")
        val a = r.state.value.workLink!!
        assertEquals(pr, a.projectId); assertEquals(ws, a.spaceId)
        r.onLink("brain://work/projects/$pr?space=$ws")
        assertTrue(r.state.value.workLink!!.seq != a.seq)        // twice counts twice
    }

    @Test fun aWorkLinkDoesNotDisturbTheChatRequests() {
        val r = ShellRouter()
        r.onLink("brain://chat/c1"); r.onLink("brain://work/$ws/tickets/$tk")
        assertEquals("c1", r.state.value.openConversation)
        assertEquals(tk, r.state.value.workLink?.ticketId)
    }
}
