// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.ChatCategory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ChatListFilterTest {
    @Test fun allReadsEveryCategory() {
        val q = ChatListFilter.ALL.query(null)
        assertTrue(q.categories.isEmpty())
        assertFalse(q.voice)
        assertEquals("", q.categoryParam())
    }

    @Test fun voiceIsTheAssistantCategoryAndSpokenChats() {
        val q = ChatListFilter.VOICE.query(null)
        assertEquals(setOf(ChatCategory.ASSISTANT), q.categories)
        assertTrue(q.voice)
        assertEquals("voice", q.categoryParam())
    }

    @Test fun chatAndCodeNarrowToTheirCategory() {
        assertEquals("chat", ChatListFilter.CHAT.query(null).categoryParam())
        assertEquals("code", ChatListFilter.CODE.query(null).categoryParam())
        assertFalse(ChatListFilter.CODE.query(null).voice)
    }

    @Test fun searchTextIsTrimmedAndBlankIsNone() {
        assertEquals("tax", ChatListFilter.CHAT.query("  tax ").q)
        assertNull(ChatListFilter.CHAT.query("   ").q)
    }

    @Test fun aBackendWithoutFiltersKeepsTheOldList() = kotlinx.coroutines.test.runTest {
        val plain = FixtureChatBackend(pieceDelayMs = 0)
        assertFalse(plain.supportsFilters)
        assertEquals(plain.conversations().map { it.id }, plain.conversations(ChatListFilter.CODE).map { it.id })
    }

    @Test fun theFixtureFilterRowSeparatesVoiceAndCode() = kotlinx.coroutines.test.runTest {
        val b = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        assertEquals(listOf("fx-code"), b.conversations(ChatListFilter.CODE).map { it.id })
        assertEquals(listOf("fx-voice"), b.conversations(ChatListFilter.VOICE).map { it.id })
        assertTrue(b.conversations(ChatListFilter.ALL).size > b.conversations(ChatListFilter.CHAT).size)
    }

    @Test fun aCodeRowOpensItsSessionNotTheConversation() = kotlinx.coroutines.test.runTest {
        val row = FixtureChatBackend(pieceDelayMs = 0, filters = true).conversations(ChatListFilter.CODE).single()
        assertEquals("fx-code-1", row.code?.sessionId)
        val opened = mutableListOf<String>()
        val c = ChatHost(
            FixtureChatBackend(pieceDelayMs = 0, filters = true), kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.test.UnconfinedTestDispatcher(testScheduler)),
            { io.github.enricof64.eri.shared.model.ClientMessage.Hello(deviceId = "d", appVersion = "1") }, { "e" }, "lost")
        c.codeHook = { opened += it }
        c.openRow(row)
        assertEquals(listOf("fx-code-1"), opened)
        c.codeHook = null
    }
}
