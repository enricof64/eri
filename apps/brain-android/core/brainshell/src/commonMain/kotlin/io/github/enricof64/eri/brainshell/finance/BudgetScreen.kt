// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.Autorenew
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.PieChart
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.ChipRow
import io.github.enricof64.eri.brainshell.sections.Money
import io.github.enricof64.eri.brainshell.sections.Pill
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.finance.Avail
import io.github.enricof64.eri.finance.BankFilter
import io.github.enricof64.eri.finance.Budget
import io.github.enricof64.eri.finance.BudgetController
import io.github.enricof64.eri.finance.BudgetTab
import io.github.enricof64.eri.finance.BudgetUi
import io.github.enricof64.eri.finance.Cashflow
import io.github.enricof64.eri.finance.CategorySpend
import io.github.enricof64.eri.finance.DateRange
import io.github.enricof64.eri.finance.FinanceDates
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceRepository
import io.github.enricof64.eri.finance.FinanceTransaction
import io.github.enricof64.eri.finance.Recurring
import io.github.enricof64.eri.finance.Sankey
import io.github.enricof64.eri.finance.envelopesAvail
import io.github.enricof64.eri.finance.trendOrNull
import io.github.enricof64.eri.ui.components.ChartPalette
import io.github.enricof64.eri.ui.components.DonutChart
import io.github.enricof64.eri.ui.components.DonutSlice
import io.github.enricof64.eri.ui.components.Sparkline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/**
 * «Budget» (SPEC §908): a month at a time, in four views: the overview (income, expenses, what was saved and the last six months), the
 * categories (a ring, the movements of one category, the trend of each), the flows (where the income goes) and the recurring payments.
 */
@Composable
internal fun FinanceBudgetScreen(controller: BudgetController, repo: FinanceRepository, modifier: Modifier = Modifier) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    val tabLabels = BudgetTab.entries.associateWith { budgetTabLabel(it) }
    Column(
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = Space.margin),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        if (ui.tab != BudgetTab.RECURRING) MonthBar(ui, controller)
        ChipRow(BudgetTab.entries, ui.tab, { tabLabels.getValue(it) }, { it?.let(controller::setTab) }, allLabel = null, gutter = 0.dp)
        when (ui.tab) {
            BudgetTab.OVERVIEW -> {
                FinanceLoadBox(ui.budget, controller::reload) { b -> OverviewCard(b) }
                FinanceLoadBox(ui.cashflow, controller::reload) { cf -> FlowsCard(cf) }
                (ui.budget as? FinanceLoad.Ready)?.data?.let { EnvelopesCard(it) }
            }
            BudgetTab.CATEGORIES -> FinanceLoadBox(ui.budget, controller::reload) { b ->
                CategoriesCard(b, ui.category, controller::openCategory)
                ui.category?.let { DrillCard(repo, it, b.month, controller) }
                TrendCard(b)
            }
            BudgetTab.FLOWS -> FinanceLoadBox(ui.sankey, controller::reload) { s -> SankeyCard(s) }
            BudgetTab.RECURRING -> FinanceLoadBox(ui.recurring, controller::reload) { r -> RecurringCard(r) }
        }
        Spacer(Modifier.height(Space.xxl * 2))
    }
}

@Composable
private fun budgetTabLabel(tab: BudgetTab): String = stringResource(
    when (tab) {
        BudgetTab.OVERVIEW -> Res.string.fin_budget_view_overview
        BudgetTab.CATEGORIES -> Res.string.fin_budget_view_categories
        BudgetTab.FLOWS -> Res.string.fin_budget_view_flows
        BudgetTab.RECURRING -> Res.string.fin_budget_view_recurring
    },
)

/** «Dec 2026» in the phone's language (the short month names are the section kit's). */
@Composable
internal fun monthLabel(month: String): String {
    val parts = FinanceView.monthParts(month) ?: return month
    return stringArrayResource(Res.array.sec_months_short)[parts.second - 1] + " " + parts.first
}

