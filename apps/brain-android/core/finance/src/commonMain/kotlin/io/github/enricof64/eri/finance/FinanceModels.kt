// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// The ERI Finance read contract, version 1 (SPEC §900; integrations/portfolio-tracker/contract/finance-read-v1/schema.json), as Kotlin.
// Rules of the contract that the models keep:
//  - amounts are in `meta.currency`; fractions are ratios (0.052 = 5.2 %), never percentages; dates are ISO days (`YYYY-MM-DD`);
//  - every response has `meta`, every total has a `basis` (what it includes, what it leaves out, where from, as of when);
//  - `meta.capabilities` says what the provider can supply: what it cannot is "not available" (see FinanceAvailability.kt), never 0;
//  - labels that are ids (`savings`, `deficit`, ...) are localised by the screen; names of the person's own data are shown as stored.
// Unknown fields are ignored (BrainJson), so an addition inside v1 never breaks an installed app.

@Serializable
data class MetaSource(
    val id: String,
    val label: String,
    /** `provider`, `bank_feed`, `manual` or `computed`. */
    val kind: String,
    @SerialName("as_of") val asOf: String? = null,
)

@Serializable
data class FinanceMeta(
    @SerialName("contract_version") val contractVersion: String = "1",
    val provider: String = "",
    @SerialName("as_of") val asOf: String = "",
    val currency: String = "EUR",
    val sources: List<MetaSource> = emptyList(),
    val warnings: List<String> = emptyList(),
    val assumptions: List<String> = emptyList(),
    val capabilities: Map<String, Boolean> = emptyMap(),
)

/** What a total is made of: shown under every total on every screen. */
@Serializable
data class TotalBasis(
    val includes: List<String> = emptyList(),
    val excludes: List<String> = emptyList(),
    val source: String = "",
    @SerialName("as_of") val asOf: String? = null,
    val note: String = "",
)

// ── net worth ──────────────────────────────────────────────────────────────

@Serializable
data class TotalLine(
    /** `total`, `net` or `financial`. */
    val view: String,
    val value: Double,
    val basis: TotalBasis = TotalBasis(),
)

@Serializable
data class NetWorthComponent(
    val key: String,
    val label: String,
    /** `asset` or `liability`. */
    val kind: String,
    val value: Double,
    val manual: Boolean = false,
)

@Serializable
data class StaleItem(val label: String, val days: Int)

@Serializable
data class HistoryPoint(
    val date: String,
    val net: Double,
    val assets: Double,
    val liabilities: Double,
    val portfolio: Double? = null,
    @SerialName("net_contribution") val netContribution: Double? = null,
)

@Serializable
data class NetWorth(
    val meta: FinanceMeta,
    val period: String,
    val totals: List<TotalLine> = emptyList(),
    val components: List<NetWorthComponent> = emptyList(),
    val stale: List<StaleItem> = emptyList(),
    val history: List<HistoryPoint> = emptyList(),
    @SerialName("change_abs") val changeAbs: Double? = null,
    @SerialName("change_ratio") val changeRatio: Double? = null,
    @SerialName("contributions_in_period") val contributionsInPeriod: Double? = null,
) {
    /** The total of one view (`total`, `net`, `financial`), or null when the provider did not send it. */
    fun total(view: String): TotalLine? = totals.firstOrNull { it.view == view }
}

// ── allocation and accounts ────────────────────────────────────────────────

@Serializable
data class AllocationSlice(val key: String, val label: String, val value: Double, val ratio: Double)

@Serializable
data class Allocation(
    val meta: FinanceMeta,
    val dimension: String,
    val total: Double,
    val slices: List<AllocationSlice> = emptyList(),
    /** Share of the money the slices could be classified for (free data is partial): shown next to the chart. */
    @SerialName("coverage_ratio") val coverageRatio: Double? = null,
    val basis: TotalBasis = TotalBasis(),
)

@Serializable
data class AccountSummary(
    val id: String,
    val name: String,
    /** `investment`, `bank`, `savings`, `loan` or `other`. */
    val kind: String,
    val group: String = "",
    val currency: String = "EUR",
    val value: Double,
    val cash: Double? = null,
    val invested: Double? = null,
    val wrapper: String = "",
    @SerialName("as_of") val asOf: String? = null,
    val active: Boolean = true,
    val institution: String? = null,
    /** Badges: `shared` (joint account), `card`, `rental`. */
    val tags: List<String> = emptyList(),
)

@Serializable
data class Accounts(
    val meta: FinanceMeta,
    val accounts: List<AccountSummary> = emptyList(),
    val basis: TotalBasis = TotalBasis(),
)

// ── investment account ─────────────────────────────────────────────────────

@Serializable
data class Position(
    val symbol: String,
    val name: String = "",
    val quantity: Double,
    val value: Double,
    val cost: Double? = null,
    val gain: Double? = null,
    @SerialName("gain_ratio") val gainRatio: Double? = null,
    val weight: Double = 0.0,
    val currency: String = "",
    @SerialName("as_of") val asOf: String? = null,
)

@Serializable
data class Lot(
    val symbol: String,
    val opened: String,
    val quantity: Double,
    @SerialName("unit_cost") val unitCost: Double,
)

