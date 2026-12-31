// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.staggeredgrid.LazyVerticalStaggeredGrid
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridCells
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridItemSpan
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.PieChart
import androidx.compose.material.icons.rounded.ShowChart
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceAccount
import io.github.enricof64.eri.ui.components.LineChart
import io.github.enricof64.eri.ui.components.ShareBar
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** The label of a chart period: «1M», «3M», «6M», «1A» / «1Y», «2A» / «2Y». */
@Composable
private fun FinancePeriod.label(): String = stringResource(
    when (this) {
        FinancePeriod.M1 -> Res.string.life_period_1m
        FinancePeriod.M3 -> Res.string.life_period_3m
        FinancePeriod.M6 -> Res.string.life_period_6m
        FinancePeriod.Y1 -> Res.string.life_period_1y
        FinancePeriod.Y2 -> Res.string.life_period_2y
    },
)

/** Stable colour for a group of accounts. */
@Composable
@androidx.compose.runtime.ReadOnlyComposable
fun groupColor(name: String?): Color = when ((name ?: "").lowercase()) {
    "liquidità", "liquidita", "cash" -> BrainTheme.colors.aqua
    "investimenti", "investments" -> BrainTheme.colors.lilac
    "immobili", "real estate" -> BrainTheme.colors.amber
    "debiti", "prestiti", "loans" -> BrainTheme.colors.rose
    else -> BrainTheme.colors.t2
}

