// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// The property sheet of the Beni (SPEC §922): the optional market indicator, how a let property is let, its rental analysis, and the one write the app makes
// (a declared value, prepared and then confirmed by the person). Every field is in the contract's schema.json; the server's numbers are drawn, never recomputed.

/** Area x a price per m2 the person typed: an indication beside the declared value, never a valuation and never in a total. */
@Serializable
data class MarketIndicator(
    val amount: Double,
    @SerialName("per_m2") val perM2: Double,
    @SerialName("area_m2") val areaM2: Double,
    val currency: String,
    val source: String? = null,
    @SerialName("as_of") val asOf: String? = null,
    /** (indicator - declared value of the whole asset) / declared value, percent. */
    @SerialName("versus_declared_percent") val versusDeclaredPercent: Double? = null,
)

/** The rental block of a let property. Only the fields the sheet shows; the tenant, a private text, is not modelled. */
@Serializable
data class AssetRental(
    /** `fixed`, `short_term` or `mixed`. */
    val mode: String? = null,
    @SerialName("lease_start") val leaseStart: String? = null,
    @SerialName("lease_end") val leaseEnd: String? = null,
    @SerialName("rent_expected_monthly") val rentExpectedMonthly: Double? = null,
    @SerialName("rent_day") val rentDay: Int? = null,
    @SerialName("income_keywords") val incomeKeywords: List<String> = emptyList(),
)

@Serializable
data class AssetMonth(val month: String, val income: Double, val costs: Double, val net: Double)

/** The rental analysis over confirmed movements only; a figure the server could not compute is null, never 0. */
@Serializable
data class AssetProfitability(
    val meta: FinanceMeta,
    @SerialName("asset_id") val assetId: String,
    @SerialName("date_from") val dateFrom: String,
    @SerialName("date_to") val dateTo: String,
    val currency: String,
    @SerialName("rent_received") val rentReceived: Double? = null,
    @SerialName("costs_by_kind") val costsByKind: Map<String, Double> = emptyMap(),
    val noi: Double? = null,
    @SerialName("gross_yield") val grossYield: Double? = null,
    @SerialName("net_yield") val netYield: Double? = null,
    @SerialName("gross_yield_purchase") val grossYieldPurchase: Double? = null,
    @SerialName("net_yield_purchase") val netYieldPurchase: Double? = null,
    @SerialName("vacancy_months") val vacancyMonths: List<String> = emptyList(),
    @SerialName("n_confirmed") val nConfirmed: Int = 0,
    @SerialName("n_unconfirmed") val nUnconfirmed: Int = 0,
    /** `rent` (fixed lease) and `rent_short` (short-term stays). */
    @SerialName("income_by_kind") val incomeByKind: Map<String, Double> = emptyMap(),
    val monthly: List<AssetMonth> = emptyList(),
    val months: Int? = null,
    @SerialName("months_with_income") val monthsWithIncome: Int? = null,
    /** Interest and principal paid in the period. */
    val financing: Double? = null,
    @SerialName("cash_flow") val cashFlow: Double? = null,
    @SerialName("monthly_avg_noi") val monthlyAvgNoi: Double? = null,
    val basis: TotalBasis = TotalBasis(),
)

/** One line of the acquisition breakdown. `amount` null = known to exist, not priced yet: drawn as «to add», never as 0. */
@Serializable
data class AcquisitionLine(val kind: String, val amount: Double? = null, val date: String? = null, val note: String? = null)

@Serializable
data class AssetAcquisition(
    val price: Double? = null,
    val fees: Double? = null,
    val lines: List<AcquisitionLine> = emptyList(),
    @SerialName("lines_total") val linesTotal: Double? = null,
    val total: Double? = null,
    val complete: Boolean = false,
    /** Kinds of the lines still to price. */
    val missing: List<String> = emptyList(),
)

/** A dated cost or income line the person typed (a running cost, a rent period). Read here, edited on the web page. */
@Serializable
data class AssetLine(
    val id: Int,
    val section: String,
    val kind: String,
    val amount: Double,
    val date: String,
    val until: String? = null,
    val every: String? = null,
    val note: String? = null,
)

