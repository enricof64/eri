// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.MissedCallsPolicy
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class MissedCallsPolicyTest {
    @Test fun ignoredWithoutTheDialerRole() {
        assertFalse(MissedCallsPolicy.shouldShow(holdsDialerRole = false))
        assertTrue(MissedCallsPolicy.shouldShow(holdsDialerRole = true))
    }

    @Test fun onlySystemPendingIntentsAreFired() {
        assertFalse(MissedCallsPolicy.trustPendingIntent(creatorIsSystemApp = false))
        assertTrue(MissedCallsPolicy.trustPendingIntent(creatorIsSystemApp = true))
    }
}
