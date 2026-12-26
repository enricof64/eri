// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceSection
import io.github.enricof64.eri.finance.visibleSections
import io.github.enricof64.eri.finance.anyShared
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** The demo session is a real source: every screen of the app reads through its controllers, with no server and no platform code. */
@OptIn(ExperimentalCoroutinesApi::class)
class FinanceSessionTest {
    @Test
    fun demoHomeShowsNetWorthAndAccounts() = runTest {
        val s = FinanceSession.demo(CoroutineScope(SupervisorJob() + StandardTestDispatcher(testScheduler)), nowMs = { 1_000L })
        assertTrue(s.demo)
        s.today.start(); s.portfolio.start()
        advanceUntilIdle()
        val headline = assertNotNull(s.today.state.value.headline)
        assertTrue(headline.value != 0.0)
        val acc = assertIs<FinanceLoad.Ready<*>>(s.portfolio.state.value.accounts)
        assertTrue((acc.data as io.github.enricof64.eri.finance.Accounts).accounts.isNotEmpty())
        s.stop()
    }

    @Test
    fun demoOpensABankAccountWithTransactions() = runTest {
        val s = FinanceSession.demo(CoroutineScope(SupervisorJob() + StandardTestDispatcher(testScheduler)), nowMs = { 1_000L })
        s.portfolio.start(); advanceUntilIdle()
        val bank = (s.portfolio.state.value.accounts as FinanceLoad.Ready).data.accounts.first { it.kind == "bank" }
        s.portfolio.open(bank); advanceUntilIdle()
        val d = assertNotNull(s.portfolio.state.value.detail)
        val b = assertIs<FinanceLoad.Ready<io.github.enricof64.eri.finance.BankAccount>>(d.bank).data
        assertTrue(b.days.sumOf { it.items.size } > 0)
        s.portfolio.close()
        assertEquals(null, s.portfolio.state.value.detail)
        s.stop()
    }

    @Test
    fun familyShowsTotalsOnlyAndNeverAZeroForWhoDidNotShare() = runTest {
        val s = FinanceSession.demo(CoroutineScope(SupervisorJob() + StandardTestDispatcher(testScheduler)), nowMs = { 1_000L })
        assertTrue(FinanceSection.FAMILY in visibleSections(null, demo = true))
        s.household.start(); advanceUntilIdle()
        val h = (s.household.state.value.household as FinanceLoad.Ready).data
        assertTrue(h.anyShared())
        val other = h.members.first { !it.isMe }
        assertFalse(other.shared)
        assertEquals(null, other.net, "a person who did not share has no figure, not 0")
        s.stop()
    }
}
