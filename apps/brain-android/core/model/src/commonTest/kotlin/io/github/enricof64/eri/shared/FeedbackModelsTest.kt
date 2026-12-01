// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatFeedbackResponse
import io.github.enricof64.eri.shared.history.ChatFeedbacks
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «Non va» (SPEC §152): who may report, the note, the server's answer. */
class FeedbackModelsTest {
    @Test
    fun onlyTheOwnerMayReport() {
        assertTrue(ChatFeedbacks.canReport(HistoryConversation(id = "c1", owner = "alice"), "alice"))
        assertFalse(ChatFeedbacks.canReport(HistoryConversation(id = "c1", owner = "home", shared = true), "alice"))
        assertFalse(ChatFeedbacks.canReport(HistoryConversation(id = "c1", readOnly = true), "alice"))
        assertTrue(ChatFeedbacks.canReport(HistoryConversation(id = "c1", spaceId = "ws_x", author = "alice"), "alice"))
        assertFalse(ChatFeedbacks.canReport(HistoryConversation(id = "c1", spaceId = "ws_x", author = "bob"), "alice"))
        assertFalse(ChatFeedbacks.canReport(HistoryConversation(id = "c1", spaceId = "ws_x", author = "alice"), null))
        assertFalse(ChatFeedbacks.canReport(null, "alice"))
    }

    @Test
    fun noteIsOneShortLine() {
        assertEquals("il valore è sbagliato", ChatFeedbacks.note("  il  valore\nè sbagliato "))
        assertEquals(ChatFeedbacks.NOTE_MAX, ChatFeedbacks.note("x".repeat(400)).length)
    }

    @Test
    fun decodesVerdictTicketAndNone() {
        val done = BrainJson.decodeFromString(ChatFeedbackResponse.serializer(), """{"feedback": {"id": "fb_1",
            "status": "done", "note": "n", "verdict": {"what_went_wrong": "W", "cause": "C", "evidence": ["e1"],
            "category": "timeout", "severity": "high", "fix": "F", "confidence": "medium", "model": "m"},
            "ticket": {"key": "ACME-7", "id": "tk_1"}, "created_at": 1.0}}""").feedback!!
        assertFalse(done.pending)
        assertEquals("timeout", done.verdict!!.category)
        assertEquals("ACME-7", done.ticket!!.key)
        val queued = BrainJson.decodeFromString(ChatFeedbackResponse.serializer(), """{"feedback": {"id": "fb_2", "status": "queued"}}""").feedback!!
        assertTrue(queued.pending)
        assertNull(BrainJson.decodeFromString(ChatFeedbackResponse.serializer(), """{"feedback": null}""").feedback)
    }
}
