// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.MessageAiCodec
import io.github.enricof64.eri.messaggi.data.StoredAiResult
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** What «Trascrivi»/«Riassumi» returned survives reopening the chat: the pure encode/decode/cap. */
class MessageAiCodecTest {
    @Test fun roundTrips() {
        val m = mapOf("\$e1" to StoredAiResult("a synthetic transcript", null), "\$e2" to StoredAiResult("t", "s"))
        assertEquals(m, MessageAiCodec.decode(MessageAiCodec.encode(m)))
    }

    @Test fun corruptOrMissingBlobIsEmptyNotACrash() {
        assertEquals(emptyMap(), MessageAiCodec.decode(null))
        assertEquals(emptyMap(), MessageAiCodec.decode("not json {"))
    }

    @Test fun emptyResultsAreDropped() {
        assertEquals(emptyMap(), MessageAiCodec.decode("{\"e1\":{}}"))
    }

    @Test fun putMovesTheEntryLastAndCapsToTheNewest() {
        var m = emptyMap<String, StoredAiResult>()
        for (i in 1..MessageAiCodec.MAX_ENTRIES + 5) m = MessageAiCodec.put(m, "\$e$i", StoredAiResult("t$i"))
        assertEquals(MessageAiCodec.MAX_ENTRIES, m.size)
        assertTrue("\$e1" !in m && "\$e${MessageAiCodec.MAX_ENTRIES + 5}" in m)
        val again = MessageAiCodec.put(m, "\$e10", StoredAiResult("new"))
        assertEquals("\$e10", again.keys.last())
    }
}
