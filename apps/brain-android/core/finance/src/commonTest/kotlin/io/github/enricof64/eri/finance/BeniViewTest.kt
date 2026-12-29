// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class BeniViewTest {
    private fun asset(id: String, links: List<String> = emptyList()) = BeniAsset(id = id, name = id, category = "other", links = AssetLinks(liabilities = links))
    private fun debt(id: String, assets: List<String> = emptyList(), ccy: String = "EUR", residual: Double? = 10.0) =
        BeniLiability(id = id, name = id, currency = ccy, principalResidual = residual, assetIds = assets)

    @Test fun aDebtIsLinkedFromEitherSideWithoutRepeats() {
        val debts = listOf(debt("d1", listOf("a1")), debt("d2"), debt("d3", listOf("a1")))
        assertEquals(listOf("d1", "d2", "d3"), BeniView.liabilitiesOf(asset("a1", listOf("d2", "d1")), debts).map { it.id })
        assertEquals(emptyList(), BeniView.liabilitiesOf(asset("a9"), debts))
        val assets = listOf(asset("a1"), asset("a2", listOf("d2")), asset("a3"))
        assertEquals(listOf("a1", "a2"), BeniView.assetsOf(debt("d2", listOf("a1")), assets).map { it.id })
    }

    @Test fun theSourceFamilyNeverExposesAProviderId() {
        assertEquals("provider", BeniView.sourceFamily("provider:acme"))
        assertEquals("import", BeniView.sourceFamily("import:7"))
        assertEquals("manual", BeniView.sourceFamily("manual"))
        assertEquals("other", BeniView.sourceFamily("something-new"))
    }

    @Test fun valuationsAreNewestFirstAndAPendingOneIsFlagged() {
        fun v(d: String, id: Int?, ok: Boolean = true) = AssetValuation(id = id, date = d, amount = 1.0, currency = "EUR", source = "manual", accepted = ok)
        val rows = BeniView.newestFirst(listOf(v("2025-01-01", 1), v("2026-02-01", 2), v("2026-02-01", 3, ok = false)))
        assertEquals(listOf(3, 2, 1), rows.map { it.id })
        assertTrue(BeniView.isPending(rows.first()))
    }

    @Test fun debtsOfDifferentCurrenciesAreNeverAdded() {
        val all = listOf(debt("a", ccy = "EUR", residual = 100.0), debt("b", ccy = "USD", residual = 50.0), debt("c", ccy = "EUR", residual = null))
        assertEquals(100.0, BeniView.owed(all, "EUR"))
        assertEquals(50.0, BeniView.owed(all, "USD"))
    }

    @Test fun myPercentIsTheMeRowOnly() {
        val me = RegisterRow("Me", "me", 25.0)
        val e = BeniEntity(id = "e", name = "e", kind = "company", currency = "EUR", role = "member", holders = listOf(RegisterRow("X", "external", 60.0), me))
        assertEquals(25.0, BeniView.myPercent(e))
        assertNull(BeniView.myPercent(e.copy(holders = emptyList())))
    }

    @Test fun theDemoOpensAnAssetWithItsValuationsAndTheCompaniesRead() = runTest {
        val repo = FinanceDemoSource.repository { 0L }
        val beni = BeniController(repo, this)
        beni.start(); advanceUntilIdle()
        val s = beni.state.value
        val flat = (s.assets as FinanceLoad.Ready).data.assets.first { it.id == "as-flat" }
        val debts = (s.liabilities as FinanceLoad.Ready).data.liabilities
        assertEquals(listOf("li-mortgage"), BeniView.liabilitiesOf(flat, debts).map { it.id })
        assertIs<FinanceLoad.Ready<Entities>>(s.entities)
        assertEquals("equity_stake", (s.assets as FinanceLoad.Ready).data.assets.first { it.stake != null }.category)
        beni.openAsset("as-flat"); advanceUntilIdle()
        assertEquals("as-flat", beni.state.value.openAsset)
        assertEquals(3, (beni.state.value.valuations as FinanceLoad.Ready).data.valuations.size)
        beni.close(); advanceUntilIdle()
        assertNull(beni.state.value.openAsset)
        beni.stop()
    }

    @Test fun theValuationsReadIsAllowedOnlyForAPlainAssetId() {
        assertTrue(FinanceApi.allowed("assets/as-flat/valuations"))
        assertTrue(FinanceApi.allowed("entities"))
        assertTrue(!FinanceApi.allowed("assets/../valuations"))
        assertTrue(!FinanceApi.allowed("assets/as-flat/valuations/refresh"))
    }
}
