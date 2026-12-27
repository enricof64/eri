// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.profileshare

import io.github.enricof64.eri.shared.profile.ProfileInvite
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ProfileShareLaunchTest {
    @Test fun aLaunchThatWorksIsReportedAsStarted() {
        var ran = false
        assertTrue(ProfileShareLaunch.guarded { ran = true })
        assertTrue(ran)
    }

    @Test fun noExceptionEscapesWhateverThePlatformThrows() {
        assertFalse(ProfileShareLaunch.guarded { throw IllegalArgumentException("request code") })
        assertFalse(ProfileShareLaunch.guarded { throw IllegalStateException("not found") })
        assertFalse(ProfileShareLaunch.guarded { throw RuntimeException("permission denied") })
    }

    @Test fun anAnswerIsDeliveredOnceAndAnEmptyOneIsAnAnswerToo() {
        val slot = ProfileAnswerSlot()
        assertNull(slot.consume())
        slot.post(null)
        val refused = slot.consume()
        assertTrue(refused != null && refused.invite == null)
        assertNull(slot.consume())
        val invite = ProfileInvite("https://brain.example.org", "sbmcp_exampleexample", "Nova", shared = true)
        slot.post(invite)
        assertEquals(invite, slot.consume()?.invite)
        assertNull(slot.consume())
    }
}
