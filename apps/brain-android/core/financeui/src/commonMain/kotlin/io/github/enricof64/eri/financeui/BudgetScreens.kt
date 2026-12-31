// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.clickable
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceTransaction
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.Budget
import io.github.enricof64.eri.finance.BudgetTab
import io.github.enricof64.eri.finance.CategorySpend
import io.github.enricof64.eri.finance.Categories
import io.github.enricof64.eri.finance.Cashflow
import io.github.enricof64.eri.finance.EnvelopeRow
import io.github.enricof64.eri.finance.EnvelopesStatus
import io.github.enricof64.eri.finance.FinanceDates
import io.github.enricof64.eri.finance.MonthFlow
import io.github.enricof64.eri.finance.trendOrNull
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** Month stepper shared by Cashflow and Spending. [month] is what the data is about (`YYYY-MM`, empty while unknown). */
@Composable
private fun MonthSwitcher(shown: String, canGoNext: Boolean, demo: Boolean, onPrev: () -> Unit, onNext: () -> Unit) {
    val names = stringArrayResource(Res.array.months_short)
    val c = BrainTheme.colors
    Column {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onPrev, enabled = shown.isNotEmpty()) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.month_prev), tint = c.t2) }
            Text(ChartMath.monthLabel(shown, names), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1)
            IconButton(onClick = onNext, enabled = canGoNext) { Icon(Icons.AutoMirrored.Rounded.ArrowForward, stringResource(Res.string.month_next), tint = if (canGoNext) c.t2 else c.t3) }
        }
        if (demo) Text(stringResource(Res.string.month_demo_note), style = BrainType.meta, color = c.t3)
    }
}

/** The month the stepper writes into the controller: the server's current month stays "" so the server decides it. */
@Composable
private fun rememberMonthNav(session: FinanceSession, shown: String): Triple<Boolean, () -> Unit, () -> Unit> {
    val latest = remember { mutableStateOf("") }
    if (latest.value.isEmpty() && shown.isNotEmpty() && session.budget.state.value.month.isEmpty()) latest.value = shown
    val canNext = shown.isNotEmpty() && latest.value.isNotEmpty() && shown < latest.value
    val prev = { FinanceDates.shiftMonth(shown, -1)?.let { session.budget.setMonth(it) } ?: Unit }
    val next = {
        FinanceDates.shiftMonth(shown, 1)?.let { session.budget.setMonth(if (it >= latest.value) "" else it) } ?: Unit
    }
    return Triple(canNext, prev, next)
}

// ── Cashflow ───────────────────────────────────────────────────────────────

@Composable
internal fun CashflowScreen(session: FinanceSession, envelopes: Boolean) {
    LaunchedEffect(session) { session.budget.setTab(BudgetTab.OVERVIEW) }
    val ui by session.budget.state.collectAsState()
    val style = rememberNumberStyle()
    val shown = (ui.budget as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.month ?: ui.month
    val (canNext, prev, next) = rememberMonthNav(session, shown)
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        MonthSwitcher(shown, canNext, session.demo, prev, next)
        LoadBox(ui.cashflow, onRetry = session.budget::reload) { cf: Cashflow -> FlowCard(cf, style) }
        LoadBox(ui.budget, onRetry = session.budget::reload) { b: Budget -> MonthCard(b, style) }
        if (envelopes) {
            LaunchedEffect(session, shown) { session.envelopes.reload(shown) }
            val env by session.envelopes.state.collectAsState()
            LoadBox(env.envelopes, onRetry = { session.envelopes.reload(shown) }) { e: EnvelopesStatus ->
                if (e.envelopes.isNotEmpty()) EnvelopesCard(e, ui.cashflow.currencyOr("EUR"), style)
            }
        }
    }
}

private fun io.github.enricof64.eri.finance.FinanceLoad<Cashflow>.currencyOr(default: String): String =
    (this as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.meta?.currency ?: default

@Composable
private fun FlowCard(cf: Cashflow, style: NumberStyle) {
    val c = BrainTheme.colors
    val names = stringArrayResource(Res.array.months_short)
    val cur = cf.meta.currency
    BrainCard {
        Text(stringResource(Res.string.cf_title), style = BrainType.cardTitle, color = c.t1)
        if (cf.months.isEmpty()) {
            Text(stringResource(Res.string.cf_empty_title), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            Text(stringResource(Res.string.cf_empty_body), style = BrainType.bodySmall, color = c.t2)
            return@BrainCard
        }
        val months = cf.months.takeLast(6)
        // the whole chart in one sentence for a screen reader: the same figures as the list below it
        val summary = months.map {
            stringResource(Res.string.cf_month_desc, ChartMath.monthLabel(it.month, names), FinanceFormat.money(it.income, cur, style), FinanceFormat.money(it.expenses, cur, style))
        }.joinToString("; ")
        Spacer(Modifier.height(Space.sm))
        MonthBars(months, summary, c.aqua, c.rose)
        Row(Modifier.fillMaxWidth().padding(top = Space.xs)) {
            months.forEach { m -> Text(ChartMath.monthLabel(m.month, names).substringBefore(' '), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f), maxLines = 1) }
        }
        Row(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.lg)) {
            Legend(c.aqua, stringResource(Res.string.cf_income))
            Legend(c.rose, stringResource(Res.string.cf_expenses))
        }
        val ai = cf.averageIncome
        val ae = cf.averageExpenses
        if (ai != null && ae != null) {
            Text(stringResource(Res.string.cf_average, FinanceFormat.money(ai, cur, style), FinanceFormat.money(ae, cur, style)), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        }
        // the same numbers as text: nothing is carried by the picture alone
        months.reversed().forEachIndexed { i, m ->
            if (i > 0) HorizontalDivider(color = c.line)
            MonthRow(m, cur, style, names)
        }
        BasisLine(cf.basis)
    }
}

@Composable
private fun Legend(color: androidx.compose.ui.graphics.Color, text: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        androidx.compose.foundation.layout.Box(Modifier.size(10.dp).background(color))
        Spacer(Modifier.width(Space.xs))
        Text(text, style = BrainType.meta, color = BrainTheme.colors.t2)
    }
}

