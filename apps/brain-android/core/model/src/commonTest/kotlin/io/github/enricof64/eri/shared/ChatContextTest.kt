// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.CondenseResult
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Context usage and condensation (SPEC §34): the wire shapes the chat reads. */
class ChatContextTest {

    @Test fun doneCarriesTheContext() {
        val done = WsCodec.decodeServer("""{"type":"done","turn_id":"t","context":{"used_tokens":12400,
            "window_tokens":32768,"percent":37.8,"condense_at":0.75,"condensed":false,"model":"eri-tastiera",
            "source":"provider","turns":7,"last_prompt_tokens":13020,"at":1760000000.0}}""") as ServerMessage.Done
        val c = done.context!!
        assertEquals(12400, c.usedTokens)
        assertEquals(32768, c.windowTokens)
        assertEquals(37.8, c.pct)
        assertEquals(0.75, c.condenseAt)
        assertEquals("provider", c.source)
        assertTrue(c.auto)
        // older servers: no context
        assertNull((WsCodec.decodeServer("""{"type":"done","turn_id":"t"}""") as ServerMessage.Done).context)
    }

    @Test fun condensedEventIsKnown() {
        val e = WsCodec.decodeServer("""{"type":"context_condensed","turn_id":"t","conversation_id":"c",
            "dropped_turns":3,"reason":"threshold","summary_chars":900}""")
        e as ServerMessage.ContextCondensed
        assertEquals("t", e.turnId)
        assertEquals("c", e.conversationId)
        assertEquals(3, e.droppedTurns)
    }

    @Test fun conversationPageAndCondenseAnswer() {
        val page = BrainJson.decodeFromString(ConversationPage.serializer(), """{"conversation":{"id":"c"},
            "messages":[],"has_more":false,"context":{"used_tokens":3000,"window_tokens":32768,"percent":9.2,
            "estimated":true,"condensed":true,"condensations":2,"condensed_at":1760000000.0,"auto":false,
            "summary_chars":800,"upto_id":"m-12"}}""")
        val c = page.context!!
        assertTrue(c.estimated)
        assertFalse(c.auto)
        assertEquals(2, c.condensations)
        assertEquals("m-12", c.uptoId)
        assertNull(BrainJson.decodeFromString(ConversationPage.serializer(), """{"conversation":{"id":"c"}}""").context)
        val r = BrainJson.decodeFromString(CondenseResult.serializer(), """{"condensed":true,"dropped_turns":5,
            "kept_turns":4,"summary_chars":1200,"context":{"used_tokens":4000,"window_tokens":32768,"upto_id":"m-9"}}""")
        assertEquals(5, r.droppedTurns)
        assertEquals("m-9", r.context?.uptoId)
    }

    @Test fun percentFromTheNumbersWhenMissing() {
        assertEquals(50.0, ChatContext(usedTokens = 16384, windowTokens = 32768).pct)
        assertNull(ChatContext().pct)
    }
}
