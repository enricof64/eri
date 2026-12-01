// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.history.PromoteResponse
import io.github.enricof64.eri.shared.nav.ChatContinuation
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ChatContinuationTest {
    private val calls = mutableListOf<Pair<String, PromoteRequest>>()

    private fun promoting(newId: String?): suspend (String, PromoteRequest) -> PromoteResponse = { cid, req ->
        calls += cid to req
        PromoteResponse(newId?.let { HistoryConversation(id = it) })
    }

    @Test fun theAssistTurnsAreMovedIntoANewChatAndThatOneOpens() = runTest {
        val id = ChatContinuation.resolve("daily1", "a1", "a3", promoting("chat9"))
        assertEquals("chat9", id)
        assertEquals("daily1" to PromoteRequest("a1", "a3"), calls.single())
    }

    @Test fun aSingleTurnIsPromotedWithoutAThroughId() = runTest {
        ChatContinuation.resolve("daily1", "a1", "a1", promoting("chat9"))
        assertEquals(PromoteRequest("a1", null), calls.single().second)
    }

    @Test fun withoutStoredAnswersTheConversationOpensAsItIs() = runTest {
        assertEquals("daily1", ChatContinuation.resolve("daily1", null, null, promoting("chat9")))
        assertEquals("daily1", ChatContinuation.resolve("daily1", "../x", null, promoting("chat9")))
        assertTrue(calls.isEmpty())
    }

    @Test fun aRefusedOrFailedPromoteFallsBackToTheConversation() = runTest {
        val refused: suspend (String, PromoteRequest) -> PromoteResponse = { _, _ ->
            throw BrainApiException(409, "history.cannot_promote", "only quick requests can be promoted")
        }
        assertEquals("chat1", ChatContinuation.resolve("chat1", "a1", null, refused))
        val offline: suspend (String, PromoteRequest) -> PromoteResponse = { _, _ -> throw BrainApiException(0, "network", "down") }
        assertEquals("daily1", ChatContinuation.resolve("daily1", "a1", null, offline))
        // a malformed id from the server is not opened
        assertEquals("daily1", ChatContinuation.resolve("daily1", "a1", null, promoting("bad/id")))
        assertEquals("daily1", ChatContinuation.resolve("daily1", "a1", null, promoting(null)))
    }
}
