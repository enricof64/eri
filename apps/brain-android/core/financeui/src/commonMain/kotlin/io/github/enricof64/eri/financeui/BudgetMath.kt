// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.CashflowEdit
import io.github.enricof64.eri.finance.AllocationRow
import io.github.enricof64.eri.finance.CashflowUi
import io.github.enricof64.eri.finance.MonthAllocation
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.ForecastPoint
import io.github.enricof64.eri.finance.ForecastPool
import io.github.enricof64.eri.finance.Occurrence
import io.github.enricof64.eri.finance.RecurringQueue

/** The arithmetic behind the Budget tab, pure so the tests pin it (no UI types, no logging of amounts). Money here is whole CENTS unless a name says otherwise. */
internal object BudgetMath {
    /** The y range of the forecast chart: from the lowest `low` to the highest `high`, with a margin so the line never touches the frame. */
    data class Scale(val lo: Long, val hi: Long) {
        /** 0 at the bottom, 1 at the top. */
        fun ratio(v: Long): Float = if (hi <= lo) 0.5f else ((v - lo).toDouble() / (hi - lo)).coerceIn(0.0, 1.0).toFloat()
    }

    fun scale(series: List<ForecastPoint>): Scale {
        if (series.isEmpty()) return Scale(0, 1)
        val lo = series.minOf { minOf(it.lowCents, it.expectedCents) }
        val hi = series.maxOf { maxOf(it.highCents, it.expectedCents) }
        val pad = ((hi - lo) * 0.06).toLong().coerceAtLeast(100L)
        return Scale(lo - pad, hi + pad)
    }

    /** Where day [i] of [n] sits across the plot, 0..1. */
    fun xRatio(i: Int, n: Int): Float = if (n <= 1) 0.5f else i.toFloat() / (n - 1)

    /** The rows of the table alternative: the first day, about [maxRows] evenly spaced days, the lowest day and the last one, in date order, once each. */
    fun sampleRows(series: List<ForecastPoint>, lowestDate: String?, maxRows: Int = 12): List<ForecastPoint> {
        if (series.size <= maxRows) return series
        val step = ((series.size - 1) / (maxRows - 1)).coerceAtLeast(1)
        val keep = LinkedHashSet<Int>()
        series.indices.forEach { if (it % step == 0) keep += it }
        keep += series.lastIndex
        lowestDate?.let { d -> series.indexOfFirst { it.date == d }.takeIf { it >= 0 }?.let { keep += it } }
        return keep.sorted().map { series[it] }
    }

    /** What a screen reader hears about the chart, as numbers; the composable puts them into the translated sentence. */
    data class ChartFacts(val from: String, val to: String, val startCents: Long, val endCents: Long, val lowestDate: String, val lowestCents: Long, val worstCents: Long?)

    fun facts(pool: ForecastPool): ChartFacts? {
        val s = pool.series
        if (s.isEmpty()) return null
        val low = pool.lowestDay
        val minPoint = s.minByOrNull { it.expectedCents }!!
        return ChartFacts(
            from = s.first().date, to = s.last().date, startCents = s.first().expectedCents, endCents = s.last().expectedCents,
            lowestDate = low?.date ?: minPoint.date, lowestCents = low?.p50Cents ?: minPoint.expectedCents,
            worstCents = low?.p10Cents?.takeIf { it < (low.p50Cents) },
        )
    }

    /** True when the three series differ somewhere: only then is a band worth drawing (`bands: false` sends them equal). */
    fun hasBand(pool: ForecastPool, bands: Boolean): Boolean = bands && pool.series.any { it.lowCents < it.highCents }

    /** `2026-12-24` → `24 Dec` with the 12 short month names; anything else is returned as it came. */
    fun shortDate(iso: String, months: List<String>): String {
        if (iso.length < 10 || iso[4] != '-' || iso[7] != '-' || months.size != 12) return iso
        val m = iso.substring(5, 7).toIntOrNull() ?: return iso
        val d = iso.substring(8, 10).toIntOrNull() ?: return iso
        if (m !in 1..12) return iso
        return "$d ${months[m - 1]}"
    }

    /** Share of the pay period already elapsed, 0..1, from basis points. */
    fun periodFraction(bp: Int): Float = (bp / 10000f).coerceIn(0f, 1f)

    /** Basis points as a ratio for [ChartMath.percent]. */
    fun bpRatio(bp: Int): Double = bp / 10000.0

    /** The regularity classes folded into the three the screen names: regular (with a loose amount), drifting (with loose timing) and at risk. A stopped or new item is not judged. */
    data class RegularityCounts(val regular: Int, val drifting: Int, val atRisk: Int) {
        val judged: Int get() = regular + drifting + atRisk
    }

