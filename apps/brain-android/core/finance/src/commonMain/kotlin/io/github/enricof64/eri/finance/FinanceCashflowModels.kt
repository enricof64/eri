// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// The cash-flow layer behind the «Budget» tab (docs/dev/eri-finance-cashflow.md, slices CF1-CF6). Every route is hidden on the server
// behind flags and answers 404 when its part is off: the app reads `cashflow/status` first and asks only for what is on.
// UNITS ARE MIXED ON PURPOSE (that is what the server sends): `spendable` and `forecast` are whole CENTS (Long, suffix `Cents`); `reserves`,
// `recurring`, `occurrences`, `roles` and `transfers` are decimal currency units (Double). Never mix them in one expression: the helpers
// at the bottom convert. Unknown fields are ignored (BrainJson); a figure the server cannot give is null, never 0.

/** `GET cashflow/status`: which parts of the layer this person has. A part off means its routes answer 404 (the block is hidden). */
@Serializable
data class CashflowStatus(val capability: String = "", val parts: Map<String, Boolean> = emptyMap()) {
    fun has(part: String): Boolean = parts[part] == true

    companion object {
        const val PLAN = "plan"
        const val FORECAST = "forecast"
        const val RESERVES = "reserves"
        const val ROLES = "roles"
    }
}

// ── the spendable amount (CF5): cents ──────────────────────────────────────

@Serializable
data class SpendPeriod(
    val start: String = "",
    val end: String = "",
    @SerialName("days_total") val daysTotal: Int = 0,
    @SerialName("days_elapsed") val daysElapsed: Int = 0,
    @SerialName("days_left") val daysLeft: Int = 0,
    /** `schedule` for a detected payday; anything else is a fallback or a fixed rule (said in `notes`). */
    val basis: String = "",
)

@Serializable
data class SpendPace(
    @SerialName("median_daily_cents") val medianDailyCents: Long = 0,
    @SerialName("usual_until_payday_cents") val usualUntilPaydayCents: Long = 0,
    @SerialName("left_or_short_cents") val leftOrShortCents: Long = 0,
)

/** «Disponibile fino alla paga»: null as a whole when the personal pool has no balance (`missing` says why): never 0. */
@Serializable
data class UntilPayday(
    @SerialName("safe_to_spend_cents") val safeToSpendCents: Long = 0,
    val shortfall: Boolean = false,
    @SerialName("daily_allowance_cents") val dailyAllowanceCents: Long? = null,
    @SerialName("allowance_remainder_cents") val allowanceRemainderCents: Long = 0,
    /** Share of the pay period already elapsed, in basis points (10000 = all). */
    @SerialName("period_used_bp") val periodUsedBp: Int = 0,
    @SerialName("spend_used_bp") val spendUsedBp: Int? = null,
    val pace: SpendPace? = null,
)

/** `safe = L - R - E - S - G - D - C - P`; [l] is null without a balance. */
@Serializable
data class SpendTerms(
    @SerialName("L") val l: Long? = null,
    @SerialName("R") val r: Long = 0,
    @SerialName("E") val e: Long = 0,
    @SerialName("S") val s: Long = 0,
    @SerialName("G") val g: Long = 0,
    @SerialName("D") val d: Long = 0,
    @SerialName("C") val c: Long = 0,
    @SerialName("P") val p: Long = 0,
) {
    /** The headline recomputed from its terms (null without [l]); the server's figure is what is shown, this is what the tests hold it to. */
    fun safe(): Long? = l?.let { it - r - e - s - g - d - c - p }
}

@Serializable
data class SpendBill(val id: String = "", val label: String = "", val due: String = "", val state: String = "", @SerialName("expected_cents") val expectedCents: Long = 0, val cents: Long = 0, val reserve: Boolean = false)

@Serializable
data class SpendGoal(val id: String = "", val name: String = "", val cents: Long = 0, val kind: String = "")

@Serializable
data class SpendDebt(val id: String = "", val label: String = "", val cents: Long = 0, val due: String? = null)