@Composable
private fun MonthBar(ui: BudgetUi, controller: BudgetController) {
    val c = BrainTheme.colors
    val loaded = (ui.budget as? FinanceLoad.Ready)?.data
    val month = loaded?.month ?: ui.month
    val prev = FinanceDates.shiftMonth(month, -1)
    val next = FinanceDates.shiftMonth(month, 1)
    val canNext = loaded != null && next != null && FinanceView.canGoNext(month, loaded.meta.asOf)
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { prev?.let(controller::setMonth) }, enabled = prev != null && month.isNotEmpty()) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.fin_budget_prev), tint = c.t1)
        }
        Text(if (month.isEmpty()) "" else monthLabel(month), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1)
        IconButton(onClick = { next?.let(controller::setMonth) }, enabled = canNext) {
            Icon(Icons.AutoMirrored.Rounded.ArrowForward, stringResource(Res.string.fin_budget_next), tint = if (canNext) c.t1 else c.t3)
        }
    }
}

@Composable
private fun OverviewCard(b: Budget) {
    val c = BrainTheme.colors
    val cur = b.meta.currency
    SectionCard(stringResource(Res.string.fin_budget_view_overview), Icons.Rounded.BarChart, c.aqua) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Space.lg)) {
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.fin_budget_in), style = BrainType.overline, color = c.t3)
                Text(FinanceFmt.money(b.moneyIn, cur), style = BrainType.bigNumber.copy(fontSize = 24.sp, lineHeight = 26.sp), color = c.aqua)
            }
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.fin_budget_out), style = BrainType.overline, color = c.t3)
                Text(FinanceFmt.money(b.moneyOut, cur), style = BrainType.bigNumber.copy(fontSize = 24.sp, lineHeight = 26.sp), color = c.t1)
            }
        }
        Spacer(Modifier.height(Space.sm))
        val ratio = b.savingsRatio?.let { " (" + Money.pct(it * 100).removePrefix("+") + " " + stringResource(Res.string.fin_budget_ofincome) + ")" } ?: ""
        Text(
            FinanceFmt.signed(b.savings, cur) + " " + stringResource(Res.string.fin_budget_saved) + ratio,
            style = BrainType.body, color = if (b.savings >= 0) c.aqua else c.rose,
        )
        if (b.recurring > 0.0) Text(stringResource(Res.string.fin_budget_recurring_month, FinanceFmt.money(b.recurring, cur)), style = BrainType.meta, color = c.t3)
        BasisLine(b.basis)
    }
}

/** Income against expenses, month by month: two bars a month, with the numbers in the table under them. */
@Composable
private fun FlowsCard(cf: Cashflow) {
    val c = BrainTheme.colors
    val cur = cf.meta.currency
    if (cf.months.isEmpty()) return
    val months = cf.months
    val peak = months.maxOf { maxOf(it.income, it.expenses) }.coerceAtLeast(1.0)
    val label = stringResource(Res.string.fin_budget_chart_flows)
    val incomeColor = c.aqua
    val expenseColor = c.rose
    SectionCard(
        stringResource(Res.string.fin_budget_flows_title), Icons.Rounded.BarChart, c.aqua,
        trailing = { Pill(stringResource(Res.string.fin_budget_months, months.size.toString()), color = c.t3) },
    ) {
        Canvas(Modifier.fillMaxWidth().height(120.dp).semantics { contentDescription = label }) {
            val slot = size.width / months.size
            val bar = (slot * 0.32f).coerceAtMost(18.dp.toPx())
            months.forEachIndexed { i, m ->
                val x = slot * i + slot / 2f
                val hIn = (size.height * (m.income / peak)).toFloat().coerceAtLeast(2.dp.toPx())
                val hOut = (size.height * (m.expenses / peak)).toFloat().coerceAtLeast(2.dp.toPx())
                drawRoundRect(incomeColor, Offset(x - bar - 1.dp.toPx(), size.height - hIn), Size(bar, hIn), CornerRadius(3.dp.toPx()))
                drawRoundRect(expenseColor, Offset(x + 1.dp.toPx(), size.height - hOut), Size(bar, hOut), CornerRadius(3.dp.toPx()))
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = Space.xs)) {
            months.forEach { m -> Text(shortMonth(m.month), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f), maxLines = 1) }
        }
        Row(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            Pill(stringResource(Res.string.fin_budget_in), color = c.aqua)
            Pill(stringResource(Res.string.fin_budget_out), color = c.rose)
        }
        if (cf.averageIncome != null && cf.averageExpenses != null) {
            Text(
                stringResource(Res.string.fin_budget_average, FinanceFmt.money(cf.averageIncome!!, cur), FinanceFmt.money(cf.averageExpenses!!, cur)),
                style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs),
            )
        }
        ChartDataTable(
            rows = months.map { monthLabel(it.month) to (FinanceFmt.money(it.income, cur) + " / " + FinanceFmt.money(it.expenses, cur)) },
            headerLeft = stringResource(Res.string.fin_col_month),
            headerRight = stringResource(Res.string.fin_budget_in) + " / " + stringResource(Res.string.fin_budget_out),
        )
        BasisLine(cf.basis)
    }
}

