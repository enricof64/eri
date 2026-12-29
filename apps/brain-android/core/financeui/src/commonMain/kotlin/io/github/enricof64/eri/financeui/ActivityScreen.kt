// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.finance.Activities
import io.github.enricof64.eri.finance.ActivityLedger
import io.github.enricof64.eri.finance.ActivityPlan
import io.github.enricof64.eri.finance.ActivitySummary
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.RoleReport
import io.github.enricof64.eri.finance.isHidden
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// «Activities» (a let flat, a freelance job): the books of each, month by month, what it sets aside and what it should leave free, and the month's
// report per account role. Read only: creating one, its categories, rules and tax rule are changed on the web. An activity never enters the spendable
// amount and moves no money. A figure the server did not give is a dash, never a zero.

/** Whole cents as money; a dash for a figure the server did not give. */
@Composable
private fun cents(v: Long?, cur: String, style: NumberStyle): String =
    if (v == null) "—" else FinanceFormat.money(v / 100.0, cur, style, cents = v % 100L != 0L)

@Composable
internal fun ActivityScreen(session: FinanceSession, onBack: () -> Unit) {
    LaunchedEffect(session) { session.activities.start() }
    val ui by session.activities.state.collectAsState()
    val style = rememberNumberStyle()
    val cur = rememberBudgetCurrency(session)
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        SubHeader(stringResource(Res.string.act_title), onBack)
        Text(stringResource(Res.string.act_intro), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(horizontal = Space.xs))
        PartBox(ui.list, session.activities::reload) { l: Activities ->
            if (l.activities.isEmpty()) {
                BrainCard {
                    Text(stringResource(Res.string.act_empty_title), style = BrainType.body, color = BrainTheme.colors.t1)
                    Text(stringResource(Res.string.act_empty_body), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                }
            } else {
                ActivityChooser(l.activities, ui.selected, session.activities::select)
                PartBox(ui.ledger, session.activities::reload) { g: ActivityLedger -> LedgerCard(g, cur, style) }
                PartBox(ui.plan, session.activities::reload) { p: ActivityPlan -> PlanCard(p, cur, style) }
            }
        }
        PartBox(ui.report, session.activities::reload) { r: RoleReport -> ReportCard(r, cur, style) }
    }
}

/** One read of this screen: a part the server does not offer is one quiet line, the other states are the usual ones. */
@Composable
private fun <T> PartBox(load: FinanceLoad<T>, onRetry: () -> Unit, content: @Composable (T) -> Unit) {
    if (load.isHidden()) {
        Text(stringResource(Res.string.act_not_available), style = BrainType.bodySmall, color = BrainTheme.colors.t3, modifier = Modifier.padding(horizontal = Space.xs))
    } else {
        LoadBox(load, onRetry, content = content)
    }
}

