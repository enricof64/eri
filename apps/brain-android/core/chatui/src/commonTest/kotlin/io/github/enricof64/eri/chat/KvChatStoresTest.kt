// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.OutboxEntry
import io.github.enricof64.eri.chat.data.KvChatPrefsStore
import io.github.enricof64.eri.chat.data.KvOutboxStore
import io.github.enricof64.eri.chat.data.KvReasoningStore
import io.github.enricof64.eri.chat.data.KvSeenStore
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class KvChatStoresTest {
    @Test fun outboxSurvivesANewStoreOverTheSameStorage() {
        val st = InMemoryKeyValueStorage()
        val e = OutboxEntry(turnId = "t1", conversationId = "c1", text = "ciao", reasoningLevel = "high", replyTo = "m9", sentAtMs = 5)
        KvOutboxStore(st, "p1").save(listOf(e))
        assertEquals(listOf(e), KvOutboxStore(st, "p1").load())
        assertTrue(KvOutboxStore(st, "p2").load().isEmpty(), "another profile has its own outbox")
        KvOutboxStore(st, "p1").save(emptyList())
        assertTrue(KvOutboxStore(st, "p1").load().isEmpty())
        assertNull(st.getString("chat-outbox-p1"), "an empty outbox leaves no key")
    }

    @Test fun aDamagedOutboxReadsAsEmpty() {
        val st = InMemoryKeyValueStorage()
        st.putString("chat-outbox-p1", "{not json")
        assertTrue(KvOutboxStore(st, "p1").load().isEmpty())
    }

    @Test fun seenKeepsTheNewestTimeAndTheFirstBaseline() {
        val st = InMemoryKeyValueStorage()
        val a = KvSeenStore(st, "p1") { 100.0 }
        assertEquals(100.0, a.baseline)
        a.markSeen("c1", 50.0)
        a.markSeen("c1", 30.0)
        a.markSeen("c2", 70.0)
        val b = KvSeenStore(st, "p1") { 999.0 }
        assertEquals(100.0, b.baseline, "the baseline is the first time the store was opened")
        assertEquals(mapOf("c1" to 50.0, "c2" to 70.0), b.all())
    }

    @Test fun seenIsBounded() {
        val s = KvSeenStore(InMemoryKeyValueStorage(), "p") { 0.0 }
        for (i in 1..600) s.markSeen("c$i", i.toDouble())
        assertEquals(500, s.all().size)
        assertTrue("c600" in s.all() && "c1" !in s.all())
    }

    @Test fun reasoningIsPerConversation() {
        val st = InMemoryKeyValueStorage()
        val r = KvReasoningStore(st, "p1")
        assertNull(r.get("c1"))
        r.set("c1", true); r.set("c2", false)
        r.setLevel("c1", "high")
        val again = KvReasoningStore(st, "p1")
        assertEquals(true, again.get("c1")); assertEquals(false, again.get("c2"))
        assertEquals("high", again.level("c1")); assertNull(again.level("c2"))
        assertEquals(listOf("high"), again.allLevels())
        assertEquals(false, again.levelMigrated())
        again.setLevelMigrated()
        assertEquals(true, KvReasoningStore(st, "p1").levelMigrated())
    }

    @Test fun showThinkingIsNullUntilChosen() {
        val st = InMemoryKeyValueStorage()
        val p = KvChatPrefsStore(st, "p1")
        assertNull(p.showThinking())
        p.setShowThinking(false)
        assertEquals(false, KvChatPrefsStore(st, "p1").showThinking())
        p.setShowThinking(true)
        assertEquals(true, KvChatPrefsStore(st, "p1").showThinking())
    }
}