    fun regularity(q: RecurringQueue): RegularityCounts {
        val c = q.regularityCounts()
        return RegularityCounts(
            regular = (c["regular"] ?: 0) + (c["variable_amount"] ?: 0),
            drifting = (c["drifting"] ?: 0) + (c["irregular_timing"] ?: 0),
            atRisk = c["at_risk"] ?: 0,
        )
    }

    // ── occurrences: what may be asked of each state ──

    enum class OccAction { MARK_PAID, SKIP, CONFIRM, REJECT, UNDO }

    /** The states that still need a look, or that the person decided and may undo; the rest (paid, early, duplicate, changed) are history. */
    private val OPEN = setOf("expected", "late", "missing", "suggested", "review", "manual_paid", "skipped")

    /** Late and missing first, then by date, and what the person skipped last (it stays so the skip can be undone); at most [limit]. */
    fun upcoming(rows: List<Occurrence>, limit: Int = 8): List<Occurrence> =
        rows.filter { it.state in OPEN }
            .sortedWith(compareBy({ if (it.state == "late" || it.state == "missing") 0 else if (it.state == "skipped") 2 else 1 }, { it.due }))
            .take(limit)

    /** A bill can be marked paid or skipped; a suggested movement confirmed or refused; a decision undone. Income is only skipped. */
    fun actions(o: Occurrence): List<OccAction> = when (o.state) {
        "expected", "late", "missing" -> if (o.direction == "in") listOf(OccAction.SKIP) else listOf(OccAction.MARK_PAID, OccAction.SKIP)
        "suggested", "review" -> if (o.tx != null) listOf(OccAction.CONFIRM, OccAction.REJECT) else listOf(OccAction.SKIP)
        "manual_paid", "skipped" -> listOf(OccAction.UNDO)
        else -> emptyList()
    }

    fun edit(o: Occurrence, a: OccAction): CashflowEdit = CashflowEdit.OccurrenceSet(
        sid = o.sid, due = o.due,
        action = when (a) { OccAction.MARK_PAID -> "mark_paid"; OccAction.SKIP -> "skip"; OccAction.CONFIRM -> "confirm"; OccAction.REJECT -> "reject"; OccAction.UNDO -> "undo" },
        tx = if (a == OccAction.CONFIRM || a == OccAction.REJECT) o.tx else null,
    )

    /** The roles an account can choose from, after toggling [role]: a set with no repeats, in the server's order, never empty. */
    fun toggleRole(current: List<String>, role: String, order: List<String>): List<String> {
        val next = if (role in current) current - role else current + role
        return if (next.isEmpty()) current else next.sortedBy { order.indexOf(it) }
    }

    /**
     * A typed amount (`12`, `12,5`, `12.50`, with a thousands space) as whole cents; null when it is not a plain non-negative amount of at most two decimals.
     * Cents go out as an integer, never as a decimal (the server refuses `100.0`).
     */
    fun parseCents(text: String): Long? {
        val t = text.trim().replace(" ", "").replace(',', '.')
        if (t.isEmpty() || t.count { it == '.' } > 1) return null
        val whole = t.substringBefore('.')
        val frac = if ('.' in t) t.substringAfter('.') else ""
        if (whole.isEmpty() && frac.isEmpty()) return null
        if (!whole.all { it.isDigit() } || !frac.all { it.isDigit() } || frac.length > 2 || whole.length > 9) return null
        return (whole.ifEmpty { "0" }.toLong() * 100) + frac.padEnd(2, '0').ifEmpty { "0" }.toLong()
    }

    // ── CF8: the Allocation editor ──

    /** What the form says right now: the sum of the typed targets, what remains of the pool and how far above it the sum is. A blank or invalid field counts as the current target. */
    data class AllocLive(val allocatedCents: Long, val remainderCents: Long, val overCents: Long)

    /**
     * The targets to send for the typed values (`id -> text`): only the envelopes whose typed amount is valid AND differs from the current target; a blank field means unchanged.
     * Null when a typed value is not an amount (negative, text, more than two decimals): nothing is sent then.
     */
    fun allocationTargets(rows: List<AllocationRow>, typed: Map<String, String>): List<Pair<String, Long>>? {
        val out = ArrayList<Pair<String, Long>>()
        for (r in rows) {
            val t = typed[r.id].orEmpty().trim()
            if (t.isEmpty()) continue
            val c = parseCents(t) ?: return null
            if (c != r.targetCents) out += r.id to c
        }
        return out
    }

    fun allocationLive(a: MonthAllocation, typed: Map<String, String>): AllocLive? {
        val pool = a.poolCents ?: return null
        val sum = a.flexible.sumOf { r -> typed[r.id].orEmpty().trim().takeIf { it.isNotEmpty() }?.let(::parseCents) ?: r.targetCents }
        return AllocLive(sum, pool - sum, maxOf(0L, sum - pool))
    }

    /** Whole cents as the text of a field: 12050 is `120.50`, 12000 is `120`. */
    fun centsText(c: Long): String = if (c % 100L == 0L) (c / 100).toString() else "${c / 100}.${(c % 100).toString().padStart(2, '0')}"

