// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** Every route of the contract, read through the repository over the demo source: the models parse what the contract says. */
class FinanceDemoRoutesTest {
    private val repo = FinanceDemoSource.repository { 0L }

    private fun <T> ready(r: FinanceLoad<T>): T {
        assertIs<FinanceLoad.Ready<T>>(r)
        assertEquals(null, r.offline)
        return r.data
    }

    @Test fun netWorthHasThreeViewsEachWithItsBasis() = runTest {
        val nw = ready(repo.netWorth("6M"))
        assertEquals(setOf("total", "net", "financial"), nw.totals.map { it.view }.toSet())
        assertEquals(337000.0, nw.total("total")!!.value)
        assertEquals(229000.0, nw.total("net")!!.value)
        assertEquals(20000.0, nw.total("financial")!!.value)
        for (t in nw.totals) {
            assertTrue(t.basis.includes.isNotEmpty() && t.basis.source.isNotBlank() && t.basis.asOf != null)
        }
        assertTrue(nw.components.any { it.manual && it.kind == "asset" })
        assertEquals("EUR", nw.meta.currency)
        assertEquals(6, nw.history.size)
    }

    @Test fun overviewCarriesTheTodayScreen() = runTest {
        val o = ready(repo.overview())
        assertEquals(3, o.netWorth.totals.size)
        assertTrue(o.goals.isNotEmpty() && o.attention.isNotEmpty() && o.movers != null)
        assertEquals("frozen_account", o.attention[1].kind)
    }

    @Test fun investmentAccountKeepsTwrAndMwrApartAndLabelled() = runTest {
        val inv = ready(repo.investment("a-pea", "1Y"))
        assertEquals(0.071, inv.returns.twr)
        assertEquals(0.052, inv.returns.mwrAnnualised)
        assertEquals("time-weighted", inv.returns.twrLabel)
        assertEquals("money-weighted", inv.returns.mwrLabel)
        assertTrue(inv.returns.hasTwr() && inv.returns.hasMwr())
        assertEquals("computed", inv.returns.source)
        assertEquals(2, inv.positions.size)
        assertEquals(2, inv.dividends.size)
    }

    @Test fun lotsAreNotAvailableAndNeverAnEmptyList() = runTest {
        val inv = ready(repo.investment("a-pea"))
        assertTrue(inv.lots.isEmpty())
        assertEquals(Avail.NotAvailable("lots"), inv.lotsAvail())
    }

    @Test fun envelopesAndPerPeriodMoversAreNotAvailable() = runTest {
        val b = ready(repo.budget("2026-12"))
        assertEquals(Avail.NotAvailable("envelopes"), b.envelopesAvail())
        assertEquals(Avail.NotAvailable("movers_period"), ready(repo.movers()).perPeriodAvail())
        assertFalse(b.meta.supports(FinanceCapability.ENVELOPES))
        assertTrue(b.meta.supports(FinanceCapability.BANK_FEED))
    }

    @Test fun bankAccountIsGroupedByDay() = runTest {
        val bank = ready(repo.bank("acc-alice"))
        assertEquals(2, bank.days.size)
        assertEquals(3, bank.days.sumOf { it.items.size })
        assertEquals(2500.0, bank.totalIn)
        assertEquals("income", bank.days[1].items[0].type)
    }

    @Test fun cashflowCategoriesAndSankey() = runTest {
        val cf = ready(repo.cashflow())
        assertEquals(6, cf.months.size)
        assertEquals("2026-12", cf.months.last().month)
        val cats = ready(repo.categories())
        assertEquals(4, cats.categories.size)
        assertNotNull(cats.categories[0].trendOrNull())
        val sk = ready(repo.sankey())
        val out = sk.links.filter { it.source == "hub" }.sumOf { it.value }
        assertEquals(sk.income, out)
        assertTrue(sk.nodes.any { it.kind == "hub" })
    }

    @Test fun recurringAttentionAndGoals() = runTest {
        val rec = ready(repo.recurring())
        assertEquals(3, rec.items.size)
        assertEquals(false, rec.items.last().active)
        assertEquals(3, ready(repo.attention()).cards.size)
        assertEquals(true, ready(repo.goals()).goals.last().achieved)
    }

    @Test fun allocationAndAccounts() = runTest {
        val a = ready(repo.allocation("class"))
        assertEquals(0.85, a.coverageRatio)
        assertTrue(kotlin.math.abs(a.slices.sumOf { it.ratio } - 1.0) < 1e-9)
        val acc = ready(repo.accounts())
        assertEquals(setOf("investment", "bank", "loan"), acc.accounts.map { it.kind }.toSet())
    }

    @Test fun statusListsThePeriodsInOrder() = runTest {
        val s = ready(repo.status())
        assertTrue(s.enabled)
        assertEquals(FINANCE_PERIODS, s.periods)
        assertFalse(s.supports(FinanceCapability.LOTS))
    }

    @Test fun anUnknownDemoRouteIsNotFound() = runTest {
        val r = FinanceDemoSource().runCatching { fetch("budget-x") }
        assertTrue(r.isFailure)
        val e = FinanceDemoSource().runCatching { fetch("accounts/a-pea/investment") }
        assertTrue(e.isSuccess)
    }
}