@Composable
private fun MonthRow(m: MonthFlow, cur: String, style: NumberStyle, names: List<String>) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(ChartMath.monthLabel(m.month, names), style = BrainType.body, color = c.t1)
            // a missing rate is "not available", never 0 %
            val rate = m.savingsRatio?.let { stringResource(Res.string.cf_savings_rate) + ": " + ChartMath.percent(it, style) }
                ?: (stringResource(Res.string.cf_savings_rate) + ": " + stringResource(Res.string.not_available))
            Text(rate, style = BrainType.meta, color = c.t3)
        }
        Column(horizontalAlignment = Alignment.End) {
            Text("+" + FinanceFormat.money(m.income, cur, style), style = BrainType.bodySmall, color = c.aqua)
            Text(FinanceFormat.MINUS + FinanceFormat.money(m.expenses, cur, style), style = BrainType.bodySmall, color = c.rose)
        }
    }
}

@Composable
private fun MonthCard(b: Budget, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = b.meta.currency
    BrainCard {
        Text(stringResource(Res.string.budget_title), style = BrainType.cardTitle, color = c.t1)
        KeyValue(stringResource(Res.string.budget_in), FinanceFormat.money(b.moneyIn, cur, style))
        KeyValue(stringResource(Res.string.budget_out), FinanceFormat.money(b.moneyOut, cur, style))
        KeyValue(stringResource(Res.string.budget_recurring), FinanceFormat.money(b.recurring, cur, style))
        KeyValue(stringResource(Res.string.budget_savings), FinanceFormat.money(b.savings, cur, style))
        KeyValue(stringResource(Res.string.cf_savings_rate), b.savingsRatio?.let { ChartMath.percent(it, style) } ?: stringResource(Res.string.not_available))
        BasisLine(b.basis)
    }
}

@Composable
internal fun KeyValue(label: String, value: String, modifier: Modifier = Modifier) {
    Row(modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.weight(1f))
        Text(value, style = BrainType.body, color = BrainTheme.colors.t1, maxLines = 1)
    }
}

@Composable
private fun EnvelopesCard(e: EnvelopesStatus, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.env_title), style = BrainType.cardTitle, color = c.t1)
        e.envelopes.forEachIndexed { i, r -> if (i > 0) HorizontalDivider(color = c.line); EnvelopeRowView(r, cur, style) }
    }
}

@Composable
private fun EnvelopeRowView(r: EnvelopeRow, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val target = r.target
    val spent = r.spent
    val avail = r.available
    // an envelope without a limit or a figure says "not available": it is never drawn as an empty or a full bar
    val known = target != null && target > 0.0 && spent != null
    val desc = if (known) stringResource(Res.string.env_desc, r.name, FinanceFormat.money(spent, cur, style), FinanceFormat.money(target, cur, style)) else r.name
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm).describe(desc)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(r.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                if (known) stringResource(Res.string.env_spent_of, FinanceFormat.money(spent, cur, style), FinanceFormat.money(target, cur, style)) else stringResource(Res.string.not_available),
                style = BrainType.bodySmall, color = c.t2, maxLines = 1,
            )
        }
        if (known) {
            ShareBar(ChartMath.fraction(spent, target), if (spent > target) c.rose else c.aqua, Modifier.padding(vertical = Space.xs))
            val left = avail
            if (left != null) Text(
                if (left >= 0) stringResource(Res.string.env_available, FinanceFormat.money(left, cur, style)) else stringResource(Res.string.env_over, FinanceFormat.money(-left, cur, style)),
                style = BrainType.meta, color = c.t3,
            )
            val pace = r.pace
            if (pace != null && pace > 0.1) Text(stringResource(Res.string.env_ahead), style = BrainType.meta, color = c.amber)
            if (pace != null && pace < -0.1) Text(stringResource(Res.string.env_behind), style = BrainType.meta, color = c.t3)
        }
    }
}

// ── Spending ───────────────────────────────────────────────────────────────

