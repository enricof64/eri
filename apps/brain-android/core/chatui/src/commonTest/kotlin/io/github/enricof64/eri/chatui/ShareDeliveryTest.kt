// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import kotlin.test.Test
import kotlin.test.assertEquals

/** Shares reach the chat in order and never vanish on a failed send. Invented data only. */
class ShareDeliveryTest {
    @Test fun sharesGoInOrderAndTheQueueEmpties() {
        val q = ShareDelivery<String>()
        q.add(listOf("a", "b", "c"))
        val seen = mutableListOf<String>()
        assertEquals(3, q.deliver({ seen += it; true }, { false }, { _, _ -> error("nothing to settle") }))
        assertEquals(listOf("a", "b", "c"), seen)
        assertEquals(0, q.size)
    }

    @Test fun aFailedSendKeepsTheShareForTheComposerAndTheRestWaits() {
        val q = ShareDelivery<String>()
        q.add(listOf("a", "b", "c"))
        val settled = mutableListOf<Pair<String, Boolean>>()
        q.deliver({ it != "b" }, { false }) { s, held -> settled += s to held }
        assertEquals(listOf("b" to false), settled)
        assertEquals(1, q.size, "c waits")
        val seen = mutableListOf<String>()
        q.deliver({ seen += it; true }, { false }, { _, _ -> })
        assertEquals(listOf("c"), seen)
    }

    @Test fun aPaidQuestionHoldsTheShareAndStopsTheQueue() {
        val q = ShareDelivery<String>()
        q.add(listOf("a", "b"))
        val settled = mutableListOf<Pair<String, Boolean>>()
        assertEquals(0, q.deliver({ false }, { true }) { s, held -> settled += s to held })
        assertEquals(listOf("a" to true), settled)
        assertEquals(1, q.size)
    }

    @Test fun addingWhileShareWaitDoesNotDuplicateOrReorder() {
        val q = ShareDelivery<String>()
        q.add(listOf("a"))
        q.deliver({ false }, { true }) { _, _ -> }
        q.add(listOf("b"))
        val seen = mutableListOf<String>()
        q.deliver({ seen += it; true }, { false }, { _, _ -> })
        assertEquals(listOf("b"), seen)
    }
}
