// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.profileshare

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ProfileSharePolicyTest {
    private val own = "org.example.brain"
    private val chat = "org.example.brain.chat"

    @Test fun asksTheUserForASameKeyCallerWithAProfile() {
        assertEquals(ShareDecision.AskUser(chat), ProfileSharePolicy.decide(chat, own, sameSignature = true, hasProfile = true))
    }

    @Test fun refusesUnknownCallerEvenWithSameKey() {
        assertEquals(ShareDecision.Refuse(RefuseReason.UNKNOWN_CALLER), ProfileSharePolicy.decide(null, own, true, true))
        assertEquals(ShareDecision.Refuse(RefuseReason.UNKNOWN_CALLER), ProfileSharePolicy.decide(" ", own, true, true))
    }

    @Test fun refusesForeignSignatureBeforeLookingAtTheProfile() {
        assertEquals(ShareDecision.Refuse(RefuseReason.FOREIGN_SIGNATURE), ProfileSharePolicy.decide("com.evil", own, false, true))
        assertEquals(ShareDecision.Refuse(RefuseReason.FOREIGN_SIGNATURE), ProfileSharePolicy.decide("com.evil", own, false, false))
    }

    @Test fun refusesSelfAndMissingProfile() {
        assertEquals(ShareDecision.Refuse(RefuseReason.SELF), ProfileSharePolicy.decide(own, own, true, true))
        assertEquals(ShareDecision.Refuse(RefuseReason.NO_PROFILE), ProfileSharePolicy.decide(chat, own, true, false))
    }

    @Test fun resultRoundTripsThroughInviteValidation() {
        val token = "sbmcp_" + "a".repeat(32)
        val extras = ProfileSharePolicy.resultExtras("https://brain.example.org/", token, "Alice")
        val invite = ProfileSharePolicy.parseResult { extras[it] }
        assertEquals("https://brain.example.org", invite?.server)
        assertEquals(token, invite?.token)
        assertEquals("Alice", invite?.name)
        assertEquals(true, invite?.shared, "a token handed over by ERI Brain is marked shared")
    }

    @Test fun invalidOrMissingResultIsNull() {
        assertNull(ProfileSharePolicy.parseResult { null })
        val bad = ProfileSharePolicy.resultExtras("ftp://brain.example.org", "sbmcp_" + "a".repeat(32), null)
        assertNull(ProfileSharePolicy.parseResult { bad[it] })
        val badToken = ProfileSharePolicy.resultExtras("https://brain.example.org", "not-a-token", null)
        assertNull(ProfileSharePolicy.parseResult { badToken[it] })
    }
}
