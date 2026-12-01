// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Pure decision behind [CallHandoff.eriTelefonoHandlesCalls]: the real
 * `TelecomManager.getDefaultDialerPackage()` call can't be exercised in a
 * plain JVM unit test, so this is what's actually tested — the decision it
 * feeds into.
 */
class CallHandoffTest {
    private val eri = "io.github.enricof64.eri.phone"

    @Test fun eriTelefonoAsDefaultDialerDefersToIt() {
        assertTrue(CallHandoff.callHandoffDecision(eri, eri))
    }

    @Test fun anotherDialerAsDefaultKeepsTheOverlay() {
        assertFalse(CallHandoff.callHandoffDecision("com.samsung.android.dialer", eri))
        assertFalse(CallHandoff.callHandoffDecision("com.google.android.dialer", eri))
    }

    @Test fun unknownDefaultDialerFailsSafeAndKeepsTheOverlay() {
        assertFalse(CallHandoff.callHandoffDecision(null, eri))
    }

    @Test fun debugBuildsCompareTheirOwnSuffixedId() {
        // The debug build's ERI Telefono carries a `.debug` suffix (BuildConfig.PHONE_PACKAGE);
        // the comparison must be exact, not a prefix/contains match.
        assertFalse(CallHandoff.callHandoffDecision(eri, "$eri.debug"))
        assertTrue(CallHandoff.callHandoffDecision("$eri.debug", "$eri.debug"))
    }
}