@Composable
private fun shortMonth(month: String): String {
    val parts = FinanceView.monthParts(month) ?: return month
    return stringArrayResource(Res.array.sec_months_short)[parts.second - 1]
}

/** Envelopes need a provider (or the native store) that has them: until then one line, never an empty list. */
@Composable
private fun EnvelopesCard(b: Budget) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_budget_envelopes), Icons.Rounded.Autorenew, c.lilac) {
        when (val e = b.envelopesAvail()) {
            is Avail.NotAvailable -> NotAvailableHint()
            is Avail.Value -> Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                e.value.forEach { env ->
                    val name = (env["name"] ?: env["category"])?.jsonPrimitive?.contentOrNull.orEmpty()
                    Text(name, style = BrainType.body, color = c.t1)
                }
            }
        }
    }
}

@Composable
private fun CategoriesCard(b: Budget, selected: String?, onSelect: (String?) -> Unit) {
    val c = BrainTheme.colors
    val cur = b.meta.currency
    val cats = FinanceView.spendOrder(b.categories)
    SectionCard(
        stringResource(Res.string.fin_budget_cats_title), Icons.Rounded.PieChart, c.rose,
        trailing = { Pill(stringResource(Res.string.fin_budget_cats_hint), color = c.t3) },
    ) {
        if (cats.isEmpty()) { Text(stringResource(Res.string.fin_budget_nocats), style = BrainType.bodySmall, color = c.t2); return@SectionCard }
        val chart = stringResource(Res.string.fin_budget_chart_cats)
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            DonutChart(
                cats.mapIndexed { i, s -> DonutSlice(s.amount, ChartPalette.colorAt(i)) },
                centerTitle = stringResource(Res.string.fin_budget_out), centerValue = FinanceFmt.money(b.moneyOut, cur), description = chart,
            )
        }
        Spacer(Modifier.height(Space.md))
        cats.forEachIndexed { i, s ->
            val on = selected == s.category
            Row(
                Modifier.fillMaxWidth().clickable { onSelect(if (on) null else s.category) }.padding(vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.size(10.dp).clip(CircleShape).background(ChartPalette.colorAt(i)))
                Spacer(Modifier.width(Space.sm))
                Text(s.category, style = if (on) BrainType.cardTitle else BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                Text(Money.pct(s.ratio * 100).removePrefix("+"), style = BrainType.meta, color = c.t3)
                Spacer(Modifier.width(Space.md))
                Text(FinanceFmt.money(s.amount, cur), style = BrainType.label, color = c.t1)
            }
        }
        ChartDataTable(
            rows = cats.map { it.category to (Money.pct(it.ratio * 100).removePrefix("+") + " · " + FinanceFmt.money(it.amount, cur)) },
            headerLeft = stringResource(Res.string.fin_col_name), headerRight = stringResource(Res.string.fin_col_share),
        )
        BasisLine(b.basis)
    }
}

