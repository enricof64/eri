// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Reads the app got after the core v1 set (docs/dev/eri-finance-app-budget.md): shared expenses and the split (SPEC §920), Beni (SPEC §922,
// read only) are in the contract schema (FinanceContractFilesTest checks them); the personal envelopes of the plan (SPEC §943) are not. They live
// here and not in FinanceModels.kt. Unknown fields are ignored (BrainJson); a figure the server cannot give is null, never 0.

// ── shared expenses and the split (SPEC §920) ──────────────────────────────
// What the household sees is what a payer chose to share: day, amount, a bucket of the household's own list and a note. Never a payer's
// own category or merchant: there is no field for them.

@Serializable
data class SplitRule(
    /** `equal`, `income-proportional` or `by-category`. */
    val kind: String,
    /** `weekly`, `monthly` or `quarterly`. */
    val cadence: String = "monthly",
    val buckets: List<String> = emptyList(),
    /** by-category: bucket -> person -> percent. */
    val shares: Map<String, Map<String, Double>> = emptyMap(),
    val agreed: Boolean = false,
    @SerialName("waiting_for") val waitingFor: List<String> = emptyList(),
    @SerialName("proposed_by") val proposedBy: String = "",
    val rev: Int = 0,
    @SerialName("is_default") val isDefault: Boolean = true,
)

/** The proportional rule shows weights, never the incomes they come from. */
@Serializable
data class SplitWeight(val person: String, val percent: Double)

@Serializable
data class SharedExpense(
    val id: Int,
    @SerialName("paid_by") val paidBy: String,
    val day: String,
    val amount: Double,
    val bucket: String,
    val note: String = "",
    val mine: Boolean = false,
)

@Serializable
data class SplitMember(
    val person: String,
    @SerialName("is_me") val isMe: Boolean = false,
    /** Whether an income was declared, never how much. */
    @SerialName("income_declared") val incomeDeclared: Boolean = false,
    val paid: Double,
    /** Null while the rule cannot be applied (an income is missing): "not available", never 0. */
    val owed: Double? = null,
    /** Positive = is owed money, negative = owes. Null with [owed]. */
    val net: Double? = null,
)

@Serializable
data class SplitTransfer(
    @SerialName("from_person") val fromPerson: String,
    @SerialName("to_person") val toPerson: String,
    val amount: Double,
)

@Serializable
data class SplitBalance(
    val id: String,
    val computed: Boolean,
    /** `income_missing` when [computed] is false. */
    val reason: String = "",
    val due: Boolean = false,
    @SerialName("period_start") val periodStart: String,
    @SerialName("period_end") val periodEnd: String,
    val open: Int = 0,
    val members: List<SplitMember> = emptyList(),
    val transfers: List<SplitTransfer> = emptyList(),
)

@Serializable
data class SplitSettlement(
    val id: Int,
    @SerialName("created_by") val createdBy: String,
    val created: String,
    val period: String,
    val count: Int,
    val transfers: List<SplitTransfer> = emptyList(),
    @SerialName("can_reopen") val canReopen: Boolean = false,
)

/** `GET /v1/finance/view/household/split`: ERI records who owes whom; it never moves money. */
@Serializable
data class HouseholdSplit(
    val meta: FinanceMeta,
    @SerialName("household_id") val householdId: String,
    val rule: SplitRule,
    val weights: List<SplitWeight>? = null,
    val expenses: List<SharedExpense> = emptyList(),
    val balance: SplitBalance,
    val settlements: List<SplitSettlement> = emptyList(),
) {
    /** Open shared expenses summed per bucket, largest first (the screen's "by bucket" list). */
    fun spentByBucket(): List<Pair<String, Double>> =
        expenses.groupBy { it.bucket }.map { (b, xs) -> b to xs.sumOf { it.amount } }.sortedByDescending { it.second }
}

// ── Beni: assets and liabilities (SPEC §922, read only) ────────────────────

@Serializable
data class AssetOwner(val person: String, @SerialName("share_percent") val sharePercent: Double)

