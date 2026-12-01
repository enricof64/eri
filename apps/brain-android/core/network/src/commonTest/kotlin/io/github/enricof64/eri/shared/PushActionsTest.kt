// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.push.PushActions
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class PushActionsTest {
    @Test fun theFirstProfileThatAnswersWins() = runTest {
        val tried = mutableListOf<String>()
        val ok = PushActions.firstSuccess(listOf("a", "b", "c")) { id ->
            tried += id
            if (id == "a") error("404 on another server")
        }
        assertTrue(ok)
        assertEquals(listOf("a", "b"), tried, "stops at the first success, never touches the third server")
    }

    @Test fun allProfilesFailingIsAQuietFalse() = runTest {
        assertFalse(PushActions.firstSuccess(listOf("a", "b")) { error("down") })
        assertFalse(PushActions.firstSuccess(emptyList()) { })
    }

    @Test fun cancellationIsNotSwallowed() = runTest {
        assertFailsWith<CancellationException> { PushActions.firstSuccess(listOf("a")) { throw CancellationException("stop") } }
    }

    @Test fun seenItemsAreGroupedByTheirDeliveryTime() {
        val m = PushActions.parseSeen(listOf("n1@1700000000", "n2@1700000000", "n3@1700000100", "n4", "bad id@5", "../x@7"))
        assertEquals(mapOf<Double?, List<String>>(1700000000.0 to listOf("n1", "n2"), 1700000100.0 to listOf("n3"), null to listOf("n4")), m)
    }
}
