// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.finance.CashflowUi
import io.github.enricof64.eri.finance.EnvelopesStatus
import io.github.enricof64.eri.finance.MonthAllocation
import io.github.enricof64.eri.finance.MonthReport
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Spendable
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.finance.isHidden
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** «Questo mese»: what can be spent until payday, the plan of the month with what is already locked, the envelopes' allocation, and how regular the recurring costs are. */
@Composable
internal fun MonthScreen(session: FinanceSession, ui: CashflowUi, editable: Boolean, onRoles: () -> Unit, onActivities: () -> Unit) {
    val style = rememberNumberStyle()
    val cur = rememberBudgetCurrency(session)
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        if (!ui.spendable.isHidden()) {
            LoadBox(ui.spendable, onRetry = session.cashflow::reload) { s: Spendable ->
                HeroCard(s, cur, style)
                MonthPlanCard(s, cur, style)
                GoalsDebtsCard(s, cur, style, editable, session)
            }
        }
        // CF8: the editor takes the read-only card's place while its read answers; when that read is off the old card stays
        val alloc = (ui.allocation as? FinanceLoad.Ready<MonthAllocation>)?.data
        val pool = (ui.envelopes as? FinanceLoad.Ready<EnvelopesStatus>)?.data
        if (alloc != null) AllocationEditorCard(
            alloc, cur, style, editable, session,
            (ui.spendable as? FinanceLoad.Ready<Spendable>)?.data?.month?.lines?.let { l ->
                listOf(Res.string.bg_locked_fixed to l.fixedRecurring, Res.string.bg_locked_household to l.householdContribution, Res.string.bg_locked_reserves to l.reserveSetAside,
                    Res.string.bg_locked_goals to l.goals, Res.string.bg_locked_debts to l.debtMinimums)
            }.orEmpty(),
        )
        else if (pool?.spendable != null) AllocationCard(pool, cur, style)
        if (!ui.recurring.isHidden() || !ui.occurrences.isHidden()) RegularityCard(ui)
        if (!ui.report.isHidden()) {
            LoadBox(ui.report, onRetry = session.cashflow::reload) { r: MonthReport -> ReportCard(r, cur, style, ui.reportMonths, session.cashflow::setReportMonths) }
        }
        if (!ui.roles.isHidden()) {
            BrainCard(onClick = onRoles) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.bg_roles_link), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                        Text(stringResource(Res.string.bg_roles_link_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                    }
                    Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = BrainTheme.colors.t3)
                }
            }
        }
        BrainCard(onClick = onActivities) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.act_link), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                    Text(stringResource(Res.string.act_link_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                }
                Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = BrainTheme.colors.t3)
            }
        }
    }
}

