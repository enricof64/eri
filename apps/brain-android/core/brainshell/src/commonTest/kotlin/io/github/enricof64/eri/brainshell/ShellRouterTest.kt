package io.github.enricof64.eri.brainshell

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
        r.onLink("brain://profiles"); assertEquals(ShellTab.SETTINGS, r.state.value.tab)
        r.onLink("brain://today"); assertEquals(ShellTab.TODAY, r.state.value.tab)
        r.onLink("brain://checkin/9"); assertEquals(ShellTab.TODAY, r.state.value.tab)
    }

    @Test fun sectionsTheIosAppDoesNotHaveYetLandOnToday() {
        val r = ShellRouter()
        r.select(ShellTab.SETTINGS)
        r.onLink("brain://memories"); assertEquals(ShellTab.TODAY, r.state.value.tab)
        r.select(ShellTab.SETTINGS)
        r.onLink("brain://nothing-we-know"); assertEquals(ShellTab.TODAY, r.state.value.tab)
    }

    @Test fun anInvitationLinkWaitsForTheOnboardingScreen() {
        val r = ShellRouter()
        r.onLink("brain://add-profile?server=https%3A%2F%2Fbrain.example.org&pair=$pair&name=Phone")
        val s = r.state.value
        assertTrue(s.addingProfile)
        assertEquals("https://brain.example.org", s.invite?.server)
        assertEquals(pair, s.invite?.pairingCode)
        r.addProfileFinished()
        assertEquals(ShellState(), r.state.value)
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
}