@Serializable
data class Movement(
    val id: String,
    val date: String,
    val type: String,
    val symbol: String = "",
    val quantity: Double? = null,
    val price: Double? = null,
    val amount: Double,
    val fee: Double = 0.0,
    val currency: String = "EUR",
    val note: String = "",
)

@Serializable
data class Dividend(val date: String, val symbol: String, val amount: Double)

/** Two different questions, never merged: TWR is the strategy (flows removed), MWR the investor (timing of the money counts). */
@Serializable
data class Returns(
    val period: String,
    val twr: Double? = null,
    @SerialName("twr_annualised") val twrAnnualised: Double? = null,
    @SerialName("mwr_annualised") val mwrAnnualised: Double? = null,
    @SerialName("twr_label") val twrLabel: String = "time-weighted",
    @SerialName("mwr_label") val mwrLabel: String = "money-weighted",
    /** `provider`, `computed` or `none`. */
    val source: String = "none",
    @SerialName("unrealised_gain") val unrealisedGain: Double? = null,
    @SerialName("realised_gain") val realisedGain: Double? = null,
    val dividends: Double? = null,
    val fees: Double? = null,
    val notes: List<String> = emptyList(),
)

@Serializable
data class InvestmentAccount(
    val meta: FinanceMeta,
    val account: AccountSummary,
    val basis: TotalBasis = TotalBasis(),
    val positions: List<Position> = emptyList(),
    val returns: Returns,
    val lots: List<Lot> = emptyList(),
    val movements: List<Movement> = emptyList(),
    val dividends: List<Dividend> = emptyList(),
)

@Serializable
data class Mover(
    val symbol: String,
    val name: String = "",
    val value: Double,
    @SerialName("change_abs") val changeAbs: Double,
    @SerialName("change_ratio") val changeRatio: Double? = null,
)

@Serializable
data class Movers(
    val meta: FinanceMeta,
    val period: String,
    val best: List<Mover> = emptyList(),
    val worst: List<Mover> = emptyList(),
)

@Serializable
data class Goal(
    val name: String,
    val target: Double,
    val current: Double,
    val progress: Double,
    @SerialName("target_date") val targetDate: String? = null,
    val achieved: Boolean = false,
    @SerialName("on_track") val onTrack: Boolean? = null,
)

@Serializable
data class Goals(val meta: FinanceMeta, val goals: List<Goal> = emptyList())

// ── bank feed: transactions, flows, budget ─────────────────────────────────

@Serializable
data class FinanceTransaction(
    val id: String,
    val date: String,
    val amount: Double,
    val description: String,
    val merchant: String = "",
    val category: String = "",
    /** `income`, `expense`, `transfer` or `investment`. */
    val type: String,
    @SerialName("account_id") val accountId: String,
    @SerialName("account_name") val accountName: String = "",
    val joint: Boolean = false,
)

@Serializable
data class DayGroup(val date: String, val total: Double, val items: List<FinanceTransaction> = emptyList())

@Serializable
data class BankAccount(
    val meta: FinanceMeta,
    @SerialName("account_id") val accountId: String,
    @SerialName("account_name") val accountName: String,
    val balance: Double? = null,
    val basis: TotalBasis = TotalBasis(),
    val days: List<DayGroup> = emptyList(),
    val count: Int = 0,
    val matched: Int = 0,
    @SerialName("total_in") val totalIn: Double = 0.0,
    @SerialName("total_out") val totalOut: Double = 0.0,
    val categories: List<String> = emptyList(),
)

@Serializable
data class MonthFlow(
    /** `YYYY-MM`. */
    val month: String,
    val income: Double,
    val expenses: Double,
    val net: Double,
    val invested: Double,
    @SerialName("savings_ratio") val savingsRatio: Double? = null,
    val count: Int = 0,
)

@Serializable
data class Cashflow(
    val meta: FinanceMeta,
    val start: String,
    val end: String,
    val months: List<MonthFlow> = emptyList(),
    val income: Double,
    val expenses: Double,
    val invested: Double,
    @SerialName("average_income") val averageIncome: Double? = null,
    @SerialName("average_expenses") val averageExpenses: Double? = null,
    val basis: TotalBasis = TotalBasis(),
)

@Serializable
data class CategorySpend(
    val category: String,
    val amount: Double,
    val ratio: Double,
    val previous: Double = 0.0,
    @SerialName("change_ratio") val changeRatio: Double? = null,
    val trend: List<Double> = emptyList(),
)

@Serializable
data class Categories(
    val meta: FinanceMeta,
    val start: String,
    val end: String,
    val total: Double,
    @SerialName("previous_total") val previousTotal: Double,
    val categories: List<CategorySpend> = emptyList(),
    val basis: TotalBasis = TotalBasis(),
)

@Serializable
data class SankeyNode(
    val id: String,
    val label: String,
    /** `income`, `hub`, `expense`, `invested`, `savings` or `deficit`. */
    val kind: String,
)

@Serializable
data class SankeyLink(val source: String, val target: String, val value: Double)

