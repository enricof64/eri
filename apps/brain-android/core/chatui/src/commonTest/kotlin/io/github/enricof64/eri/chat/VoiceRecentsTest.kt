// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.history.HistoryFilter
import io.github.enricof64.eri.chat.history.HistoryPaging
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * SPEC §78.4: chats spoken through the assistant pill continue an `app`
 * conversation (category `chat`), so «Voce» lost them. The server now marks
 * them (`voice: true`) and «Voce» asks for `category=voice`.
 */
class VoiceRecentsTest {
    private val spoken = BrainJson.decodeFromString(HistoryConversation.serializer(),
        """{"id":"s","channel":"app","category":"chat","voice":true}""")
    private val typed = HistoryConversation("t", channel = "app", category = "chat")
    private val quick = HistoryConversation("q", channel = "assist", category = "assistant")

    @Test fun voceShowsQuickRequestsAndSpokenChats() {
        val voce = HistoryFilter(category = ChatCategory.ASSISTANT)
        assertEquals(listOf("s", "q"), HistoryPaging.visible(listOf(spoken, typed, quick), voce).map { it.id })
        // «Chat» still has every chat, spoken or typed
        assertEquals(listOf("s", "t"), HistoryPaging.visible(listOf(spoken, typed, quick), HistoryFilter(category = ChatCategory.CHAT)).map { it.id })
    }

    @Test fun voceAsksTheServerForVoice() {
        val q = HistoryFilter(category = ChatCategory.ASSISTANT).toQuery()
        assertTrue(q.voice)
        assertEquals("voice", q.categoryParam())
        val chat = HistoryFilter(category = ChatCategory.CHAT).toQuery()
        assertFalse(chat.voice)
        assertEquals("chat", chat.categoryParam())
    }

    @Test fun markerDecodedAndAbsentOnOldRows() {
        assertTrue(spoken.voice)
        assertFalse(BrainJson.decodeFromString(HistoryConversation.serializer(), """{"id":"x"}""").voice)
    }
}
