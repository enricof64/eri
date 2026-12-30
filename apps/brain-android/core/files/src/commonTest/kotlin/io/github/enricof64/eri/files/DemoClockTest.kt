// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertTrue

class DemoClockTest {
    @Test fun deviceDatesFollowTheClockNeverTheFuture() = runTest {
        val now = 1_767_000_000L
        val devices = FakeBackend(clockSec = { now }).devices()
        assertTrue(devices.isNotEmpty())
        devices.forEach { d ->
            assertTrue(d.created <= now, "created in the future: ${d.created}")
            assertTrue((d.lastUsed ?: 0L) <= now, "last used in the future: ${d.lastUsed}")
        }
    }
}
