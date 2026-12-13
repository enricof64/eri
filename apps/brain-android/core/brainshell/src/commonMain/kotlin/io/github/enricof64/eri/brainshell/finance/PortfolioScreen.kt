// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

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
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.PieChart
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.ChipRow
import io.github.enricof64.eri.brainshell.sections.Money
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.Accounts
import io.github.enricof64.eri.finance.Allocation
import io.github.enricof64.eri.finance.PortfolioController
import io.github.enricof64.eri.ui.components.ChartPalette
import io.github.enricof64.eri.ui.components.DonutChart
import io.github.enricof64.eri.ui.components.DonutSlice
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Portafoglio» (SPEC §907): the accounts by group with the liabilities, the allocation ring, and the detail of one account (an
 * investment account or a bank account) in place of the list, with the back gesture.
 */
@Composable
internal fun FinancePortfolioScreen(controller: PortfolioController, modifier: Modifier = Modifier) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    val detail = ui.detail
    if (detail != null) {
        PlatformBackHandler(onBack = controller::close)
        AccountDetailScreen(detail, controller, modifier)
        return
    }
    Column(
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = Space.margin),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        FinanceLoadBox(ui.accounts, onRetry = controller::reload) { accounts -> AccountsCard(accounts, controller::open) }
        FinanceLoadBox(ui.allocation, onRetry = controller::reload) { allocation ->
            AllocationCard(allocation, ui.dimension, controller::setDimension)
        }
        Spacer(Modifier.height(Space.xxl * 2))
    }
}

@Composable
private fun AccountsCard(accounts: Accounts, onOpen: (AccountSummary) -> Unit) {
    val c = BrainTheme.colors
    val groups = FinanceView.groupAccounts(accounts.accounts)
    val liabilities = FinanceView.liabilities(accounts.accounts)
    val none = stringResource(Res.string.fin_pf_nogroup)
    SectionCard(stringResource(Res.string.fin_pf_title), Icons.Rounded.AccountBalance, c.amber) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            groups.forEach { g ->
                GroupHeader(g.group.ifBlank { none }, FinanceFmt.money(g.total, accounts.meta.currency), c.t1)
                g.accounts.forEach { AccountRow(it, onOpen) }
            }
            if (liabilities.isNotEmpty()) {
                val owed = liabilities.sumOf { kotlin.math.abs(it.value) }
                GroupHeader(stringResource(Res.string.fin_pf_liabilities), FinanceFmt.money(-owed, accounts.meta.currency), c.rose)
                liabilities.forEach { AccountRow(it, onOpen) }
            }
            BasisLine(accounts.basis)
        }
    }
}

@Composable
private fun GroupHeader(title: String, total: String, tone: androidx.compose.ui.graphics.Color) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
        Text(total, style = BrainType.label, color = tone)
    }
}

@Composable
private fun AccountRow(a: AccountSummary, onOpen: (AccountSummary) -> Unit) {
    val c = BrainTheme.colors
    val openable = FinanceView.openable(a.kind)
    val sub = when (a.kind) {
        "investment" -> stringResource(Res.string.fin_pf_open_investment)
        "bank" -> stringResource(Res.string.fin_pf_open_bank)
        else -> ""
    }
    val subtitle = listOfNotNull(a.institution?.takeIf { it.isNotBlank() }, sub.takeIf { it.isNotEmpty() }, if (a.asOf == null) stringResource(Res.string.fin_pf_noasof) else null).joinToString(" · ")
    val click = if (openable) Modifier.clickable(role = Role.Button) { onOpen(a) } else Modifier
    Row(Modifier.fillMaxWidth().then(click).padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        InitialsCircle(a.institution ?: a.name)
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(a.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (subtitle.isNotEmpty()) Text(subtitle, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        Text(FinanceFmt.money(a.value, a.currency), style = BrainType.body, color = if (a.value < 0) c.rose else c.t1)
        if (openable) Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
    }
}

@Composable
private fun AllocationCard(allocation: Allocation, dimension: String, onDimension: (String) -> Unit) {
    val c = BrainTheme.colors
    val currency = allocation.meta.currency
    val dimLabels = FinanceView.ALLOCATION_DIMENSIONS.associateWith { allocDimLabel(it) }
    val dim = allocDimLabel(dimension)
    val chart = stringResource(Res.string.fin_alloc_chart, dim)
    val slices = allocation.slices.filter { it.value > 0.0 }
    SectionCard(stringResource(Res.string.fin_alloc_title), Icons.Rounded.PieChart, c.lilac) {
        ChipRow(
            FinanceView.ALLOCATION_DIMENSIONS, dimension, { dimLabels.getValue(it) }, { it?.let(onDimension) },
            allLabel = null, gutter = 0.dp,
        )
        Spacer(Modifier.height(Space.md))
        if (slices.isEmpty()) {
            NotAvailableHint()
        } else {
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                DonutChart(
                    slices.mapIndexed { i, s -> DonutSlice(s.value, ChartPalette.colorAt(i)) },
                    centerTitle = stringResource(Res.string.fin_alloc_total), centerValue = FinanceFmt.money(allocation.total, currency),
                    description = chart,
                )
            }
            Spacer(Modifier.height(Space.md))
            slices.forEachIndexed { i, s ->
                Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(10.dp).clip(CircleShape).background(ChartPalette.colorAt(i)))
                    Spacer(Modifier.width(Space.sm))
                    Text(s.label, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    Text(Money.pct(s.ratio * 100).removePrefix("+"), style = BrainType.meta, color = c.t3)
                    Spacer(Modifier.width(Space.md))
                    Text(FinanceFmt.money(s.value, currency), style = BrainType.label, color = c.t1)
                }
            }
            ChartDataTable(
                rows = slices.map { it.label to (Money.pct(it.ratio * 100).removePrefix("+") + " · " + FinanceFmt.money(it.value, currency)) },
                headerLeft = stringResource(Res.string.fin_col_name),
                headerRight = stringResource(Res.string.fin_col_share),
            )
            allocation.coverageRatio?.takeIf { it < 0.999 }?.let { r ->
                Text(
                    stringResource(Res.string.fin_alloc_coverage, Money.pct(r * 100).removePrefix("+")),
                    style = BrainType.meta, color = c.amber, modifier = Modifier.padding(top = Space.xs),
                )
            }
        }
        BasisLine(allocation.basis)
    }
}