@Composable
private fun kindLabel(kind: String): String = stringResource(
    when (kind) {
        "rental" -> Res.string.act_kind_rental
        "self_employed" -> Res.string.act_kind_self_employed
        else -> Res.string.act_kind_other
    },
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ActivityChooser(items: List<ActivitySummary>, selected: Int?, onSelect: (Int) -> Unit) {
    val c = BrainTheme.colors
    if (items.size > 1) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            items.forEach { a -> BrainChip(a.label.ifBlank { kindLabel(a.kind) }, selected = a.id == selected, onClick = { onSelect(a.id) }) }
        }
    }
    items.firstOrNull { it.id == selected }?.let { a ->
        Row(Modifier.fillMaxWidth().padding(horizontal = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            Text(a.label, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(kindLabel(a.kind), style = BrainType.meta, color = c.t3)
        }
    }
}

@Composable
private fun LedgerCard(g: ActivityLedger, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.act_ledger_title), style = BrainType.cardTitle, color = c.t1)
        if (g.months.isEmpty()) {
            Text(stringResource(Res.string.act_ledger_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            if (g.accounts == 0) Text(stringResource(Res.string.act_ledger_no_account), style = BrainType.meta, color = c.t3)
            return@BrainCard
        }
        g.years.lastOrNull()?.let { y ->
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.act_ledger_year, y.year), style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
                Text(cents(y.net, cur, style), style = BrainType.label, color = c.t1)
            }
        }
        g.months.forEachIndexed { i, m ->
            if (i > 0) HorizontalDivider(color = c.line)
            val line = stringResource(Res.string.act_ledger_line, cents(m.income, cur, style), cents(m.cost, cur, style), cents(m.tax, cur, style))
            Row(Modifier.fillMaxWidth().padding(vertical = Space.md).describe(m.month + ", " + cents(m.net, cur, style) + ", " + line), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(m.month, style = BrainType.body, color = c.t1)
                    Text(line, style = BrainType.meta, color = c.t3)
                }
                Text(cents(m.net, cur, style), style = BrainType.body, color = c.t1, maxLines = 1)
            }
        }
        if (g.estimate) Text(stringResource(Res.string.act_ledger_estimate), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        g.notes.forEach { Text(it, style = BrainType.meta, color = c.t3) }
    }
}

@Composable
private fun PlanCard(p: ActivityPlan, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.act_plan_title), style = BrainType.cardTitle, color = c.t1)
        val f = p.forecast
        val rows = listOf(
            Res.string.act_plan_avg_net to f.avgNet,
            Res.string.act_plan_tax_month to f.taxPerMonth,
            Res.string.act_plan_reserves to p.reserves.setAsidePerMonth,
            Res.string.act_plan_sweepable to f.sweepablePerMonth,
            Res.string.act_plan_free to f.months.lastOrNull()?.free,
        )
        rows.forEach { (label, v) ->
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(label), style = BrainType.body, color = c.t2, modifier = Modifier.weight(1f))
                Text(cents(v, cur, style), style = BrainType.body, color = c.t1, maxLines = 1)
            }
        }
        val lumpy = p.reserves.categories.filter { it.lumpy }
        if (lumpy.isNotEmpty()) {
            Text(stringResource(Res.string.act_plan_lumpy), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
            lumpy.forEach { k ->
                Row(Modifier.fillMaxWidth().padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
                    Text(k.key, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(stringResource(Res.string.act_plan_per_month, cents(k.perMonth, cur, style)), style = BrainType.meta, color = c.t2)
                }
            }
        }
        if (f.notes.isNotEmpty()) Text(stringResource(Res.string.act_plan_thin), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(stringResource(Res.string.act_plan_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun ReportCard(r: RoleReport, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    if (r.roles.isEmpty()) return
    BrainCard {
        Text(stringResource(Res.string.act_report_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.act_report_sub, r.month), style = BrainType.meta, color = c.t3)
        r.roles.forEachIndexed { i, x ->
            if (i > 0) HorizontalDivider(color = c.line)
            val line = stringResource(Res.string.act_report_line, cents(x.inCents, cur, style), cents(x.outCents, cur, style))
            Row(Modifier.fillMaxWidth().padding(vertical = Space.md).describe(roleLabel(x.role) + ", " + cents(x.netCents, cur, style) + ", " + line), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(roleLabel(x.role), style = BrainType.body, color = c.t1)
                    Text(line, style = BrainType.meta, color = c.t3)
                }
                Text(cents(x.netCents, cur, style), style = BrainType.body, color = c.t1, maxLines = 1)
            }
        }
        if (r.activities.isNotEmpty()) {
            Text(stringResource(Res.string.act_report_activities), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
            r.activities.forEach { a ->
                Row(Modifier.fillMaxWidth().padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
                    Text(a.label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(cents(a.net, cur, style), style = BrainType.body, color = c.t1, maxLines = 1)
                }
            }
        }
        if (r.notes.isNotEmpty()) Text(stringResource(Res.string.act_report_several), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
    }
}
