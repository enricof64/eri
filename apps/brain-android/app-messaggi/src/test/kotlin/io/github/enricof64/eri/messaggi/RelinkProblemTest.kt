// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.RelinkProblem
import io.github.enricof64.eri.messaggi.ui.relinkProblemFor
import kotlin.test.Test
import kotlin.test.assertEquals

/** The server's stable `relink.*` codes map to a problem, never to any text of the bridge. */
class RelinkProblemTest {
    @Test fun mapsTheStableCodes() {
        assertEquals(RelinkProblem.WrongEmoji, relinkProblemFor("relink.wrong_emoji"))
        assertEquals(RelinkProblem.CookiesMissing, relinkProblemFor("relink.cookies_missing"))
        assertEquals(RelinkProblem.CookiesUnreadable, relinkProblemFor("relink.cookies_unreadable"))
        assertEquals(RelinkProblem.NoDevices, relinkProblemFor("relink.phone_not_found"))
        assertEquals(RelinkProblem.BridgeUnavailable, relinkProblemFor("relink.bridge_error"))
        assertEquals(RelinkProblem.Timeout, relinkProblemFor("relink.cancelled"))
    }

    @Test fun networkFailureWinsAndUnknownCodesAreOther() {
        assertEquals(RelinkProblem.Network, relinkProblemFor("anything", network = true))
        assertEquals(RelinkProblem.Other, relinkProblemFor("http_500"))
        assertEquals(RelinkProblem.Other, relinkProblemFor(null))
    }
}

class RequiredCookiesTest {
    @Test fun needsTheWholeNamesNotSubstrings() {
        val full = "HSID=a; SID=b; OSID=c; SAPISID=d; APISID=e; SSID=f"
        kotlin.test.assertTrue(io.github.enricof64.eri.messaggi.ui.hasRequiredGoogleCookies(full))
        // APISID/__Secure-1PSID/HSID are not SID
        kotlin.test.assertFalse(io.github.enricof64.eri.messaggi.ui.hasRequiredGoogleCookies("HSID=a; APISID=e; __Secure-1PSID=x; OSID=c; SAPISID=d"))
        kotlin.test.assertFalse(io.github.enricof64.eri.messaggi.ui.hasRequiredGoogleCookies("SID=b; SAPISID=d"))
        kotlin.test.assertFalse(io.github.enricof64.eri.messaggi.ui.hasRequiredGoogleCookies(""))
    }
}