@Serializable
data class Sankey(
    val meta: FinanceMeta,
    val start: String,
    val end: String,
    val nodes: List<SankeyNode> = emptyList(),
    val links: List<SankeyLink> = emptyList(),
    val income: Double,
    val outflow: Double,
    val basis: TotalBasis = TotalBasis(),
)

@Serializable
data class RecurringItem(
    val merchant: String,
    val category: String,
    val cadence: String,
    val amount: Double,
    val fixed: Boolean,
    val yearly: Double,
    val count: Int,
    val last: String,
    val next: String? = null,
    val active: Boolean = true,
    val joint: Boolean = false,
    /** SPEC 1010: with a share, [amount] and [yearly] are YOUR part and these carry the whole payment. */
    @SerialName("total_amount") val totalAmount: Double? = null,
    @SerialName("total_yearly") val totalYearly: Double? = null,
    @SerialName("share_percent") val sharePercent: Double? = null,
) {
    val isShared: Boolean get() = sharePercent != null && sharePercent < 100.0 && totalAmount != null
}

@Serializable
data class Recurring(
    val meta: FinanceMeta,
    val items: List<RecurringItem> = emptyList(),
    @SerialName("yearly_active") val yearlyActive: Double = 0.0,
)

@Serializable
data class Budget(
    val meta: FinanceMeta,
    val month: String,
    @SerialName("money_in") val moneyIn: Double,
    @SerialName("money_out") val moneyOut: Double,
    val recurring: Double = 0.0,
    val savings: Double = 0.0,
    @SerialName("savings_ratio") val savingsRatio: Double? = null,
    /** Envelopes are free-form objects until a provider or the native store defines them (capability `envelopes`). */
    val envelopes: List<JsonObject> = emptyList(),
    val categories: List<CategorySpend> = emptyList(),
    val basis: TotalBasis = TotalBasis(),
)

@Serializable
data class AttentionCard(
    /** `stale_prices`, `frozen_account`, `consent_expiring`, `anomaly`, `missing_price` or `negative_cash`. */
    val kind: String,
    /** `info`, `warn` or `alert`. */
    val severity: String,
    val title: String,
    val detail: String = "",
    @SerialName("account_id") val accountId: String? = null,
    val since: String? = null,
)

@Serializable
data class Attention(val meta: FinanceMeta, val cards: List<AttentionCard> = emptyList())

// ── household (SPEC §917, §923) ────────────────────────────────────────────
// What a household shows is TOTALS, nothing else: there is deliberately no field for another adult's accounts, movements, categories
// or merchants, so no screen can draw them (a test compares these classes with the contract's schema and bans those names).

/** One adult of the household. A figure is `null` (never 0) until THAT person turns sharing on and their figures are read. */
@Serializable
data class HouseholdMember(
    val person: String,
    @SerialName("is_me") val isMe: Boolean = false,
    val shared: Boolean = false,
    val waiting: Boolean = false,
    val total: Double? = null,
    val net: Double? = null,
    val financial: Double? = null,
    @SerialName("as_of") val asOf: String? = null,
    @SerialName("stale_days") val staleDays: Int? = null,
)

/** A joint account, listed once whoever of the holders published it; [counted] only when every holder in the household shares. */
@Serializable
data class HouseholdJoint(
    val id: String,
    val name: String,
    val kind: String,
    val value: Double,
    val holders: List<String> = emptyList(),
    val counted: Boolean,
    val reason: String = "",
)

/** `GET /v1/finance/view/household`: the opt-in sharing switch of the caller, the people, the shared totals and the joint accounts. */
@Serializable
data class Household(
    val meta: FinanceMeta,
    @SerialName("household_id") val householdId: String,
    @SerialName("my_sharing") val mySharing: Boolean,
    val members: List<HouseholdMember> = emptyList(),
    val totals: List<TotalLine> = emptyList(),
    val joint: List<HouseholdJoint> = emptyList(),
) {
    fun total(view: String): TotalLine? = totals.firstOrNull { it.view == view }
}

/** What the Today screen needs in one call (no screen makes ten). */
@Serializable
data class Overview(
    val meta: FinanceMeta,
    @SerialName("net_worth") val netWorth: NetWorth,
    val goals: List<Goal> = emptyList(),
    val attention: List<AttentionCard> = emptyList(),
    val movers: Movers? = null,
)

/** `GET /v1/finance/view/status`: what this person can see, and why not when nothing. */
@Serializable
data class FinanceStatus(
    val enabled: Boolean = false,
    /** What the brain-assist proxy answers (`available`, then `enabled` since the fix): an answer with either says the screens are on. */
    val available: Boolean? = null,
    @SerialName("contract_version") val contractVersion: String = "1",
    val provider: String? = null,
    val capabilities: Map<String, Boolean> = emptyMap(),
    val periods: List<String> = emptyList(),
    /** `nothing_linked` when no Wealthfolio and no bank account is linked. */
    val reason: String? = null,
)

/** The periods of the contract, in the order the chips show them. */
val FINANCE_PERIODS: List<String> = listOf("1D", "7D", "1M", "3M", "6M", "YTD", "1Y", "ALL")