@Serializable
data class SpendReserveLine(val id: String = "", val label: String = "", val due: String = "", val cents: Long = 0, @SerialName("set_aside_cents") val setAsideCents: Long = 0)

@Serializable
data class SpendBillsLine(val bills: List<SpendBill> = emptyList(), val household: Long = 0, @SerialName("household_basis") val householdBasis: String = "")

@Serializable
data class SpendReservesLine(val reserves: List<SpendReserveLine> = emptyList(), val irregular: Long = 0)

@Serializable
data class SpendLines(
    @SerialName("R") val r: SpendBillsLine = SpendBillsLine(),
    @SerialName("S") val s: SpendReservesLine = SpendReservesLine(),
    @SerialName("G") val g: List<SpendGoal> = emptyList(),
    @SerialName("D") val d: List<SpendDebt> = emptyList(),
)

@Serializable
data class SpendMonthLines(
    @SerialName("income_expected") val incomeExpected: Long = 0,
    @SerialName("activity_sweep") val activitySweep: Long = 0,
    @SerialName("fixed_recurring") val fixedRecurring: Long = 0,
    @SerialName("household_contribution") val householdContribution: Long = 0,
    @SerialName("reserve_set_aside") val reserveSetAside: Long = 0,
    val goals: Long = 0,
    @SerialName("debt_minimums") val debtMinimums: Long = 0,
) {
    /** `income + activity - fixed - household - reserve - goals - debts`: the month's pool (§3.8). */
    fun pool(): Long = incomeExpected + activitySweep - fixedRecurring - householdContribution - reserveSetAside - goals - debtMinimums
}

/** «Spendibile nel mese»: the income plan of the calendar month. Null as a whole when no income schedule is confirmed. */
@Serializable
data class SpendMonth(
    val month: String = "",
    @SerialName("spendable_month_cents") val spendableMonthCents: Long = 0,
    val lines: SpendMonthLines = SpendMonthLines(),
    @SerialName("actual_variable_cents") val actualVariableCents: Long? = null,
    val paydays: Int = 1,
    @SerialName("why_it_differs") val whyItDiffers: String = "",
)

@Serializable
data class Spendable(
    @SerialName("as_of") val asOf: String = "",
    val period: SpendPeriod = SpendPeriod(),
    @SerialName("until_payday") val untilPayday: UntilPayday? = null,
    val terms: SpendTerms = SpendTerms(),
    val lines: SpendLines = SpendLines(),
    @SerialName("set_aside_this_payday_cents") val setAsideThisPaydayCents: Long = 0,
    val month: SpendMonth? = null,
    val notes: List<String> = emptyList(),
    val stale: List<String> = emptyList(),
    /** Why a figure is null (no balance, no income...). */
    val missing: List<String> = emptyList(),
    val estimate: Boolean = true,
)

// ── the cash forecast (CF6): cents ─────────────────────────────────────────

/** One day: [lowCents] = p10, [expectedCents] = p50, [highCents] = p90. With `bands: false` the three are equal. */
@Serializable
data class ForecastPoint(
    val date: String = "",
    @SerialName("low_cents") val lowCents: Long = 0,
    @SerialName("expected_cents") val expectedCents: Long = 0,
    @SerialName("high_cents") val highCents: Long = 0,
)

/** The lowest day keeps the engine's own key names (`p50_cents`, `p10_cents`). */
@Serializable
data class ForecastLowest(
    val date: String = "",
    @SerialName("p50_cents") val p50Cents: Long = 0,
    @SerialName("p10_cents") val p10Cents: Long = 0,
)

@Serializable
data class ForecastBelowBuffer(val date: String = "", @SerialName("probability_bp") val probabilityBp: Int = 0)

/** `level`: `none`, `may_dip` (p10 under the buffer), `below_buffer` (p50 under it) or `below_zero`. The server's [text] is English: screens translate the level. */
@Serializable
data class ForecastWarning(val level: String = "none", val date: String = "", val text: String = "")