@Composable
private fun HeroCard(s: Spendable, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_until_payday), style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
            Text(stringResource(Res.string.bg_estimate), style = BrainType.meta, color = c.t3)
        }
        val u = s.untilPayday
        if (u == null) {
            // no balance: the headline is not a zero, it is not there
            Text(stringResource(Res.string.bg_until_missing), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            return@BrainCard
        }
        val left = u.safeToSpendCents
        Row(Modifier.padding(top = Space.xs), verticalAlignment = Alignment.Bottom) {
            Text(FinanceFormat.money(left.centsToUnits(), cur, style), style = BrainType.amountHero, color = if (u.shortfall) c.rose else c.t1, modifier = Modifier.weight(1f))
            val a = u.dailyAllowanceCents
            if (a != null && !u.shortfall) Column(horizontalAlignment = Alignment.End) {
                Text(FinanceFormat.money(a.centsToUnits(), cur, style), style = BrainType.cardTitle, color = c.amber)
                Text(stringResource(Res.string.bg_per_day, s.period.daysLeft), style = BrainType.meta, color = c.t3)
            }
        }
        // a shortfall is said in words, not only by the colour of the number
        if (u.shortfall) Text(stringResource(Res.string.bg_shortfall, FinanceFormat.money((-left).centsToUnits(), cur, style)), style = BrainType.bodySmall, color = c.rose)
        val used = ChartMath.percent(BudgetMath.bpRatio(u.periodUsedBp), style)
        ShareBar(BudgetMath.periodFraction(u.periodUsedBp), c.amber, Modifier.padding(top = Space.sm).describe(stringResource(Res.string.bg_period_elapsed, used)))
        Text(stringResource(Res.string.bg_period_elapsed, used), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        u.pace?.let { p ->
            val usual = stringResource(Res.string.bg_pace_usual, FinanceFormat.money(p.usualUntilPaydayCents.centsToUnits(), cur, style))
            val after = if (p.leftOrShortCents >= 0) stringResource(Res.string.bg_pace_left, FinanceFormat.money(p.leftOrShortCents.centsToUnits(), cur, style))
            else stringResource(Res.string.bg_pace_short, FinanceFormat.money((-p.leftOrShortCents).centsToUnits(), cur, style))
            Text("$usual, $after", style = BrainType.meta, color = c.t2, modifier = Modifier.padding(top = Space.xs))
        }
        if (s.period.basis != "schedule") Text(stringResource(Res.string.bg_fallback_period), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun MonthPlanCard(s: Spendable, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        val m = s.month
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_month_pool), style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
            if (m != null) Text(FinanceFormat.money(m.spendableMonthCents.centsToUnits(), cur, style), style = BrainType.cardTitle, color = if (m.spendableMonthCents < 0) c.rose else c.t1)
        }
        if (m == null) {
            Text(stringResource(Res.string.bg_month_missing), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            return@BrainCard
        }
        val l = m.lines
        fun money(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
        KeyValue(stringResource(Res.string.bg_month_income), money(l.incomeExpected))
        KeyValue(stringResource(Res.string.bg_locked_fixed), money(l.fixedRecurring))
        if (l.householdContribution > 0) KeyValue(stringResource(Res.string.bg_locked_household), money(l.householdContribution))
        KeyValue(stringResource(Res.string.bg_locked_reserves), money(l.reserveSetAside))
        if (l.goals > 0) KeyValue(stringResource(Res.string.bg_locked_goals), money(l.goals))
        if (l.debtMinimums > 0) KeyValue(stringResource(Res.string.bg_locked_debts), money(l.debtMinimums))
        Text(stringResource(Res.string.bg_month_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}

/** Read only: the limits of the envelopes are edited with the envelopes, this card only shows how the pool of the month is spent. */
@Composable
private fun AllocationCard(e: EnvelopesStatus, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val pool = e.spendable ?: return
    val flexible = e.envelopes.filter { it.kind == "flexible" }
    val shown = flexible.take(3)
    val rest = flexible.drop(3).sumOf { it.target ?: 0.0 }
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_alloc_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            val r = pool.remainderCents
            // the over-limit state has words as well as a colour
            if (r >= 0) Text(stringResource(Res.string.bg_alloc_rest, FinanceFormat.money(r.centsToUnits(), cur, style)), style = BrainType.label, color = c.aqua)
            else Text(stringResource(Res.string.bg_alloc_over, FinanceFormat.money((-r).centsToUnits(), cur, style)), style = BrainType.label, color = c.rose)
        }
        Text(
            stringResource(Res.string.bg_alloc_pool, FinanceFormat.money(pool.spendableMonthCents.centsToUnits(), cur, style), FinanceFormat.money(pool.allocatedFlexibleCents.centsToUnits(), cur, style)),
            style = BrainType.meta, color = c.t3,
        )
        shown.forEachIndexed { i, r ->
            if (i > 0) HorizontalDivider(color = c.line)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Text(r.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(r.target?.let { FinanceFormat.money(it, cur, style) } ?: stringResource(Res.string.not_available), style = BrainType.amount, color = c.t1)
            }
        }
        if (flexible.size > 3) {
            HorizontalDivider(color = c.line)
            KeyValue(stringResource(Res.string.bg_alloc_more), FinanceFormat.money(rest, cur, style))
        }
    }
}

@Composable
private fun RegularityCard(ui: CashflowUi) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.bg_reg_title), style = BrainType.cardTitle, color = c.t1)
        val q = (ui.recurring as? FinanceLoad.Ready)?.data
        val reg = q?.let { BudgetMath.regularity(it) }
        if (reg == null || reg.judged == 0) Text(stringResource(Res.string.bg_reg_none), style = BrainType.bodySmall, color = c.t2)
        else Text(stringResource(Res.string.bg_reg_counts, reg.regular, reg.drifting, reg.atRisk), style = BrainType.bodySmall, color = c.t2)
        val counts = (ui.occurrences as? FinanceLoad.Ready)?.data?.counts.orEmpty()
        val late = counts["late"] ?: 0
        val missing = counts["missing"] ?: 0
        if (late > 0 || missing > 0) {
            val parts = listOfNotNull(
                late.takeIf { it > 0 }?.let { stringResource(Res.string.bg_reg_late, it) },
                missing.takeIf { it > 0 }?.let { stringResource(Res.string.bg_reg_missing, it) },
            )
            Text(parts.joinToString(" · "), style = BrainType.label, color = c.amber, modifier = Modifier.padding(top = Space.xs))
        }
    }
}
