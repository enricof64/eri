// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.VoipApps
import io.github.enricof64.eri.phone.domain.VoipDetect
import io.github.enricof64.eri.phone.domain.VoipPolicy
import io.github.enricof64.eri.phone.domain.VoipPref
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** §189.27: what ERI offers for other apps' VoIP calls (no overlay). Pure. */
class VoipTest {
    private val own = "io.github.enricof64.eri.phone"

    @Test fun ownAndDialersAreNeverOffered() {
        assertTrue(VoipPolicy.ignored(own, own))
        assertTrue(VoipPolicy.ignored("com.samsung.android.dialer", own))
        assertTrue(VoipPolicy.ignored("com.android.phone", own))
        assertFalse(VoipPolicy.ignored("com.microsoft.teams", own))
    }

    @Test fun perAppDecision() {
        // a known app with no choice: ask (the quiet offer)
        assertEquals(VoipPolicy.Action.OFFER, VoipPolicy.onCall("com.whatsapp", own, emptyMap(), shizukuReady = true))
        // an unknown app: nothing unless added
        assertEquals(VoipPolicy.Action.NOTHING, VoipPolicy.onCall("com.random.app", own, emptyMap(), true))
        assertEquals(VoipPolicy.Action.OFFER, VoipPolicy.onCall("com.random.app", own, mapOf("com.random.app" to "ask"), true))
        // never
        assertEquals(VoipPolicy.Action.NOTHING, VoipPolicy.onCall("com.whatsapp", own, mapOf("com.whatsapp" to "never"), true))
        // option A: never records by itself — a stale «always» is read as ask, Shizuku or not
        assertEquals(VoipPolicy.Action.OFFER, VoipPolicy.onCall("com.microsoft.teams", own, mapOf("com.microsoft.teams" to "always"), true))
        assertEquals(VoipPolicy.Action.OFFER, VoipPolicy.onCall("com.microsoft.teams", own, emptyMap(), shizukuReady = false))
        // the system dialer never, whatever is stored
        assertEquals(VoipPolicy.Action.NOTHING, VoipPolicy.onCall("com.android.phone", own, mapOf("com.android.phone" to "ask"), true))
    }

    @Test fun detection() {
        assertTrue(VoipDetect.inCommunication(3))   // MODE_IN_COMMUNICATION
        assertFalse(VoipDetect.inCommunication(2))  // MODE_IN_CALL (cellular, not ours)
        assertEquals("com.whatsapp", VoipDetect.appOf(listOf("com.android.shell", "com.whatsapp"), own))
        assertNull(VoipDetect.appOf(listOf(own, "com.samsung.android.dialer"), own))
        assertEquals("WhatsApp", VoipApps.name("com.whatsapp"))
        assertEquals(VoipPref.ASK, VoipPref.of("nope"))
    }
}