@Serializable
data class ForecastPool(
    val id: String = "",
    val kind: String = "",
    val series: List<ForecastPoint> = emptyList(),
    @SerialName("lowest_day") val lowestDay: ForecastLowest? = null,
    @SerialName("first_below_buffer") val firstBelowBuffer: ForecastBelowBuffer? = null,
    val end: ForecastPoint? = null,
    val warning: ForecastWarning = ForecastWarning(),
)

@Serializable
data class CalendarItem(
    val date: String = "",
    val label: String = "",
    /** `income`, `bill` or `transfer`. */
    val kind: String = "",
    val pool: String = "",
    val state: String = "expected",
    @SerialName("expected_cents") val expectedCents: Long = 0,
    @SerialName("low_cents") val lowCents: Long = 0,
    @SerialName("high_cents") val highCents: Long = 0,
    @SerialName("probability_bp") val probabilityBp: Int = 10000,
)

@Serializable
data class CalendarWeek(
    @SerialName("week_start") val weekStart: String = "",
    val items: List<CalendarItem> = emptyList(),
    @SerialName("balance_after_cents") val balanceAfterCents: Long? = null,
)

@Serializable
data class Forecast(
    @SerialName("as_of") val asOf: String = "",
    val engine: String = "",
    /** False: only the deterministic line (the three series are equal): draw one line, never a band. */
    val bands: Boolean = false,
    val estimate: Boolean = true,
    val pools: List<ForecastPool> = emptyList(),
    val calendar: List<CalendarWeek> = emptyList(),
    @SerialName("earmarked_cents") val earmarkedCents: Long = 0,
    val notes: List<String> = emptyList(),
) {
    /** The pool the screen draws: the personal one. */
    val personal: ForecastPool? get() = pools.firstOrNull { it.id == "personal" } ?: pools.firstOrNull()
}

// ── reserves (CF4), recurring candidates (CF2), occurrences (CF3): euros ───

@Serializable
data class ReserveSchedule(val payday: String = "", @SerialName("set_aside") val setAside: Double = 0.0)

@Serializable
data class Reserve(
    val sid: String = "",
    val label: String = "",
    val due: String = "",
    val planned: Double = 0.0,
    val funded: Double = 0.0,
    val need: Double = 0.0,
    @SerialName("set_aside_this_payday") val setAsideThisPayday: Double = 0.0,
    @SerialName("next_payday") val nextPayday: String = "",
    /** «finora»: the stock accrued up to the next payday and not yet funded. */
    @SerialName("earmarked_so_far") val earmarkedSoFar: Double = 0.0,
    @SerialName("per_month") val perMonth: Double = 0.0,
    /** `ahead`, `on_track` or `behind`. */
    val status: String = "",
    @SerialName("runway_periods") val runwayPeriods: Int? = null,
    val schedule: List<ReserveSchedule> = emptyList(),
)

@Serializable
data class ReserveBucket(
    val sid: String = "",
    val label: String = "",
    val annualised: Double = 0.0,
    @SerialName("per_month") val perMonth: Double = 0.0,
    val reserved: Double? = null,
    val reason: String = "",
)

@Serializable
data class ReserveTotals(
    @SerialName("set_aside_this_payday") val setAsideThisPayday: Double = 0.0,
    @SerialName("earmarked_so_far") val earmarkedSoFar: Double = 0.0,
    @SerialName("irregular_per_month") val irregularPerMonth: Double = 0.0,
    @SerialName("irregular_cap") val irregularCap: Double? = null,
    @SerialName("over_cap") val overCap: Boolean = false,
)

@Serializable
data class Reserves(
    @SerialName("as_of") val asOf: String = "",
    val reserves: List<Reserve> = emptyList(),
    val buckets: List<ReserveBucket> = emptyList(),
    val totals: ReserveTotals = ReserveTotals(),
    val paydays: List<String> = emptyList(),
    val estimate: Boolean = true,
)

@Serializable
data class RecurringRange(
    @SerialName("low_cents") val lowCents: Long = 0,
    @SerialName("expected_cents") val expectedCents: Long = 0,
    @SerialName("high_cents") val highCents: Long = 0,
)

