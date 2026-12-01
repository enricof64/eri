// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.ChatLink
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ChatLinkTest {
    private val hexId = "0123456789abcdef0123456789abcdef"

    @Test fun serverIdsAreValid() {
        assertTrue(ChatLink.isValidId(hexId))
        assertTrue(ChatLink.isValidId("conv_1-A"))
        assertTrue(ChatLink.isValidId("x".repeat(ChatLink.MAX_ID_LENGTH)))
    }

    @Test fun malformedIdsAreRefused() {
        listOf(
            null, "", " ", "../etc", "a/b", "a%2Fb", "a b", "a?b", "a#b", "a.b", "é",
            "x".repeat(ChatLink.MAX_ID_LENGTH + 1), "abc\n",
        ).forEach { assertFalse(ChatLink.isValidId(it), "accepted: $it") }
    }

    @Test fun buildsTheConversationLinkOnlyForValidIds() {
        assertEquals("brain://chat/$hexId", ChatLink.conversationUri(hexId))
        assertNull(ChatLink.conversationUri("../x"))
        assertNull(ChatLink.conversationUri(null))
    }

    @Test fun roundTrip() {
        assertEquals(hexId, ChatLink.conversationId(ChatLink.conversationUri(hexId)))
    }

    @Test fun parsesIdsFromPathOrQueryAndDropsMalformedOnes() {
        assertEquals("abc", ChatLink.conversationId("brain://chat/abc"))
        assertEquals("abc", ChatLink.conversationId("brain://conversation?id=abc"))
        // percent-decoded before the check: an encoded slash or dot-dot is refused
        assertNull(ChatLink.conversationId("brain://chat/..%2F..%2Fadmin"))
        assertNull(ChatLink.conversationId("brain://chat/%2E%2E"))
        assertNull(ChatLink.conversationId("brain://chat/"))
        assertNull(ChatLink.conversationId("brain://today"))
        assertNull(ChatLink.conversationId("https://chat/abc"))
        assertNull(ChatLink.conversationId(null))
        // a malformed id still opens the chat app, on its list
        assertEquals(BrainRoute.Chat(null), BrainRoute.parse("brain://chat/a%20b"))
        assertEquals(BrainRoute.Chat("abc", null), BrainRoute.parse("brain://chat/abc?task_id=../x"))
    }

    @Test fun downloadPageComesFromTheConfiguredServer() {
        assertEquals("https://assist.example.org/app/eri-chat/", ChatLink.downloadPage("https://assist.example.org"))
        assertEquals("https://assist.example.org/app/eri-chat/", ChatLink.downloadPage(" https://assist.example.org/ "))
        assertEquals("http://192.0.2.10:8790/app/eri-chat/", ChatLink.downloadPage("http://192.0.2.10:8790/?x=1#f"))
        assertEquals("https://example.org/brain/app/eri-chat/", ChatLink.downloadPage("https://example.org/brain/"))
        assertNull(ChatLink.downloadPage(null))
        assertNull(ChatLink.downloadPage(""))
        assertNull(ChatLink.downloadPage("assist.example.org"))
        assertNull(ChatLink.downloadPage("javascript:alert(1)"))
        assertNull(ChatLink.downloadPage("https://"))
    }
}
