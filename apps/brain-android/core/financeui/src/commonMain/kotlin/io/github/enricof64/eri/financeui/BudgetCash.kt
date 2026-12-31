// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.CashflowEdit
import io.github.enricof64.eri.finance.CashflowUi
import io.github.enricof64.eri.finance.Forecast
import io.github.enricof64.eri.finance.ForecastPool
import io.github.enricof64.eri.finance.Occurrence
import io.github.enricof64.eri.finance.Occurrences
import io.github.enricof64.eri.finance.RecurringCandidate
import io.github.enricof64.eri.finance.RecurringQueue
import io.github.enricof64.eri.finance.Reserve
import io.github.enricof64.eri.finance.Reserves
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.finance.isHidden
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** «Cassa e anno»: the projected cash with its range and lowest day, what is coming up (with the approve actions), the reserves and the detected yearly costs. */
@Composable
internal fun CashScreen(session: FinanceSession, ui: CashflowUi, editable: Boolean) {
    LaunchedEffect(session) { session.cashflow.wantForecast() }
    val style = rememberNumberStyle()
    val cur = rememberBudgetCurrency(session)
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        if (!ui.forecast.isHidden()) {
            LoadBox(ui.forecast, onRetry = session.cashflow::reload) { f: Forecast ->
                ForecastCard(f, ui.days, cur, style, onDays = session.cashflow::setDays)
            }
        }
        if (!ui.occurrences.isHidden()) {
            LoadBox(ui.occurrences, onRetry = session.cashflow::reload) { o: Occurrences -> UpcomingCard(o, cur, style, editable, session) }
        }
        if (!ui.reserves.isHidden()) {
            LoadBox(ui.reserves, onRetry = session.cashflow::reload) { r: Reserves -> ReservesCard(r, ui, cur, style, editable, session) }
        }
        if (!ui.recurring.isHidden()) {
            LoadBox(ui.recurring, onRetry = session.cashflow::reload) { q: RecurringQueue -> RecurringCard(q, ui.reserves, cur, style, editable, session) }
        }
    }
}

// ── projected cash ─────────────────────────────────────────────────────────

@Composable
private fun ForecastCard(f: Forecast, days: Int, cur: String, style: NumberStyle, onDays: (Int) -> Unit) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    val pool = f.personal
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_cash_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            Text(stringResource(Res.string.bg_estimate), style = BrainType.meta, color = c.t3)
        }
        ChipChoice(listOf(30, 60, 90), days, { stringResource(Res.string.bg_days, it) }, onDays, Modifier.padding(vertical = Space.xs))
        val facts = pool?.let { BudgetMath.facts(it) }
        if (pool == null || facts == null) {
            Text(stringResource(Res.string.not_available), style = BrainType.bodySmall, color = c.t2)
            return@BrainCard
        }
        val band = BudgetMath.hasBand(pool, f.bands)
        fun money(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
        fun date(iso: String) = BudgetMath.shortDate(iso, months)
        val summary = stringResource(
            if (band) Res.string.bg_chart_desc_band else Res.string.bg_chart_desc_line,
            date(facts.from), date(facts.to), money(facts.startCents), money(facts.endCents), date(facts.lowestDate), money(facts.lowestCents),
        )
        ForecastChart(pool.series, facts.lowestDate, band, summary, cur, style)
        Row(Modifier.fillMaxWidth().padding(top = Space.xs), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(date(facts.from), style = BrainType.meta, color = c.t3)
            Text(date(facts.to), style = BrainType.meta, color = c.t3)
        }
        Legend(band)
        WarningLine(pool, ::date)
        Text(stringResource(Res.string.bg_lowest, date(facts.lowestDate), money(facts.lowestCents)), style = BrainType.amount, color = c.t1, modifier = Modifier.padding(top = Space.sm))
        facts.worstCents?.let { Text(stringResource(Res.string.bg_lowest_worst, money(it)), style = BrainType.bodySmall, color = c.t2) }
        pool.firstBelowBuffer?.let {
            Text(stringResource(Res.string.bg_first_below, date(it.date), ChartMath.percent(BudgetMath.bpRatio(it.probabilityBp), style)), style = BrainType.meta, color = c.t3)
        }
        if (!band) Text(stringResource(Res.string.bg_no_bands), style = BrainType.meta, color = c.t3)
        if (f.earmarkedCents > 0) Text(stringResource(Res.string.bg_earmarked, money(f.earmarkedCents)), style = BrainType.meta, color = c.t3)
        ForecastTable(pool, facts.lowestDate, cur, style, months)
        Text(stringResource(Res.string.bg_forecast_basis), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}

/** A legend whose swatches are drawn the way the chart draws them (solid line, dashed-edge band, ring), so it does not rely on colour. */
@Composable
private fun Legend(band: Boolean) {
    val c = BrainTheme.colors
    Row(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.lg), verticalAlignment = Alignment.CenterVertically) {
        LegendItem(stringResource(Res.string.bg_leg_median)) { drawLine(c.t1, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), 3.dp.toPx()) }
        if (band) LegendItem(stringResource(Res.string.bg_leg_band)) {
            drawRect(c.amber.copy(alpha = 0.22f))
            val dash = PathEffect.dashPathEffect(floatArrayOf(10f, 6f))
            drawLine(c.amber, Offset(0f, 1f), Offset(size.width, 1f), 1.5.dp.toPx(), pathEffect = dash)
            drawLine(c.amber, Offset(0f, size.height - 1f), Offset(size.width, size.height - 1f), 1.5.dp.toPx(), pathEffect = dash)
        }
        LegendItem(stringResource(Res.string.bg_leg_lowest)) { drawCircle(c.t1, 5.dp.toPx(), Offset(size.width / 2, size.height / 2), style = Stroke(2.dp.toPx())) }
    }
}

