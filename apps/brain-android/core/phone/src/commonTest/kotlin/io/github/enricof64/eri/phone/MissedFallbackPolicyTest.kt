// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.MissedFallbackPolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MissedFallbackPolicyTest {
    @Test fun nothingWhenTelecomAlreadyPosted() = assertNull(MissedFallbackPolicy.plan(true, 3))

    @Test fun logNotWrittenYetStillShowsOneCall() {
        val p = MissedFallbackPolicy.plan(false, 0)!!
        assertEquals(1, p.count); assertTrue(p.single)
    }

    @Test fun severalUnreadHideWhoCalled() {
        val p = MissedFallbackPolicy.plan(false, 3)!!
        assertEquals(3, p.count); assertEquals(false, p.single)
    }
}
