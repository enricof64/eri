// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.share

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull

class SharedTextTest {
    private val inbox = mutableListOf("Buy bread", "Call Alice", "Book Bob's table")

    private fun waiting() = inbox.toList().map { t -> SharedText(t) { inbox.remove(t) } }

    @Test fun eachTextLeavesTheInboxOnlyAfterItWasUsed() = runTest {
        val seenWhileUsed = mutableListOf<List<String>>()
        val last = waiting().consumeEach { t -> seenWhileUsed += inbox.toList(); t.length }
        assertEquals("Book Bob's table".length, last)
        // while a text is being used it is still in the inbox, so a kill at that moment loses nothing
        assertEquals(listOf("Buy bread", "Call Alice", "Book Bob's table"), seenWhileUsed[0])
        assertEquals(listOf("Call Alice", "Book Bob's table"), seenWhileUsed[1])
        assertEquals(listOf("Book Bob's table"), seenWhileUsed[2])
        assertEquals(emptyList(), inbox)
    }

    @Test fun aFailureKeepsThatTextAndTheNextOnesInTheInbox() = runTest {
        var n = 0
        assertFailsWith<IllegalStateException> {
            waiting().consumeEach { if (++n == 2) error("disk full") }
        }
        assertEquals(listOf("Call Alice", "Book Bob's table"), inbox)
    }

    @Test fun nothingWaitingGivesNull() = runTest {
        assertNull(emptyList<SharedText>().consumeEach { it })
    }

    @Test fun theDefaultDoneDoesNothing() = runTest {
        val seen = mutableListOf<String>()
        listOf(SharedText("x")).consumeEach { seen += it }
        assertEquals(listOf("x"), seen)
    }
}
