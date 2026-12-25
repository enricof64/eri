// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.ConnectionAction
import io.github.enricof64.eri.finance.ConnectionOutcome
import io.github.enricof64.eri.finance.FinanceLoad
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs

@OptIn(ExperimentalCoroutinesApi::class)
class ConnectionsTextTest {
    @Test fun aTimestampIsShownInUtcAndAMissingOneAsADash() {
        assertEquals("2026-10-12 10:00 UTC", ConnText.stamp("2026-10-12T10:00:00+00:00"))
        assertEquals("2026-10-12", ConnText.stamp("2026-10-12"))
        assertEquals("-", ConnText.stamp(null))
        assertEquals("-", ConnText.stamp(""))
        assertEquals("2026-10-12", ConnText.day("2026-10-12T10:00:00+00:00"))
        assertEquals("-", ConnText.day(null))
        assertEquals("-", ConnText.day("x"))
    }

    @Test fun anUnknownConsentStateReadsAsUnknownNeverAsFine() {
        for (k in listOf("ok", "expiring", "expired")) assertEquals(k, ConnText.consentKind(k))
        assertEquals("unknown", ConnText.consentKind("brand_new"))
        assertEquals("unknown", ConnText.consentKind(""))
    }

    @Test fun theDemoSessionRunsTheWholePage() = runTest {
        val s = FinanceSession.demo(CoroutineScope(SupervisorJob() + StandardTestDispatcher(testScheduler)), nowMs = { 1_000L })
        s.connections.start(); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<*>>(s.connections.state.value.view)
        s.connections.syncNow("demo-1", "Example Bank"); advanceUntilIdle()
        val f = s.connections.state.value.action
        assertIs<ConnectionAction.Finished>(f)
        assertIs<ConnectionOutcome.Done>(f.outcome)
        s.stop()
    }
}