@Composable
private fun LegendItem(text: String, swatch: androidx.compose.ui.graphics.drawscope.DrawScope.() -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Canvas(Modifier.width(22.dp).height(12.dp).clearAndSetSemantics { }) { swatch() }
        Spacer(Modifier.width(Space.xs))
        Text(text, style = BrainType.meta, color = BrainTheme.colors.t2)
    }
}

/** The warning is said in words in the language of the screen (the server's own sentence is English), never by colour alone. */
@Composable
private fun WarningLine(pool: ForecastPool, date: (String) -> String) {
    val w = pool.warning
    val text = when (w.level) {
        "may_dip" -> stringResource(Res.string.bg_warn_may_dip, date(w.date))
        "below_buffer" -> stringResource(Res.string.bg_warn_below_buffer, date(w.date))
        "below_zero" -> stringResource(Res.string.bg_warn_below_zero, date(w.date))
        else -> return
    }
    val c = BrainTheme.colors
    val color = if (w.level == "below_zero") c.rose else c.amber
    Row(Modifier.padding(top = Space.sm), verticalAlignment = Alignment.Top) {
        Icon(Icons.Rounded.Warning, null, tint = color, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(Space.sm))
        Text(text, style = BrainType.bodySmall, color = c.t1)
    }
}

/** The same numbers as the chart, as a table of about a dozen days: the alternative for a screen reader and for anyone who prefers figures. */
@Composable
private fun ForecastTable(pool: ForecastPool, lowestDate: String, cur: String, style: NumberStyle, months: List<String>) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    TextButton(onClick = { open = !open }) { Text(stringResource(if (open) Res.string.bg_table_hide else Res.string.bg_table_show)) }
    if (!open) return
    val rows = BudgetMath.sampleRows(pool.series, lowestDate)
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Text(stringResource(Res.string.bg_table_date), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1.1f))
        Text(stringResource(Res.string.bg_table_low), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
        Text(stringResource(Res.string.bg_table_expected), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
        Text(stringResource(Res.string.bg_table_high), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
    }
    rows.forEach { p ->
        fun m(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
        val d = BudgetMath.shortDate(p.date, months)
        HorizontalDivider(color = c.line)
        Row(Modifier.fillMaxWidth().padding(vertical = Space.xs).describe(stringResource(Res.string.bg_table_row, d, m(p.lowCents), m(p.expectedCents), m(p.highCents)))) {
            Text(d, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1.1f))
            Text(m(p.lowCents), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f), maxLines = 1)
            Text(m(p.expectedCents), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1)
            Text(m(p.highCents), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f), maxLines = 1)
        }
    }
}

// ── coming up: the occurrences of the recurring items, with the approve actions ──

