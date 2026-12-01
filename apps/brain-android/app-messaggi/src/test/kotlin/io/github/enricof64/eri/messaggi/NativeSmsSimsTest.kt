// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.NativeSmsSims
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** Only the pure matching logic ([NativeSmsSims.italian]) — [NativeSmsSims.active]/[channel]
 * themselves need a real `Context`/`SubscriptionManager` and are not unit-testable here; see the
 * PR report for what was only verified against this pure slice. */
class NativeSmsSimsTest {
    private fun candidate(subId: Int, iso: String?) = NativeSmsSims.Candidate(subId, "Carrier $subId", iso)

    @Test fun picksTheSubscriptionWhoseCountryIsItaly() {
        val candidates = listOf(candidate(1, "fr"), candidate(2, "it"))
        assertEquals(2, NativeSmsSims.italian(candidates)?.subscriptionId)
    }

    @Test fun isCaseInsensitive() {
        val candidates = listOf(candidate(1, "IT"))
        assertEquals(1, NativeSmsSims.italian(candidates)?.subscriptionId)
    }

    @Test fun nullWhenNoActiveSimIsItalian() {
        val candidates = listOf(candidate(1, "fr"), candidate(2, null))
        assertNull(NativeSmsSims.italian(candidates))
    }

    @Test fun nullWhenThereAreNoActiveSims() {
        assertNull(NativeSmsSims.italian(emptyList()))
    }
}