/** A detected annual, semiannual or irregular cost: listed, never counted until the person accepts it (`recurring_set`). */
@Serializable
data class RecurringCandidate(
    val sid: String = "",
    val label: String = "",
    val key: String = "",
    /** The name the server shows for the merchant (the person's own name for it when they gave one). */
    val display: String = "",
    val cadence: String = "",
    @SerialName("next_due") val nextDue: String? = null,
    val range: RecurringRange? = null,
    @SerialName("planned_cents") val plannedCents: Long = 0,
    @SerialName("annualised_cents") val annualisedCents: Long = 0,
    @SerialName("yearly_cents") val yearlyCents: Long = 0,
    @SerialName("confidence_bp") val confidenceBp: Int = 0,
    val tier: String = "",
    val state: String = "",
    @SerialName("accept_ready") val acceptReady: Boolean = false,
    val accepted: Boolean = false,
    val reasons: List<String> = emptyList(),
) {
    /** What to call it: the merchant's display name, else a label, else the merchant key; blank only when the server sent none (the screen then says «unnamed cost»). */
    val title: String get() = display.ifBlank { label }.ifBlank { key }
}

@Serializable
data class RegularityStates(val late: Int = 0, val missing: Int = 0)

/** `class`: `stopped`, `new`, `at_risk`, `irregular_timing`, `drifting`, `regular` or `variable_amount`. */
@Serializable
data class RegularityProfile(
    val sid: String = "",
    @SerialName("class") val kind: String = "",
    @SerialName("late_n") val lateN: Int = 0,
    @SerialName("missing_n") val missingN: Int = 0,
    val states: RegularityStates? = null,
)

@Serializable
data class RecurringQueue(
    @SerialName("as_of") val asOf: String = "",
    val candidates: List<RecurringCandidate> = emptyList(),
    val irregular: List<RecurringCandidate> = emptyList(),
    val regularity: List<RegularityProfile> = emptyList(),
) {
    /** How many items fall in each regularity class: the «Regolarità» card. */
    fun regularityCounts(): Map<String, Int> = regularity.groupingBy { it.kind }.eachCount()
}

@Serializable
data class OccurrenceWindow(val from: String = "", val to: String = "")

/** One expected payment. `state`: expected, paid, changed, early, late, missing, duplicate, skipped, manual_paid, suggested, review. */
@Serializable
data class Occurrence(
    val occ: String = "",
    val sid: String = "",
    val label: String = "",
    val due: String = "",
    val window: OccurrenceWindow = OccurrenceWindow(),
    val expected: Double = 0.0,
    val low: Double = 0.0,
    val high: Double = 0.0,
    /** `out` or `in`. */
    val direction: String = "out",
    val state: String = "expected",
    /** The booked movement matched or suggested (needed to confirm or reject a suggestion). */
    val tx: String? = null,
    val delta: Double? = null,
    @SerialName("days_late") val daysLate: Int? = null,
    @SerialName("manual_paid_amount") val manualPaidAmount: Double? = null,
    @SerialName("manual_paid_on") val manualPaidOn: String? = null,
)

@Serializable
data class Occurrences(
    @SerialName("as_of") val asOf: String = "",
    val auto: Boolean = false,
    val occurrences: List<Occurrence> = emptyList(),
    val counts: Map<String, Int> = emptyMap(),
)

// ── account roles and own-transfer pairing (CF1, CF1b) ─────────────────────

/** The roles of the contract, in the server's order. */
val CASHFLOW_ROLES: List<String> = listOf("income", "spending", "shared_household", "side_activity", "savings", "other")

@Serializable
data class AccountRole(
    val account: String = "",
    val name: String = "",
    val role: String = "",
    val roles: List<String> = emptyList(),
    val origin: String = "",
)

@Serializable
data class RoleSuggestion(
    val account: String = "",
    val name: String = "",
    val role: String = "",
    val roles: List<String> = emptyList(),
    /** `high`, `medium` or `low` (the server's own words). */
    val confidence: String = "",
    val reasons: List<String> = emptyList(),
)