@Composable
private fun stateLabel(state: String): String = stringResource(
    when (state) {
        "paid" -> Res.string.bg_state_paid
        "changed" -> Res.string.bg_state_changed
        "early" -> Res.string.bg_state_early
        "late" -> Res.string.bg_state_late
        "missing" -> Res.string.bg_state_missing
        "duplicate" -> Res.string.bg_state_duplicate
        "skipped" -> Res.string.bg_state_skipped
        "manual_paid" -> Res.string.bg_state_manual_paid
        "suggested" -> Res.string.bg_state_suggested
        "review" -> Res.string.bg_state_review
        else -> Res.string.bg_state_expected
    },
)

@Composable
private fun actionLabel(a: BudgetMath.OccAction): String = stringResource(
    when (a) {
        BudgetMath.OccAction.MARK_PAID -> Res.string.bg_mark_paid
        BudgetMath.OccAction.SKIP -> Res.string.bg_skip
        BudgetMath.OccAction.CONFIRM -> Res.string.bg_confirm_match
        BudgetMath.OccAction.REJECT -> Res.string.bg_reject_match
        BudgetMath.OccAction.UNDO -> Res.string.bg_undo
    },
)

@Composable
private fun UpcomingCard(o: Occurrences, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    val rows = BudgetMath.upcoming(o.occurrences)
    BrainCard {
        Text(stringResource(Res.string.bg_upcoming), style = BrainType.cardTitle, color = c.t1)
        if (rows.isEmpty()) Text(stringResource(Res.string.bg_upcoming_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        rows.forEachIndexed { i, r ->
            if (i > 0) HorizontalDivider(color = c.line)
            OccurrenceRow(r, cur, style, months, if (editable) BudgetMath.actions(r) else emptyList()) { a -> session.cashflow.propose(BudgetMath.edit(r, a)) }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun OccurrenceRow(r: Occurrence, cur: String, style: NumberStyle, months: List<String>, actions: List<BudgetMath.OccAction>, onAction: (BudgetMath.OccAction) -> Unit) {
    val c = BrainTheme.colors
    val income = r.direction == "in"
    val amount = FinanceFormat.money(r.expected, cur, style, cents = r.expected % 1.0 != 0.0)
    val range = if (r.low != r.high) stringResource(Res.string.bg_range, FinanceFormat.money(r.low, cur, style), FinanceFormat.money(r.high, cur, style)) else ""
    val sub = listOfNotNull(
        BudgetMath.shortDate(r.due, months),
        range.takeIf { it.isNotEmpty() },
        stateLabel(r.state).takeIf { r.state != "expected" },
        r.daysLate?.takeIf { r.state == "late" && it > 0 }?.let { stringResource(Res.string.bg_days_late, it) },
    ).joinToString(" · ")
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(r.label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text((if (income) "+" else "") + amount, style = BrainType.body, color = if (income) c.aqua else c.t1, maxLines = 1)
        }
        Text(sub, style = BrainType.meta, color = if (r.state == "late" || r.state == "missing") c.amber else c.t3)
        if (r.state == "suggested" || r.state == "review") Text(stringResource(Res.string.bg_match_found), style = BrainType.meta, color = c.t2)
        if (actions.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            actions.forEach { a -> BrainButton(actionLabel(a), onClick = { onAction(a) }, filled = false, height = 34.dp) }
        }
    }
}

// ── reserves ───────────────────────────────────────────────────────────────

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ReservesCard(r: Reserves, ui: CashflowUi, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    val savings = (ui.roles as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.roles.orEmpty().filter { "savings" in it.roles }
    var earmarking by remember { mutableStateOf<Reserve?>(null) }
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_res_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            Text(stringResource(Res.string.bg_res_so_far_total, FinanceFormat.money(r.totals.earmarkedSoFar, cur, style)), style = BrainType.meta, color = c.t2)
        }
        Text(stringResource(Res.string.bg_res_note), style = BrainType.meta, color = c.t3)
        if (r.reserves.isEmpty()) Text(stringResource(Res.string.bg_res_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        r.reserves.forEachIndexed { i, x ->
            if (i > 0) HorizontalDivider(color = c.line)
            Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(x.label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(
                        stringResource(when (x.status) { "ahead" -> Res.string.bg_res_ahead; "behind" -> Res.string.bg_res_behind; else -> Res.string.bg_res_on_track }),
                        style = BrainType.label, color = if (x.status == "behind") c.amber else c.t2,
                    )
                }
                Text(stringResource(Res.string.bg_res_due, BudgetMath.shortDate(x.due, months), FinanceFormat.money(x.planned, cur, style)), style = BrainType.meta, color = c.t3)
                Text(stringResource(Res.string.bg_res_row, FinanceFormat.money(x.earmarkedSoFar, cur, style), FinanceFormat.money(x.setAsideThisPayday, cur, style)), style = BrainType.meta, color = c.t2)
                if (x.funded > 0.0) Text(stringResource(Res.string.bg_res_funded, FinanceFormat.money(x.funded, cur, style)), style = BrainType.meta, color = c.t2)
                ShareBar(if (x.planned <= 0.0) 0f else ((x.earmarkedSoFar + x.funded) / x.planned).toFloat(), c.amber, Modifier.padding(top = Space.xs))
                if (editable) FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    if (savings.isNotEmpty() && x.planned > 0.0) BrainButton(stringResource(Res.string.bg_earmark), { earmarking = x }, filled = false, height = 34.dp)
                    BrainButton(stringResource(Res.string.bg_res_clear), { session.cashflow.propose(CashflowEdit.ReserveSet(x.sid, "clear")) }, filled = false, height = 34.dp)
                }
            }
        }
        if (r.buckets.isNotEmpty() || r.totals.irregularPerMonth > 0) {
            HorizontalDivider(color = c.line, modifier = Modifier.padding(top = Space.xs))
            Text(stringResource(Res.string.bg_res_irregular, FinanceFormat.money(r.totals.irregularPerMonth, cur, style)), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            r.totals.irregularCap?.let { Text(stringResource(Res.string.bg_res_cap, FinanceFormat.money(it, cur, style)) + if (r.totals.overCap) " · " + stringResource(Res.string.bg_res_over_cap) else "", style = BrainType.meta, color = if (r.totals.overCap) c.amber else c.t3) }
        }
    }
    earmarking?.let { x ->
        EarmarkDialog(x, savings, cur, style, onDismiss = { earmarking = null }) { account, cents ->
            earmarking = null
            session.cashflow.propose(CashflowEdit.EarmarkSet(x.sid, account, cents))
        }
    }
}

// ── detected yearly and irregular costs ────────────────────────────────────

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RecurringCard(q: RecurringQueue, reserves: io.github.enricof64.eri.finance.FinanceLoad<Reserves>, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    val rows = q.candidates + q.irregular
    val withReserve = (reserves as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.let { r -> r.reserves.map { it.sid } + r.buckets.map { it.sid } }.orEmpty().toSet()
    BrainCard {
        Text(stringResource(Res.string.bg_rec_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.bg_rec_hint), style = BrainType.meta, color = c.t3)
        if (rows.isEmpty()) Text(stringResource(Res.string.bg_rec_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        rows.forEachIndexed { i, x ->
            if (i > 0) HorizontalDivider(color = c.line)
            Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(x.title.ifBlank { stringResource(Res.string.bg_rec_unnamed) }, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (x.accepted) Text(stringResource(Res.string.bg_rec_accepted), style = BrainType.label, color = c.aqua)
                }
                val yearly = maxOf(x.annualisedCents, x.yearlyCents)
                val amount = if (yearly > 0) stringResource(Res.string.bg_rec_year, FinanceFormat.money(yearly.centsToUnits(), cur, style))
                else FinanceFormat.money(x.plannedCents.centsToUnits(), cur, style)
                val next = x.nextDue?.let { stringResource(Res.string.bg_rec_next, BudgetMath.shortDate(it, months), amount) } ?: amount
                Text(next, style = BrainType.meta, color = c.t3)
                Text(stringResource(Res.string.bg_rec_sure, ChartMath.percent(BudgetMath.bpRatio(x.confidenceBp), style)), style = BrainType.meta, color = c.t3)
                if (editable) FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    if (!x.accepted) {
                        BrainButton(stringResource(Res.string.bg_rec_accept), { session.cashflow.propose(CashflowEdit.RecurringSet(x.sid, "accept")) }, height = 34.dp)
                        BrainButton(stringResource(Res.string.bg_rec_ignore), { session.cashflow.propose(CashflowEdit.RecurringSet(x.sid, "ignore")) }, filled = false, height = 34.dp)
                    } else if (x.sid !in withReserve) {
                        BrainButton(stringResource(Res.string.bg_rec_reserve), { session.cashflow.propose(CashflowEdit.ReserveSet(x.sid, "set")) }, filled = false, height = 34.dp)
                    }
                }
            }
        }
    }
}
