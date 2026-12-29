// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class BeniSheetTest {
    private fun asset(subtype: String? = null, rental: AssetRental? = null, purchase: AssetPurchase? = null, category: String = "real_estate") =
        BeniAsset(id = "a1", name = "Flat", category = category, subtype = subtype, rental = rental, purchase = purchase)

    @Test fun onlyALetPropertyHasAnAnalysis() {
        assertTrue(BeniSheet.isLet(asset("rental")))
        assertTrue(!BeniSheet.isLet(asset("residence_primary")))
        assertTrue(!BeniSheet.isLet(asset("rental", category = "vehicle")))
    }

    @Test fun theAnalysisStartsAtTheLeaseThenThePurchase() {
        assertEquals("2024-04-01", BeniSheet.analysisFrom(asset("rental", AssetRental(leaseStart = "2024-04-01"), AssetPurchase(date = "2024-03-01"))))
        assertEquals("2024-03-01", BeniSheet.analysisFrom(asset("rental", AssetRental(), AssetPurchase(date = "2024-03-01"))))
        assertNull(BeniSheet.analysisFrom(asset("rental")))
    }

    @Test fun whatIsTypedIsCheckedBeforeAnythingIsSent() {
        val ok = assertIs<BeniSheet.ValueCheck.Ok>(BeniSheet.check(BeniSheet.ValueInput("250000,50", "2026-12-01", " visit ")))
        assertEquals(250000.5, ok.amount)
        assertEquals("2026-12-01", ok.date)
        assertEquals("visit", ok.note)
        val bare = assertIs<BeniSheet.ValueCheck.Ok>(BeniSheet.check(BeniSheet.ValueInput("0")))
        assertNull(bare.date); assertNull(bare.note)
        for (bad in listOf("", "abc", "-5", "1e99", "12 000")) assertEquals(BeniSheet.ValueCheck.BadAmount, BeniSheet.check(BeniSheet.ValueInput(bad)), bad)
        for (bad in listOf("2026-13-01", "2026-12-32", "01/12/2026", "2026-1-1")) assertEquals(BeniSheet.ValueCheck.BadDate, BeniSheet.check(BeniSheet.ValueInput("10", bad)), bad)
    }

    @Test fun theArgsAreTheServersSetValueArgs() {
        val args = BeniSheet.valueArgs("a1", BeniSheet.ValueCheck.Ok(250000.0, "2026-12-01", null))
        assertEquals(setOf("asset", "amount", "date"), args.keys)
        assertEquals("a1", (args["asset"] as JsonPrimitive).content)
    }

    @Test fun theLastMonthsKeepTheNewestInOrder() {
        val p = AssetProfitability(meta = FinanceMeta(), assetId = "a", dateFrom = "2024-01-01", dateTo = "2026-12-29", currency = "EUR",
            monthly = (1..30).map { AssetMonth("m$it", 1.0, 0.0, 1.0) })
        assertEquals((7..30).map { "m$it" }, BeniSheet.lastMonths(p).map { it.month })
    }

    @Test fun aDeclaredValueIsPreparedThenWrittenWithTheRevisionAndOnlyThatOperation() = runTest {
        val repo = FinanceRepository(FinanceDemoSource(), owner = "t", cache = MemoryFinanceCache(), nowMs = { 0L })
        val ok = BeniSheet.ValueCheck.Ok(95000.0, null, "visit")
        val prep = assertIs<EditResult.Ok<PreparedValue>>(repo.prepareAssetValue("as-rental", ok))
        assertTrue(prep.value.prepared.preview.isNotBlank())
        assertIs<EditResult.Ok<PlanDone>>(repo.writeAssetValue(prep.value))
        val refused = runCatching { FinanceDemoSource().assetsCall(false, "asset_delete", JsonObject(emptyMap())) }
        assertTrue(refused.exceptionOrNull() is FinanceException)
        assertTrue("asset_set_value" in FinanceApi.ASSET_OPS && FinanceApi.ASSET_OPS.size == 1)
    }

    @Test fun theReturnRouteIsAllowedAndTheDemoShowsAnIncompleteCostWithoutZero() = runTest {
        assertTrue(FinanceApi.allowed("assets/ast_1/return"))
        assertTrue(!FinanceApi.allowed("assets/ast_1/return/x") && !FinanceApi.allowed("assets/../return"))
        val repo = FinanceRepository(FinanceDemoSource(), owner = "t", cache = MemoryFinanceCache(), nowMs = { 0L })
        val r = assertIs<FinanceLoad.Ready<AssetReturn>>(repo.assetReturn("as-rental")).data
        assertEquals(72800.0, r.acquisition.total)
        assertTrue(!r.acquisition.complete && r.acquisition.missing == listOf("furniture"))
        assertEquals(null, r.acquisition.lines.first { it.kind == "furniture" }.amount)       // to add, never 0
        assertEquals(listOf(2026, 2025), BeniSheet.lastYears(r).map { it.year })
        assertEquals(1, BeniSheet.lastYears(r, 1).size)
    }

    @Test fun theProfitabilityRouteIsAllowedAndNothingElseUnderAssets() {
        assertTrue(FinanceApi.allowed("assets/ast_1/profitability"))
        assertTrue(FinanceApi.allowed("assets/ast_1/valuations"))
        assertTrue(!FinanceApi.allowed("assets/ast_1/transactions"))
        assertTrue(!FinanceApi.allowed("assets/../profitability"))
    }

    @Test fun theDemoAnalysisReadsThroughTheRepository() = runTest {
        val repo = FinanceRepository(FinanceDemoSource(), owner = "t", cache = MemoryFinanceCache(), nowMs = { 0L })
        val p = assertIs<FinanceLoad.Ready<AssetProfitability>>(repo.assetProfitability("as-rental", "2024-04-01")).data
        assertEquals(setOf("rent", "rent_short"), p.incomeByKind.keys)
        assertEquals(527.27, p.monthlyAvgNoi)
    }
}