/** The movements of one category: read from each bank account of the person (the contract's bank read takes a category and a range). */
@Composable
private fun DrillCard(repo: FinanceRepository, category: String, month: String, controller: BudgetController) {
    val c = BrainTheme.colors
    val result by produceState<FinanceLoad<List<FinanceTransaction>>>(FinanceLoad.Loading, category, month) {
        value = FinanceLoad.Loading
        value = categoryDrill(repo, category, month)
    }
    SectionCard(
        category, Icons.Rounded.PieChart, c.rose,
        trailing = { TextButton(onClick = { controller.openCategory(null) }) { Text(stringResource(Res.string.fin_budget_drill_clear), style = BrainType.label) } },
    ) {
        when (val r = result) {
            is FinanceLoad.Loading -> Text(stringResource(Res.string.fin_budget_drill_loading), style = BrainType.meta, color = c.t3)
            is FinanceLoad.Unavailable -> FinanceStateCard(r.reason, onRetry = { controller.openCategory(category) })
            is FinanceLoad.Ready -> if (r.data.isEmpty()) {
                Text(stringResource(Res.string.fin_budget_drill_none), style = BrainType.meta, color = c.t3)
            } else Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                r.data.forEach { t ->
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
                        Column(Modifier.weight(1f)) {
                            Text(t.description, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(t.date + (t.accountName.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""), style = BrainType.meta, color = c.t3)
                        }
                        Text(FinanceFmt.signed(t.amount, "EUR", cents = true), style = BrainType.body, color = c.t1)
                    }
                }
            }
        }
    }
}

/** The trend of each category over the last months, and its change against the month before (spending going up is the bad direction). */
@Composable
private fun TrendCard(b: Budget) {
    val c = BrainTheme.colors
    val cur = b.meta.currency
    val cats = FinanceView.spendOrder(b.categories)
    if (cats.isEmpty()) return
    SectionCard(stringResource(Res.string.fin_budget_trend_title), Icons.AutoMirrored.Rounded.TrendingUp, c.amber, trailing = { Pill(stringResource(Res.string.fin_budget_trend_hint), color = c.t3) }) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            cats.forEach { s -> TrendRow(s, cur) }
            Text(stringResource(Res.string.fin_budget_trend_note), style = BrainType.meta, color = c.t3)
        }
    }
}

@Composable
private fun TrendRow(s: CategorySpend, currency: String) {
    val c = BrainTheme.colors
    val verdict = FinanceView.spendTrend(s.changeRatio)
    val tone = when (verdict) { "worse" -> c.rose; "better" -> c.aqua; else -> c.t3 }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(s.category, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(FinanceFmt.money(s.amount, currency), style = BrainType.meta, color = c.t3)
        }
        s.trendOrNull()?.let { Sparkline(it, Modifier.width(64.dp).height(24.dp), color = tone) }
        Spacer(Modifier.width(Space.md))
        Row(Modifier.width(76.dp), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            val ratio = s.changeRatio
            if (ratio == null) Text("—", style = BrainType.meta, color = c.t3) else {
                if (verdict != "flat") Icon(if (ratio > 0) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown, null, tint = tone, modifier = Modifier.size(14.dp))
                Text(FinanceFmt.ratio(ratio), style = BrainType.meta, color = tone)
            }
        }
    }
}