@Serializable
data class AssetReturnYear(
    val year: Int,
    val months: Int,
    val partial: Boolean,
    val income: Double? = null,
    @SerialName("operating_costs") val operatingCosts: Double? = null,
    val interest: Double? = null,
    val principal: Double? = null,
    val noi: Double? = null,
    @SerialName("net_after_interest") val netAfterInterest: Double? = null,
    @SerialName("cash_flow") val cashFlow: Double? = null,
    @SerialName("gross_yield") val grossYield: Double? = null,
    @SerialName("net_yield") val netYield: Double? = null,
    val missing: List<String> = emptyList(),
)

/** Cost and return of a property over its whole holding and per year (SPEC 922.13). A figure the server could not compute is null, never 0. */
@Serializable
data class AssetReturn(
    val meta: FinanceMeta,
    @SerialName("asset_id") val assetId: String,
    val currency: String,
    val acquisition: AssetAcquisition,
    val start: String? = null,
    val end: String? = null,
    @SerialName("years_held") val yearsHeld: Double? = null,
    @SerialName("has_loan") val hasLoan: Boolean = false,
    val income: Double? = null,
    @SerialName("income_by_kind") val incomeByKind: Map<String, Double> = emptyMap(),
    @SerialName("operating_costs") val operatingCosts: Double? = null,
    @SerialName("costs_by_kind") val costsByKind: Map<String, Double> = emptyMap(),
    val interest: Double? = null,
    val noi: Double? = null,
    @SerialName("net_after_interest") val netAfterInterest: Double? = null,
    @SerialName("avg_gross_yield") val avgGrossYield: Double? = null,
    @SerialName("avg_net_yield") val avgNetYield: Double? = null,
    @SerialName("avg_net_yield_after_interest") val avgNetYieldAfterInterest: Double? = null,
    @SerialName("cash_invested") val cashInvested: Double? = null,
    @SerialName("cash_on_cash") val cashOnCash: Double? = null,
    @SerialName("cumulative_cash_flow") val cumulativeCashFlow: Double? = null,
    @SerialName("payback_progress") val paybackProgress: Double? = null,
    @SerialName("payback_date") val paybackDate: String? = null,
    @SerialName("payback_years_remaining") val paybackYearsRemaining: Double? = null,
    @SerialName("by_year") val byYear: List<AssetReturnYear> = emptyList(),
    val missing: List<String> = emptyList(),
    val lines: List<AssetLine> = emptyList(),
    @SerialName("monthly_running_cost") val monthlyRunningCost: Double? = null,
    @SerialName("yearly_running_cost") val yearlyRunningCost: Double? = null,
    @SerialName("n_confirmed") val nConfirmed: Int = 0,
    @SerialName("n_lines") val nLines: Int = 0,
    val basis: TotalBasis = TotalBasis(),
)

object BeniSheet {
    /** The costs-and-return section is drawn for every property (a plot or a home too: the cost of getting it is worth knowing). */
    fun hasReturn(a: BeniAsset): Boolean = a.category == "real_estate"

    /** The last [n] years of the table, newest first: few numbers at a time. */
    fun lastYears(r: AssetReturn, n: Int = 3): List<AssetReturnYear> = r.byYear.takeLast(n).reversed()

    /** A let property: its analysis is read, from the start of the lease (else the purchase) to today. */
    fun isLet(a: BeniAsset): Boolean = a.category == "real_estate" && a.subtype == "rental"

    /** The first day of the analysis: the lease start, else the purchase date, else null (the server then takes the start of the year). */
    fun analysisFrom(a: BeniAsset): String? = a.rental?.leaseStart?.takeIf { it.isNotBlank() } ?: a.purchase?.date?.takeIf { it.isNotBlank() }

    /** The last 24 months of the series, oldest first (a long history is read in the table of the web page, not squeezed here). */
    fun lastMonths(p: AssetProfitability, n: Int = 24): List<AssetMonth> = p.monthly.takeLast(n)