@Serializable
data class BeniAsset(
    val id: String,
    val name: String,
    val category: String,
    val currency: String = "EUR",
    /** `held`, `sold` or `archived`. */
    val status: String = "held",
    /** The caller's share, in [currency]; null = no valuation yet. */
    val value: Double? = null,
    @SerialName("value_as_of") val valueAsOf: String? = null,
    /** `declared` or `estimate`. */
    @SerialName("value_kind") val valueKind: String? = null,
    val stale: Boolean = false,
    @SerialName("stale_days") val staleDays: Int? = null,
    val owners: List<AssetOwner> = emptyList(),
    @SerialName("my_share_percent") val mySharePercent: Double? = null,
    val debt: Double? = null,
    val equity: Double? = null,
)

/** One per currency: totals of different currencies are never added. */
@Serializable
data class AssetTotal(val currency: String, val value: Double, val count: Int)

@Serializable
data class Assets(
    val meta: FinanceMeta,
    val assets: List<BeniAsset> = emptyList(),
    val totals: List<AssetTotal> = emptyList(),
    val basis: TotalBasis = TotalBasis(),
    /** The sections the server drew (property, investment property, vehicles, valuables, stakes and other); null = an older server, the flat list. */
    val groups: List<AssetGroup>? = null,
)

@Serializable
data class BeniLiability(
    val id: String,
    val name: String,
    val currency: String = "EUR",
    @SerialName("principal_residual") val principalResidual: Double? = null,
    @SerialName("residual_as_of") val residualAsOf: String? = null,
    val stale: Boolean = false,
    @SerialName("next_due") val nextDue: String? = null,
)

@Serializable
data class Liabilities(
    val meta: FinanceMeta,
    val liabilities: List<BeniLiability> = emptyList(),
    val totals: List<AssetTotal> = emptyList(),
    val basis: TotalBasis = TotalBasis(),
)

// ── personal envelopes of the plan (SPEC §943), capability `envelopes` ─────

@Serializable
data class EnvelopeRow(
    val id: String,
    val name: String,
    /** `fixed`, `flexible` or `system`. */
    val kind: String = "flexible",
    val target: Double? = null,
    @SerialName("carried_in") val carriedIn: Double? = null,
    val spent: Double? = null,
    val available: Double? = null,
    /** Share of the limit spent minus share of the month elapsed: positive = ahead of the month. */
    val pace: Double? = null,
    val projected: Double? = null,
    @SerialName("remaining_ratio") val remainingRatio: Double? = null,
)

/** The pool the envelopes are allocated from (cash-flow layer, CF5), in CENTS: always the `spendable_month_cents` of `cashflow/spendable`, never recomputed. */
@Serializable
data class EnvelopeSpendable(
    @SerialName("spendable_month_cents") val spendableMonthCents: Long = 0,
    @SerialName("allocated_flexible_cents") val allocatedFlexibleCents: Long = 0,
    /** Negative when the flexible envelopes add up to more than the pool. */
    @SerialName("remainder_cents") val remainderCents: Long = 0,
    val source: String = "",
    val estimate: Boolean = true,
)

@Serializable
data class EnvelopesStatus(
    val month: String,
    val envelopes: List<EnvelopeRow> = emptyList(),
    val basis: List<String> = emptyList(),
    /** Only for the current month and only with the cash-flow layer on; absent otherwise (the body is unchanged). */
    val spendable: EnvelopeSpendable? = null,
)

// ── repository reads ───────────────────────────────────────────────────────

suspend fun FinanceRepository.householdSplit() = load("household/split", emptyMap(), HouseholdSplit.serializer())
suspend fun FinanceRepository.assets() = load("assets", emptyMap(), Assets.serializer())
suspend fun FinanceRepository.liabilities() = load("liabilities", emptyMap(), Liabilities.serializer())
suspend fun FinanceRepository.envelopes(month: String = "") = load("envelopes", mapOf("month" to month), EnvelopesStatus.serializer())

/** Beni exist only when the server says so (the read is behind a switch): never guessed. */
fun FinanceStatus.assetsVisible(): Boolean = supports("assets")

/** Personal envelopes exist only with the plan's capability. */
fun FinanceStatus.envelopesVisible(): Boolean = supports(FinanceCapability.ENVELOPES)

/** The bank feed is what cash flow and spending are made of. */
fun FinanceStatus.cashflowVisible(): Boolean = supports(FinanceCapability.BANK_FEED)
