// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.shared.net.Unreachable
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ServerReachabilityTest {
    private var now = 10_000L
    private val r = ServerReachability(backoffMs = 60_000, clock = { now })

    @Test fun noNetworkIsOfflineUntilTheNetworkComesBack() {
        r.onNetwork(false)
        assertFalse(r.online())
        assertEquals(Unreachable.NO_NETWORK, r.unreachable())
        assertFalse(r.onlineFlow.value)
        r.onNetwork(true)
        assertTrue(r.onlineFlow.value)
        assertNull(r.unreachable())
    }

    @Test fun aServerFailureCountsAsOfflineForTheBackOffThenIsRetried() {
        r.markServerFailure()
        assertEquals(Unreachable.SERVER_NOT_RESPONDING, r.unreachable())
        assertFalse(r.onlineFlow.value)
        now += 59_000
        assertFalse(r.online())
        now += 2_000
        assertTrue(r.online())
        r.publish()
        assertTrue(r.onlineFlow.value)
        r.markServerFailure()
        r.markServerOk()
        assertTrue(r.online())
    }
}
