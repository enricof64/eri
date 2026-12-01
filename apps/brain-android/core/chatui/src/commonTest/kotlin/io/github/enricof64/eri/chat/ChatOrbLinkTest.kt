// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.offline.ChatRoute
import io.github.enricof64.eri.chat.ui.ChatOrbLink
import io.github.enricof64.eri.chat.ui.chatOrbLink
import io.github.enricof64.eri.chat.ui.chatOrbMode
import io.github.enricof64.eri.chat.ui.messageOrbLink
import io.github.enricof64.eri.chat.ui.messageOrbMode
import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** ERI Chat shows EriOrb v2's existing «on the phone» cue when the phone's model answers or the server is unreachable. */
class ChatOrbLinkTest {
    private val q = UiMessage("u", Role.USER, "ciao")

    @Test fun serverChatKeepsThePlainOrb() {
        val link = chatOrbLink(ConversationState(messages = listOf(q)), online = true)
        assertEquals(ChatOrbLink.SERVER, link)
        assertFalse(link.onDevice)
    }

    @Test fun phoneModelPickedWhileOnlineIsOnDevice() {
        val link = chatOrbLink(ConversationState(phonePick = true), online = true)
        assertEquals(ChatOrbLink.PHONE, link)
        assertTrue(link.onDevice)
    }

    @Test fun unreachableServerIsOfflineWhateverThePick() {
        assertEquals(ChatOrbLink.OFFLINE, chatOrbLink(ConversationState(), online = false))
        assertEquals(ChatOrbLink.OFFLINE, chatOrbLink(ConversationState(phonePick = true), online = false))
        assertEquals(ChatOrbLink.OFFLINE, chatOrbLink(ConversationState(offlineCopy = true), online = true))
        assertEquals(ChatOrbLink.OFFLINE, chatOrbLink(ConversationState(offlineRoute = ChatRoute.LOCAL), online = true))
        assertTrue(ChatOrbLink.OFFLINE.onDevice)
    }

    @Test fun localThinkingAndStreamingKeepTheirModeAndShowTheLink() {
        val thinking = UiMessage("a", Role.ASSISTANT, "", streaming = true)
        val streaming = UiMessage("a", Role.ASSISTANT, "Il tuo", streaming = true)
        val s1 = ConversationState(messages = listOf(q, thinking), busy = true, phonePick = true)
        val s2 = ConversationState(messages = listOf(q, streaming), busy = true, offlineRoute = ChatRoute.LOCAL)
        assertEquals(OrbMode.THINKING, chatOrbMode(s1))
        assertEquals(OrbMode.SPEAKING, chatOrbMode(s2))
        assertEquals(OrbMode.THINKING, messageOrbMode(thinking))
        assertEquals(OrbMode.SPEAKING, messageOrbMode(streaming))
        assertEquals(ChatOrbLink.PHONE, messageOrbLink(thinking, chatOrbLink(s1, online = true)))
        assertEquals(ChatOrbLink.OFFLINE, messageOrbLink(streaming, chatOrbLink(s2, online = false)))
    }

    @Test fun pastAnswersRememberWhereTheyWereAnswered() {
        val local = UiMessage("a", Role.ASSISTANT, "Dal telefono", offline = true)
        val server = UiMessage("b", Role.ASSISTANT, "Dal server")
        assertEquals(ChatOrbLink.PHONE, messageOrbLink(local, ChatOrbLink.SERVER))
        assertEquals(ChatOrbLink.SERVER, messageOrbLink(server, ChatOrbLink.OFFLINE))
    }
}
