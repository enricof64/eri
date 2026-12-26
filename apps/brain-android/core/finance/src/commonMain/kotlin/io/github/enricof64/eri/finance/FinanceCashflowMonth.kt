// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// The Allocation of the month (CF8) and the monthly report (CF9) of the cash-flow layer (docs/dev/eri-finance-cashflow.md 12, 17, 19.8, 19.9).
// Both reads are hidden on the server (404 while their part is off) and every figure is a whole number of CENTS. A figure the server cannot give is null, never 0.
// The server's English sentences (`banner.text`, `set_aside_note`) are not modelled on purpose: the screens word everything from the numbers.

// ── CF8: «Ripartizione» ────────────────────────────────────────────────────

@Serializable
data class AllocationRow(
    val id: String = "",
    val name: String = "",
    @SerialName("target_cents") val targetCents: Long = 0,
    @SerialName("spent_cents") val spentCents: Long = 0,
    @SerialName("available_cents") val availableCents: Long = 0,
    /** The median of the last three full months, scaled to the pool; null without a pool. A suggestion: nothing applies it but the person. */
    @SerialName("suggested_cents") val suggestedCents: Long? = null,
)

@Serializable
data class ReducePreviewRow(
    val id: String = "",
    @SerialName("target_cents") val targetCents: Long = 0,
    @SerialName("new_cents") val newCents: Long = 0,
)

/** One of the two choices of the banner: `reduce_proportionally` (with its plan) or `edit_by_hand`. */
@Serializable
data class AllocationChoice(
    val kind: String = "",
    val operation: String = "",
    /** False when even the floors (what is already spent) do not fit: [unfitCents] is what stays above. */
    val fits: Boolean = true,
    @SerialName("unfit_cents") val unfitCents: Long = 0,
    val preview: List<ReducePreviewRow> = emptyList(),
)

@Serializable
data class AllocationBanner(
    @SerialName("over_cents") val overCents: Long = 0,
    val choices: List<AllocationChoice> = emptyList(),
)

@Serializable
data class AllocationSuggestion(val scaled: Boolean = false, @SerialName("total_cents") val totalCents: Long = 0, val applied: Boolean = false)

/** `GET cashflow/allocation`: the spendable month (the pool), the flexible envelopes with their target, the live remainder and, when over, the banner. */
@Serializable
data class MonthAllocation(
    val month: String = "",
    /** Only the current month has a pool and can be edited. */
    val current: Boolean = false,
    @SerialName("pool_cents") val poolCents: Long? = null,
    @SerialName("allocated_cents") val allocatedCents: Long = 0,
    val flexible: List<AllocationRow> = emptyList(),
    @SerialName("remainder_cents") val remainderCents: Long? = null,
    /** A positive remainder: fine, the person may leave it unassigned. */
    @SerialName("unassigned_cents") val unassignedCents: Long? = null,
    @SerialName("over_cents") val overCents: Long = 0,
    val banner: AllocationBanner? = null,
    val suggestion: AllocationSuggestion? = null,
    val estimate: Boolean = true,
    val basis: String = "",
) {
    /** The proportional reduction with its plan, only when the allocation is above the pool and the pool is known. */
    fun reduceChoice(): AllocationChoice? = if (poolCents == null || overCents <= 0) null else banner?.choices?.firstOrNull { it.kind == "reduce_proportionally" }
    fun editable(): Boolean = current
    fun hasSuggestion(): Boolean = poolCents != null && suggestion != null && flexible.any { it.suggestedCents != null }
}

// ── CF9: the monthly report and the best month ─────────────────────────────

@Serializable
data class ReportPart(val id: String = "", val name: String = "", val cents: Long = 0)

@Serializable
data class ReportMonth(
    val month: String = "",
    /** False for the current month and for a month the history does not cover entirely: shown, never the best. */
    val full: Boolean = false,
    val current: Boolean = false,
    @SerialName("in_cents") val inCents: Long = 0,
    @SerialName("bills_cents") val billsCents: Long = 0,
    @SerialName("spending_cents") val spendingCents: Long = 0,
    /** In minus bills minus spending. The set-aside of the reserves is NOT in it. */
    @SerialName("kept_cents") val keptCents: Long = 0,
    /** Bills over income in basis points; null with no income. */
    @SerialName("recurring_share_bp") val recurringShareBp: Int? = null,
    /** A plan, for the current month only. */
    @SerialName("set_aside_cents") val setAsideCents: Long? = null,
    @SerialName("by_envelope") val byEnvelope: List<ReportPart> = emptyList(),
) {
    fun outCents(): Long = billsCents + spendingCents
    fun hasMovements(): Boolean = inCents != 0L || billsCents != 0L || spendingCents != 0L
}

@Serializable
data class ReportBest(val month: String = "", @SerialName("kept_cents") val keptCents: Long = 0)

@Serializable
data class ReportSlice(val id: String = "", val name: String = "", val cents: Long = 0, @SerialName("share_bp") val shareBp: Int? = null) {
    /** The uncategorised part is named by the screen (the server sends a technical id). */
    fun uncategorised(): Boolean = id == UNCATEGORISED

    companion object { const val UNCATEGORISED = "_uncategorised" }
}

@Serializable
data class ReportDonut(@SerialName("total_cents") val totalCents: Long = 0, val parts: List<ReportSlice> = emptyList())

/** `GET cashflow/report?months=`: month by month, the best month and where the money went. */
@Serializable
data class MonthReport(
    @SerialName("as_of") val asOf: String = "",
    val months: List<ReportMonth> = emptyList(),
    @SerialName("best_month") val bestMonth: ReportBest? = null,
    val donut: ReportDonut = ReportDonut(),
    val basis: String = "",
) {
    fun hasData(): Boolean = months.any { it.hasMovements() }
    fun current(): ReportMonth? = months.firstOrNull { it.current }
}

/** The windows of the report the screen offers (the server takes 1 to 24). */
val REPORT_WINDOWS: List<Int> = listOf(6, 12, 24)