@Composable
internal fun SpendingScreen(session: FinanceSession) {
    LaunchedEffect(session) { session.budget.setTab(BudgetTab.CATEGORIES) }
    val ui by session.budget.state.collectAsState()
    val style = rememberNumberStyle()
    // the month of the categories read: its own range, else the month the budget screen already knows
    val shown = ui.month.ifEmpty { (ui.categories as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.start?.take(7).orEmpty() }
    val (canNext, prev, next) = rememberMonthNav(session, shown)
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        MonthSwitcher(shown, canNext, session.demo, prev, next)
        LoadBox(ui.categories, onRetry = session.budget::reload) { cat: Categories ->
            CategoriesCard(cat, style, ui.category, session.budget::openCategory)
        }
        val open = ui.category
        if (open != null) CategoryMovementsCard(open, ui.drill, (ui.categories as? FinanceLoad.Ready)?.data?.meta?.currency.orEmpty(), style) { session.budget.openCategory(null) }
        Text(stringResource(Res.string.sp_share_hint), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(horizontal = Space.xs))
    }
}

@Composable
private fun CategoriesCard(cat: Categories, style: NumberStyle, open: String?, onOpen: (String?) -> Unit) {
    val c = BrainTheme.colors
    val cur = cat.meta.currency
    BrainCard {
        Text(stringResource(Res.string.sp_title), style = BrainType.cardTitle, color = c.t1)
        if (cat.categories.isEmpty()) {
            Text(stringResource(Res.string.sp_empty_title), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            Text(stringResource(Res.string.sp_empty_body), style = BrainType.bodySmall, color = c.t2)
            return@BrainCard
        }
        Text(stringResource(Res.string.sp_total), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(FinanceFormat.money(cat.total, cur, style), style = BrainType.amountHero, color = c.t1)
        Text(stringResource(Res.string.sp_vs_prev, FinanceFormat.money(cat.previousTotal, cur, style)), style = BrainType.meta, color = c.t3)
        val widths = ChartMath.relativeWidths(cat.categories.map { it.amount })
        cat.categories.forEachIndexed { i, row ->
            HorizontalDivider(color = c.line, modifier = Modifier.padding(top = Space.sm))
            CategoryRow(row, widths.getOrElse(i) { 0f }, cur, style, row.category == open) { onOpen(if (row.category == open) null else row.category) }
        }
        BasisLine(cat.basis)
    }
}

@Composable
private fun CategoryRow(row: CategorySpend, width: Float, cur: String, style: NumberStyle, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val amount = FinanceFormat.money(row.amount, cur, style)
    val share = ChartMath.percent(row.ratio, style)
    val trend = row.trendOrNull()
    val openLabel = stringResource(Res.string.sp_cat_open, row.category)
    Column(
        Modifier.fillMaxWidth().padding(top = Space.sm)
            .clickable(onClickLabel = openLabel, onClick = onClick).semantics { role = Role.Button }
            .describe(stringResource(Res.string.sp_cat_desc, row.category, amount, share)),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(row.category, style = if (selected) BrainType.cardTitle else BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (trend != null) Sparkline(trend, c.t3, Modifier.width(56.dp).height(20.dp))
            Spacer(Modifier.width(Space.sm))
            Text(amount, style = BrainType.body, color = c.t1, maxLines = 1)
        }
        ShareBar(width, c.amber, Modifier.padding(vertical = Space.xs))
        val change = row.changeRatio
        // a category with no earlier period has no change: nothing is written, never "0 %"
        val text = when {
            change == null -> share
            change > 0.005 -> share + " · " + stringResource(Res.string.sp_up, ChartMath.percent(change, style))
            change < -0.005 -> share + " · " + stringResource(Res.string.sp_down, ChartMath.percent(-change, style))
            else -> share + " · " + stringResource(Res.string.sp_same)
        }
        Text(text, style = BrainType.meta, color = c.t3)
    }
}

/** The expense movements of the opened category, read from the bank accounts; «Show all categories» closes it. */
@Composable
private fun CategoryMovementsCard(category: String, drill: FinanceLoad<List<FinanceTransaction>>, cur: String, style: NumberStyle, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(category, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            TextButton(onClick = onClose) { Text(stringResource(Res.string.sp_drill_clear)) }
        }
        when (drill) {
            FinanceLoad.Loading -> Text(stringResource(Res.string.sp_drill_loading), style = BrainType.bodySmall, color = c.t2)
            is FinanceLoad.Unavailable -> Text(stringResource(Res.string.sp_drill_failed), style = BrainType.bodySmall, color = c.t2)
            is FinanceLoad.Ready -> {
                if (drill.data.isEmpty()) Text(stringResource(Res.string.sp_drill_none), style = BrainType.bodySmall, color = c.t2)
                drill.data.forEachIndexed { i, t ->
                    if (i > 0) HorizontalDivider(color = c.line)
                    Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(t.merchant.ifBlank { t.description }, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(listOf(date(t.date), t.accountName).filter { it.isNotBlank() }.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        Text(FinanceFormat.signed(t.amount, cur, style), style = BrainType.amount, color = c.t1, maxLines = 1)
                    }
                }
            }
        }
    }
}
