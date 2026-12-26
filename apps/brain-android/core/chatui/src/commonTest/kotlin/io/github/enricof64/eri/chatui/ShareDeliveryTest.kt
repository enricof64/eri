// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Shares reach the chat in order, leave the inbox only when the chat took them, and never wipe an unsent composer. Invented data only. */
class ShareDeliveryTest {
    /** The inbox: oldest first; `done` removes. */
    private class Inbox(vararg items: String) {
        val waiting = ArrayDeque(items.toList())
        val removed = mutableListOf<String>()
        fun delivery() = ShareDelivery<String>({ waiting.firstOrNull() }, { waiting.remove(it); removed += it })
    }

    @Test fun sharesGoInOrderAndLeaveTheInboxOneByOne() {
        val box = Inbox("a", "b", "c")
        val seen = mutableListOf<String>()
        assertEquals(3, box.delivery().pump({ seen += it; true }, { false }, { _, _ -> error("nothing to settle") }))
        assertEquals(listOf("a", "b", "c"), seen)
        assertTrue(box.waiting.isEmpty())
    }

    @Test fun aFailedSendPutsTheShareInTheComposerAndStopsTheQueue() {
        val box = Inbox("a", "b", "c")
        val d = box.delivery()
        val settled = mutableListOf<Pair<String, Boolean>>()
        d.pump({ it != "b" }, { false }) { s, held -> settled += s to held }
        assertEquals(listOf("b" to false), settled)
        assertEquals(listOf("a", "b"), box.removed, "b is in the composer now, so it leaves the inbox")
        assertEquals(listOf("c"), box.waiting.toList(), "c stays in the inbox, not in memory")
        assertTrue(d.blocked)
    }

    @Test fun whileAShareWaitsInTheComposerNothingElseIsOpened() {
        val box = Inbox("a", "b")
        val d = box.delivery()
        d.pump({ false }, { true }) { _, _ -> }
        val opened = mutableListOf<String>()
        assertEquals(0, d.pump({ opened += it; true }, { false }, { _, _ -> }), "a resume while blocked opens nothing")
        assertTrue(opened.isEmpty())
        assertEquals(listOf("b"), box.waiting.toList())
        d.unblock()
        assertEquals(1, d.pump({ opened += it; true }, { false }, { _, _ -> }))
        assertEquals(listOf("b"), opened)
    }

    @Test fun aShareThatNeverArrivedStaysInTheInboxForTheNextLaunch() {
        val box = Inbox("a")
        val d = box.delivery()
        // the app dies inside open(): done() never ran
        runCatching { d.pump({ error("killed") }, { false }, { _, _ -> }) }
        assertEquals(listOf("a"), box.waiting.toList())
        assertTrue(box.removed.isEmpty())
    }
}