    /** The suggested split as field texts. It only fills the form: nothing is saved until the person reviews and confirms. */
    fun suggestedFill(a: MonthAllocation): Map<String, String> = if (!a.hasSuggestion()) emptyMap() else a.flexible.mapNotNull { r -> r.suggestedCents?.let { r.id to centsText(it) } }.toMap()

    // ── CF9: the report ──

    /** «May 26» from `2026-05`; the input unchanged when it is not a month. */
    fun reportMonthLabel(month: String, months: List<String>): String {
        if (month.length != 7 || month[4] != '-' || months.size != 12) return month
        val m = month.substring(5, 7).toIntOrNull() ?: return month
        if (m !in 1..12) return month
        return months[m - 1] + " " + month.substring(2, 4)
    }

    /** What went out (bills and spending) as a share of what came in, 0..1 for the bar; null with no income. */
    fun outShare(inCents: Long, outCents: Long): Float? = if (inCents <= 0) null else (outCents.toFloat() / inCents).coerceIn(0f, 1f)

    // ── what an edit says, in the person's language ──

    /** [kind] names the headline string (`bg_h_<kind>`); [subject] is the account, bill, cost or goal it is about; [amountCents] and [roles] fill the sentence when there is one. */
    data class EditSummary(val kind: String, val subject: String, val amountCents: Long? = null, val roles: List<String> = emptyList())

    fun describe(edit: CashflowEdit, ui: CashflowUi): EditSummary {
        val roles = (ui.roles as? FinanceLoad.Ready)?.data
        val accounts = (ui.accounts as? FinanceLoad.Ready)?.data?.accounts.orEmpty()
        fun account(id: String): String =
            roles?.roles?.firstOrNull { it.account == id }?.name?.takeIf { it.isNotBlank() }
                ?: roles?.suggestions?.firstOrNull { it.account == id }?.name?.takeIf { it.isNotBlank() }
                ?: accounts.firstOrNull { it.id == id }?.name ?: id
        val queue = (ui.recurring as? FinanceLoad.Ready)?.data
        val reserves = (ui.reserves as? FinanceLoad.Ready)?.data
        fun cost(sid: String): String =
            (queue?.let { it.candidates + it.irregular })?.firstOrNull { it.sid == sid }?.title?.takeIf { it.isNotBlank() }
                ?: reserves?.reserves?.firstOrNull { it.sid == sid }?.label ?: reserves?.buckets?.firstOrNull { it.sid == sid }?.label ?: ""
        val spend = (ui.spendable as? FinanceLoad.Ready)?.data
        return when (edit) {
            is CashflowEdit.RoleSet -> EditSummary("role_set", account(edit.account), roles = edit.roles)
            is CashflowEdit.RoleClear -> EditSummary("role_clear", account(edit.account))
            is CashflowEdit.PairConfirm -> EditSummary("pair_confirm", "")
            is CashflowEdit.PairClear -> EditSummary("pair_clear", "")
            is CashflowEdit.OccurrenceSet -> {
                val o = (ui.occurrences as? FinanceLoad.Ready)?.data?.occurrences?.firstOrNull { it.sid == edit.sid && it.due == edit.due }
                EditSummary("occ_" + edit.action, o?.label.orEmpty(), o?.let { kotlin.math.round(it.expected * 100).toLong() })
            }
            is CashflowEdit.RecurringSet -> EditSummary("rec_" + edit.action, cost(edit.sid))
            is CashflowEdit.ReserveSet -> EditSummary("reserve_" + edit.action, cost(edit.sid))
            is CashflowEdit.EarmarkSet -> EditSummary(if (edit.amountCents == 0L) "earmark_clear" else "earmark_set", cost(edit.sid), edit.amountCents)
            is CashflowEdit.GoalContributionSet -> EditSummary(if (edit.amountCents == 0L) "goal_clear" else "goal_set", spend?.lines?.g?.firstOrNull { it.id == edit.goal }?.name.orEmpty(), edit.amountCents)
            is CashflowEdit.AllocationSet -> {
                val a = (ui.allocation as? FinanceLoad.Ready)?.data
                val changed = edit.targets.toMap()
                val total = a?.flexible?.sumOf { changed[it.id] ?: it.targetCents }
                EditSummary("alloc_set", edit.targets.size.toString(), total)
            }
            is CashflowEdit.AllocationReduce -> EditSummary("alloc_reduce", "", (ui.allocation as? FinanceLoad.Ready)?.data?.overCents)
            is CashflowEdit.DebtTermsSet ->
                if (edit.action == "close") EditSummary("debt_close", spend?.lines?.d?.firstOrNull { it.id == edit.id }?.label.orEmpty())
                else EditSummary("debt_set", edit.label, edit.minPaymentCents)
        }
    }
}