/** Finanza (SPEC 601): net worth with its chart, the groups, the accounts. Read only. */
@Composable
fun FinanceScreen(controller: FinanceController) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    Column(Modifier.fillMaxSize()) {
        SectionHeader(stringResource(Res.string.life_finance_title), stringResource(Res.string.life_finance_subtitle))
        LoadBox(ui.data, onRefresh = controller::reload) { f ->
            LazyVerticalStaggeredGrid(
                columns = StaggeredGridCells.Adaptive(360.dp),
                contentPadding = PaddingValues(start = Space.margin, end = Space.margin, top = 0.dp, bottom = Space.xxl * 2),
                verticalItemSpacing = Space.cardGap,
                horizontalArrangement = Arrangement.spacedBy(Space.cardGap),
                modifier = Modifier.fillMaxSize(),
            ) {
                item(span = StaggeredGridItemSpan.FullLine) { NetWorthHero(f, ui.period, controller::setPeriod) }
                item { GroupsCard(f) }
                item { AccountsCard(f) }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NetWorthHero(f: Finance, period: FinancePeriod, onPeriod: (FinancePeriod) -> Unit) {
    val months = stringArrayResource(Res.array.sec_months_short)
    SectionCard(stringResource(Res.string.life_finance_net_worth), Icons.Rounded.ShowChart, BrainTheme.colors.aqua) {
        Text(Money.eur(f.total), style = BrainType.bigNumber.copy(fontSize = BrainFontSize.s36, lineHeight = 38.sp, letterSpacing = (-1.3).sp), color = BrainTheme.colors.t1)
        Spacer(Modifier.height(Space.xs))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            f.change30d?.let { c -> ChangePill(c.delta, c.pct, stringResource(Res.string.life_finance_30_days)) }
            f.changePeriod?.takeIf { period.days > 31 }?.let { c -> ChangePill(c.delta, c.pct, period.label()) }
        }
        Spacer(Modifier.height(Space.md))
        if (f.history.size >= 2) {
            val labels = remember(f, months) { f.history.map { "${dateShort(it.date, months)} · ${Money.eur(it.value)}" } }
            LineChart(
                f.history.map { it.value },
                // the line is data: rose when the period went down, aqua when up
                color = if (f.history.last().value < f.history.first().value) BrainTheme.colors.rose else BrainTheme.colors.aqua,
                height = 170.dp,
                label = { i -> labels[i] },
                description = stringResource(Res.string.life_finance_chart, Money.eur(f.history.first().value), Money.eur(f.history.last().value)),
            )
            Row(Modifier.fillMaxWidth().padding(top = Space.xs)) {
                Text(dateShort(f.history.first().date, months), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
                Text(dateShort(f.history.last().date, months), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        } else {
            Text(
                f.historyError?.let { stringResource(Res.string.life_finance_no_trend_why, it) } ?: stringResource(Res.string.life_finance_no_trend),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(Space.md))
        val periodLabels = FinancePeriod.entries.associateWith { it.label() }
        ChipRow(FinancePeriod.entries, period, { periodLabels.getValue(it) }, { it?.let(onPeriod) }, allLabel = null, gutter = 0.dp)
        if (f.mixedDates) {
            Spacer(Modifier.height(Space.sm))
            Row(verticalAlignment = Alignment.Top) {
                Icon(Icons.Rounded.Info, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(14.dp).padding(top = 2.dp))
                Spacer(Modifier.width(Space.sm))
                Text(
                    stringResource(Res.string.life_finance_mixed_dates, dateShort(f.asOfOldest, months), dateShort(f.asOf, months)),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

/** «+1.200 € (+2,3%) · 30 days»: the change of the net worth over a period. */
@Composable
fun ChangePill(delta: Double, pct: Double?, period: String) {
    val up = delta >= 0
    Pill(
        Money.signed(delta) + (pct?.let { " (${Money.pct(it)})" } ?: "") + " · $period",
        color = if (up) BrainTheme.colors.aqua else BrainTheme.colors.rose,
        icon = if (up) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown,
    )
}

@Composable
private fun GroupsCard(f: Finance) {
    SectionCard(stringResource(Res.string.life_finance_groups), Icons.Rounded.PieChart, BrainTheme.colors.lilac) {
        if (f.groups.isEmpty()) { Text("—", color = MaterialTheme.colorScheme.onSurfaceVariant); return@SectionCard }
        ShareBar(f.groups.filter { it.value > 0 }.map { it.value to groupColor(it.name) })
        Spacer(Modifier.height(Space.md))
        val pos = f.groups.filter { it.value > 0 }.sumOf { it.value }.takeIf { it > 0 } ?: 1.0
        f.groups.forEach { g ->
            Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(10.dp).clip(CircleShape).background(groupColor(g.name)))
                Spacer(Modifier.width(Space.sm))
                Text(g.name ?: "—", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                if (g.value > 0) Text(Money.pct(g.value / pos * 100).removePrefix("+"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.width(Space.md))
                Text(Money.eur(g.value), style = MaterialTheme.typography.titleSmall)
            }
        }
    }
}

@Composable
private fun AccountsCard(f: Finance) {
    var showAll by rememberSaveable { mutableStateOf(false) }
    val zero = f.accounts.size - f.activeAccounts.size
    SectionCard(
        stringResource(Res.string.life_finance_accounts), Icons.Rounded.AccountBalance, BrainTheme.colors.amber,
        trailing = { Pill("${f.activeAccounts.size}", color = BrainTheme.colors.amber) },
    ) {
        val list = if (showAll) f.accounts else f.activeAccounts
        list.forEachIndexed { i, a ->
            if (i > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            AccountRow(a, stale = a.asOf != null && f.asOf != null && a.asOf != f.asOf)
        }
        if (zero > 0) {
            Spacer(Modifier.height(Space.sm))
            TextButton(onClick = { showAll = !showAll }) {
                Text(if (showAll) stringResource(Res.string.life_finance_hide_zero) else pluralStringResource(Res.plurals.life_finance_show_zero, zero, zero))
            }
        }
    }
}

@Composable
private fun AccountRow(a: FinanceAccount, stale: Boolean) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(groupColor(a.group)))
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(a.name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                listOfNotNull(a.group?.takeIf { it.isNotBlank() }, a.asOf?.let { stringResource(Res.string.life_finance_as_of, relativeDayText(it)) }).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall,
                color = if (stale) BrainTheme.colors.amber else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Text(
            Money.eur(a.value, cents = kotlin.math.abs(a.value) < 1000, currency = "EUR"),
            style = MaterialTheme.typography.titleSmall,
            color = if (a.value < 0) BrainTheme.colors.rose else MaterialTheme.colorScheme.onSurface,
        )
    }
}