@Serializable
data class CashflowRoles(
    @SerialName("as_of") val asOf: String = "",
    val roles: List<AccountRole> = emptyList(),
    val suggestions: List<RoleSuggestion> = emptyList(),
    /** Accounts with no role and no suggestion. */
    val unassigned: List<String> = emptyList(),
)

@Serializable
data class PairOption(val out: String = "", @SerialName("in") val inTx: String = "", val days: Int = 0)

/** A set of candidate movements with no clear pair: every option is listed and none is chosen (the person confirms one). */
@Serializable
data class PairQueueEntry(
    val outs: List<String> = emptyList(),
    val ins: List<String> = emptyList(),
    val amount: Double = 0.0,
    val options: List<PairOption> = emptyList(),
    val truncated: Boolean = false,
)

@Serializable
data class OwnPair(
    val out: String = "",
    @SerialName("in") val inTx: String = "",
    @SerialName("out_name") val outName: String = "",
    @SerialName("in_name") val inName: String = "",
    @SerialName("out_day") val outDay: String = "",
    @SerialName("in_day") val inDay: String = "",
    val amount: Double = 0.0,
    val days: Int = 0,
    /** `pool_flow` or `internal`. */
    @SerialName("class") val kind: String = "internal",
)

@Serializable
data class ConfirmedPair(
    @SerialName("out_tx") val outTx: String = "",
    @SerialName("in_tx") val inTx: String = "",
    @SerialName("out_name") val outName: String = "",
    @SerialName("in_name") val inName: String = "",
    @SerialName("out_day") val outDay: String = "",
    @SerialName("in_day") val inDay: String = "",
    val amount: Double = 0.0,
)

@Serializable
data class CashflowTransfers(
    @SerialName("as_of") val asOf: String = "",
    val pairs: List<OwnPair> = emptyList(),
    val queue: List<PairQueueEntry> = emptyList(),
    val confirmed: List<ConfirmedPair> = emptyList(),
)

// ── the screen's own writes (`plan/prepare` then `plan/write`) ─────────────

/** `POST plan/prepare` answer: what the change would do, with the revision the write must carry. Writes nothing. */
@Serializable
data class PlanPrepared(
    val operation: String = "",
    val args: JsonObject = JsonObject(emptyMap()),
    val rev: JsonElement? = null,
    val preview: String = "",
) {
    /** The revision as the server wants it back: a string for a hash, a number as is. */
    val revText: String get() = (rev as? JsonPrimitive)?.content.orEmpty()
}

@Serializable
data class PlanDone(val ok: Boolean = false, val message: String = "")

/** Why an edit did not go through; none of them is an error to hide behind a spinner. */
sealed interface EditFailure {
    /** 409: the data moved since the preview. Prepare again. */
    data object Stale : EditFailure

    /** 403: this person confirms every plan change from the chat (a phone approval card), not from a screen. */
    data object NeedsCard : EditFailure

    /** 422: the server's own words (they never carry an amount). */
    data class Invalid(val message: String) : EditFailure

    /** 404: the part is off or the item is gone. */
    data object Off : EditFailure

    data class Other(val reason: FinanceReason, val code: String) : EditFailure
}

/** The result of one prepare or write. Nothing is optimistic: the screen changes only when the server says [Ok]. */
sealed interface EditResult<out T> {
    data class Ok<T>(val value: T) : EditResult<T>
    data class Failed(val failure: EditFailure) : EditResult<Nothing>
}

// ── what the screens may show ──────────────────────────────────────────────

fun FinanceStatus.cashflowLayerVisible(): Boolean = supports(FinanceCapability.CASHFLOW)

/** The app may offer edit buttons only when the proxy says its screen writes are on. */
fun FinanceStatus.cashflowEditable(): Boolean = supports(FinanceCapability.APP_WRITES)

/** Cents to the currency unit; the screens format that with FinanceFormat. */
fun Long.centsToUnits(): Double = this / 100.0