@Composable
private fun SankeyCard(s: Sankey) {
    val c = BrainTheme.colors
    val cur = s.meta.currency
    SectionCard(stringResource(Res.string.fin_budget_flows_where), Icons.Rounded.Sync, c.aqua) {
        if (s.links.isEmpty()) { Text(stringResource(Res.string.fin_budget_flows_none), style = BrainType.bodySmall, color = c.t2); return@SectionCard }
        val savings = stringResource(Res.string.fin_budget_savings)
        val invested = stringResource(Res.string.fin_budget_invested)
        val deficit = stringResource(Res.string.fin_budget_deficit)
        val other = stringResource(Res.string.fin_budget_other)
        val pool = stringResource(Res.string.fin_budget_pool)
        fun nameOf(n: io.github.enricof64.eri.finance.SankeyNode): String = when (FinanceView.structuralKey(n.id)) {
            "hub" -> pool
            "savings" -> savings
            "invested" -> invested
            "deficit" -> deficit
            "other" -> other
            else -> n.label
        }
        val byId = s.nodes.associateBy { it.id }
        val valueOf = s.nodes.associate { n -> n.id to maxOf(s.links.filter { it.target == n.id }.sumOf { it.value }, s.links.filter { it.source == n.id }.sumOf { it.value }) }
        val chart = stringResource(Res.string.fin_budget_chart_sankey)
        SankeyChart(
            s.nodes, s.links,
            label = { n -> nameOf(n) + " " + FinanceFmt.money(valueOf[n.id] ?: 0.0, cur) },
            description = chart,
        )
        if (s.nodes.any { it.kind == "deficit" }) Text(stringResource(Res.string.fin_budget_flows_deficit), style = BrainType.meta, color = c.amber)
        ChartDataTable(
            rows = s.links.map { l -> (byId[l.source]?.let(::nameOf) ?: l.source) + " → " + (byId[l.target]?.let(::nameOf) ?: l.target) to FinanceFmt.money(l.value, cur) },
            headerLeft = stringResource(Res.string.fin_col_flow), headerRight = stringResource(Res.string.fin_col_value),
        )
        Text(stringResource(Res.string.fin_budget_flows_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        BasisLine(s.basis)
    }
}

@Composable
private fun RecurringCard(r: Recurring) {
    val c = BrainTheme.colors
    val cur = r.meta.currency
    val items = r.items.filter { it.active }.sortedByDescending { it.yearly }
    SectionCard(
        stringResource(Res.string.fin_budget_recurring_title), Icons.Rounded.Autorenew, c.amber,
        trailing = { if (items.isNotEmpty()) Pill(stringResource(Res.string.fin_budget_recurring_yearly, FinanceFmt.money(r.yearlyActive, cur)), color = c.amber) },
    ) {
        if (items.isEmpty()) { Text(stringResource(Res.string.fin_budget_recurring_none), style = BrainType.bodySmall, color = c.t2); return@SectionCard }
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            items.forEach { i ->
                val cadence = when (i.cadence) {
                    "weekly" -> stringResource(Res.string.fin_cadence_weekly)
                    "monthly" -> stringResource(Res.string.fin_cadence_monthly)
                    "quarterly" -> stringResource(Res.string.fin_cadence_quarterly)
                    "yearly" -> stringResource(Res.string.fin_cadence_yearly)
                    else -> i.cadence
                }
                val next = i.next?.let { " · " + stringResource(Res.string.fin_budget_recurring_next, it) } ?: ""
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
                    InitialsCircle(i.merchant)
                    Spacer(Modifier.width(Space.md))
                    Column(Modifier.weight(1f)) {
                        Text(i.merchant, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(listOf(i.category, cadence).filter { it.isNotBlank() }.joinToString(" · ") + next, style = BrainType.meta, color = c.t3)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(FinanceFmt.money(i.amount, cur, cents = true), style = BrainType.body, color = c.t1)
                        Text(stringResource(Res.string.fin_budget_recurring_peryear, FinanceFmt.money(i.yearly, cur)), style = BrainType.meta, color = c.t3)
                        if (i.isShared) Text(stringResource(Res.string.fin_budget_recurring_share, FinanceFmt.money(i.totalAmount ?: i.amount, cur, cents = true)), style = BrainType.meta, color = c.t3)
                    }
                }
            }
            Text(stringResource(Res.string.fin_budget_recurring_note), style = BrainType.meta, color = c.t3)
        }
    }
}

/** The outgoing movements of [category] in [month], from every active bank account (read one after the other; one that fails is left out). */
internal suspend fun categoryDrill(repo: FinanceRepository, category: String, month: String): FinanceLoad<List<FinanceTransaction>> {
    val end = FinanceDates.monthEnd(month)
    val range = if (end != null) DateRange(from = "$month-01", to = end) else DateRange()
    val accounts = when (val a = repo.accounts()) {
        is FinanceLoad.Ready -> a.data
        is FinanceLoad.Unavailable -> return a
        is FinanceLoad.Loading -> return a
    }
    val banks = accounts.accounts.filter { it.kind == "bank" && it.active }
    val items = ArrayList<FinanceTransaction>()
    for (account in banks) {
        val r = repo.bank(account.id, BankFilter(category = category, direction = "out", from = range.from, to = range.to))
        if (r is FinanceLoad.Ready) r.data.days.forEach { items += it.items }
    }
    return FinanceLoad.Ready(items.sortedByDescending { it.date })
}
