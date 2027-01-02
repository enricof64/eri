// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The additive reads of the budget slice (docs/dev/eri-finance-app-budget.md): models over the demo bodies, the allowlist, tabs, controllers. */
class FinanceBudgetTest {
    private val repo = FinanceDemoSource.repository { 0L }

    private fun <T> ready(r: FinanceLoad<T>): T { assertIs<FinanceLoad.Ready<T>>(r); return r.data }

    @Test fun theDemoSplitIsConsistent() = runTest {
        val s = ready(repo.householdSplit())
        assertEquals("equal", s.rule.kind)
        assertEquals(5, s.expenses.size)
        // what was paid is what the open expenses add up to, and the nets cancel out
        assertEquals(s.expenses.sumOf { it.amount }, s.balance.members.sumOf { it.paid }, 0.001)
        assertEquals(0.0, s.balance.members.sumOf { it.net!! }, 0.001)
        val t = s.balance.transfers.single()
        assertEquals("Bob", t.fromPerson)
        assertEquals(72.55, t.amount, 0.001)
        assertEquals("groceries", s.spentByBucket().first().first)
        assertTrue(s.balance.members.single { it.isMe }.person == "Alice")
    }

    @Test fun anUnknownIncomeLeavesOwedAndNetNullNeverZero() {
        val body = """{"meta":{"currency":"EUR"},"household_id":"h","rule":{"kind":"income-proportional","agreed":true},
            "balance":{"id":"b","computed":false,"reason":"income_missing","period_start":"2026-12-01","period_end":"2026-12-31",
            "members":[{"person":"A","is_me":true,"paid":10.0},{"person":"B","paid":0.0}],"transfers":[]}}"""
        val s = io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(HouseholdSplit.serializer(), body)
        assertEquals(false, s.balance.computed)
        assertNull(s.balance.members[0].owed)
        assertNull(s.balance.members[0].net)
    }

    @Test fun theDemoAssetsKeepOneTotalPerCurrencyAndAMissingValueIsNull() = runTest {
        val a = ready(repo.assets())
        assertEquals(5, a.assets.size)
        assertEquals(listOf("EUR"), a.totals.map { it.currency })
        assertEquals(a.assets.sumOf { it.value!! }, a.totals.single().value, 0.001)
        assertTrue(a.assets.single { it.id == "as-car" }.stale)
        assertEquals(80000.0, a.assets.first().equity)
        assertEquals(120000.0, ready(repo.liabilities()).liabilities.single().principalResidual)
    }

    @Test fun theDemoEnvelopesParse() = runTest {
        val e = ready(repo.envelopes("2026-12"))
        assertEquals(3, e.envelopes.size)
        assertEquals(87.5, e.envelopes[0].available)
    }

    @Test fun theDemoCashflowSpendingAndHistoryHaveDataForTheCharts() = runTest {
        val cf = ready(repo.cashflow())
        assertEquals(6, cf.months.size)
        assertTrue(cf.months.any { it.savingsRatio != null })
        val cat = ready(repo.categories())
        assertTrue(cat.categories.size >= 3 && cat.categories.all { it.trend.size == 6 || it.trend.isEmpty() })
        assertTrue(ready(repo.overview()).netWorth.history.size >= 2)
    }

    @Test fun theNewPathsAreAllowedAndTheirWritesAreNot() {
        for (ok in listOf("household/split", "assets", "liabilities", "entities", "assets/x/valuations", "envelopes", "subscriptions", "affordability", "rules")) assertTrue(FinanceApi.allowed(ok), ok)
        for (bad in listOf("household/split/settings", "household/common", "household/split/settle", "assets/prepare", "assets/x", "entities/x", "assets/x/valuations/refresh", "rules/1", "rules/prepare", "subscriptions/x", "affordability/x", "merchants/lookup", "native/plan/rule")) assertTrue(!FinanceApi.allowed(bad), bad)
    }

    @Test fun theAssetsSwitchOffIsDisabledNotAnError() = runTest {
        val json = headersOf(HttpHeaders.ContentType, "application/json")
        val api = FinanceApi("https://assist.example", "t", brainHttpClient(MockEngine { respond("""{"error":{"code":"finance.asset_disabled","message":"m"}}""", HttpStatusCode.NotFound, json) }))
        val e = assertFailsWith<FinanceException> { api.fetch("assets") }
        assertEquals(FinanceFailure.DISABLED, e.failure)
    }

    @Test fun tabsFollowTheServersCapabilitiesAndFamilyNeverGetsCashflowOrSpending() {
        fun st(vararg caps: String) = FinanceStatus(enabled = true, capabilities = caps.associateWith { true })
        assertEquals(listOf(FinanceTab.OVERVIEW), visibleTabs(null, FinanceSection.HOME))
        assertEquals(listOf(FinanceTab.OVERVIEW), visibleTabs(st(), FinanceSection.HOME))
        assertEquals(listOf(FinanceTab.OVERVIEW, FinanceTab.CASHFLOW, FinanceTab.SPENDING), visibleTabs(st("bank_feed"), FinanceSection.HOME))
        assertEquals(listOf(FinanceTab.OVERVIEW, FinanceTab.BENI), visibleTabs(st("assets"), FinanceSection.HOME))
        // Investments: only with returns or an allocation from the server, never in the family scope, and before Assets in the order
        assertEquals(listOf(FinanceTab.OVERVIEW, FinanceTab.INVESTMENTS), visibleTabs(st("returns"), FinanceSection.HOME))
        assertEquals(listOf(FinanceTab.OVERVIEW, FinanceTab.INVESTMENTS, FinanceTab.BENI), visibleTabs(st("allocation", "assets"), FinanceSection.HOME))
        assertTrue(FinanceTab.INVESTMENTS !in visibleTabs(st("returns", "allocation", "household"), FinanceSection.FAMILY, demo = true))
        assertEquals(listOf(FinanceTab.TOTALS), visibleTabs(st("bank_feed"), FinanceSection.FAMILY))
        assertEquals(listOf(FinanceTab.TOTALS, FinanceTab.SPLIT), visibleTabs(st("household"), FinanceSection.FAMILY))
        val family = visibleTabs(st("bank_feed", "assets", "household"), FinanceSection.FAMILY, demo = true)
        assertTrue(FinanceTab.CASHFLOW !in family && FinanceTab.SPENDING !in family && FinanceTab.BENI !in family)
        assertTrue(FinanceTab.entries.filter { it.scope == FinanceSection.FAMILY }.none { it == FinanceTab.CASHFLOW || it == FinanceTab.SPENDING })
    }

    @Test fun controllersLoadOnceAndReloadOnRequest() = runTest {
        val split = SplitController(repo, this)
        split.start(); split.start(); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<HouseholdSplit>>(split.state.value.split)
        val beni = BeniController(repo, this)
        beni.start(); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<Assets>>(beni.state.value.assets)
        assertIs<FinanceLoad.Ready<Liabilities>>(beni.state.value.liabilities)
        val env = EnvelopesController(repo, this)
        env.start("2026-12"); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<EnvelopesStatus>>(env.state.value.envelopes)
        val budget = BudgetController(repo, this)
        budget.setTab(BudgetTab.CATEGORIES); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<Categories>>(budget.state.value.categories)
        budget.setMonth("2026-11"); advanceUntilIdle()
        assertEquals("2026-11", budget.state.value.month)
        split.stop(); beni.stop(); env.stop(); budget.stop()
    }
}