    /** What the person typed for a declared value: an amount (`12000`, `12 000,50` and `12,000.50` are not accepted: one separator only), an optional ISO day, an optional note. */
    data class ValueInput(val amountText: String, val dateText: String = "", val noteText: String = "")

    sealed interface ValueCheck {
        data class Ok(val amount: Double, val date: String?, val note: String?) : ValueCheck
        data object BadAmount : ValueCheck
        data object BadDate : ValueCheck
    }

    private val DAY = Regex("^\\d{4}-\\d{2}-\\d{2}$")

    fun check(i: ValueInput): ValueCheck {
        val amount = i.amountText.trim().replace(',', '.').toDoubleOrNull()?.takeIf { it >= 0.0 && it < 1e13 } ?: return ValueCheck.BadAmount
        val d = i.dateText.trim()
        if (d.isNotEmpty()) {
            val m = d.split('-')
            if (!DAY.matches(d) || m[1].toInt() !in 1..12 || m[2].toInt() !in 1..31) return ValueCheck.BadDate
        }
        return ValueCheck.Ok(amount, d.ifEmpty { null }, i.noteText.trim().take(200).ifEmpty { null })
    }

    /** The args of the server's `asset_set_value`: the asset, the amount, and the optional day and note. */
    fun valueArgs(assetId: String, v: ValueCheck.Ok): JsonObject = JsonObject(
        buildMap {
            put("asset", JsonPrimitive(assetId))
            put("amount", JsonPrimitive(v.amount))
            v.date?.let { put("date", JsonPrimitive(it)) }
            v.note?.let { put("note", JsonPrimitive(it)) }
        },
    )
}

/** `GET assets/{id}/profitability[?from=]`; a server without the store (or a property that is not let) answers 404, shown as «not available». */
suspend fun FinanceRepository.assetProfitability(id: String, from: String?): FinanceLoad<AssetProfitability> =
    load("assets/$id/profitability", if (from == null) emptyMap() else mapOf("from" to from), AssetProfitability.serializer())

/** `GET assets/{id}/return`: the whole-holding cost and return; a server without the store answers 404, shown as «not available». */
suspend fun FinanceRepository.assetReturn(id: String): FinanceLoad<AssetReturn> = load("assets/$id/return", emptyMap(), AssetReturn.serializer())

/** What the person confirms: the server's own sentence and the revision the write must carry. */
data class PreparedValue(val prepared: PlanPrepared, val args: JsonObject)

/** Step one of recording a declared value: nothing is written, the server says what would change. */
suspend fun FinanceRepository.prepareAssetValue(assetId: String, v: BeniSheet.ValueCheck.Ok): EditResult<PreparedValue> {
    val args = BeniSheet.valueArgs(assetId, v)
    return try {
        EditResult.Ok(PreparedValue(BrainJson.decodeFromString(PlanPrepared.serializer(), cardSource().assetsCall(false, "asset_set_value", args)), args))
    } catch (e: CancellationException) {
        throw e
    } catch (e: FinanceException) {
        EditResult.Failed(editFailure(e))
    } catch (e: Exception) {
        EditResult.Failed(EditFailure.Other(FinanceReason.DECODE, "decode"))
    }
}

/** Step two, after the person said yes: the write carries the revision of the prepare, so a changed asset is refused (409 = prepare again). */
suspend fun FinanceRepository.writeAssetValue(p: PreparedValue): EditResult<PlanDone> {
    val args = p.prepared.rev?.let { JsonObject(p.args + ("rev" to it)) } ?: p.args
    return try {
        EditResult.Ok(BrainJson.decodeFromString(PlanDone.serializer(), cardSource().assetsCall(true, "asset_set_value", args)))
    } catch (e: CancellationException) {
        throw e
    } catch (e: FinanceException) {
        EditResult.Failed(editFailure(e))
    } catch (e: Exception) {
        EditResult.Failed(EditFailure.Other(FinanceReason.UNREACHABLE, "network"))
    }
}
