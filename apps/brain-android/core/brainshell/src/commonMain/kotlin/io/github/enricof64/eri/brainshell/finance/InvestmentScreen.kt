// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ShowChart
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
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
import io.github.enricof64.eri.brainshell.sections.DetailTopBar
import io.github.enricof64.eri.brainshell.sections.Money
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.finance.AccountDetailUi
import io.github.enricof64.eri.finance.Avail
import io.github.enricof64.eri.finance.FINANCE_PERIODS
import io.github.enricof64.eri.finance.InvestmentAccount
import io.github.enricof64.eri.finance.PortfolioController
import io.github.enricof64.eri.finance.hasMwr
import io.github.enricof64.eri.finance.hasTwr
import io.github.enricof64.eri.finance.lotsAvail
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

private enum class InvTab { POSITIONS, PERFORMANCE, LOTS, MOVEMENTS, DIVIDENDS }

/** The open account of the Portfolio: the top bar with the way back, then an investment or a bank account. */
@Composable
internal fun AccountDetailScreen(detail: AccountDetailUi, controller: PortfolioController, modifier: Modifier = Modifier) {
    Column(modifier) {
        DetailTopBar(stringResource(Res.string.fin_back), wide = false, onBack = controller::close)
        if (detail.kind == "investment") InvestmentDetail(detail, controller) else BankDetail(detail, controller)
    }
}

@Composable
private fun InvestmentDetail(detail: AccountDetailUi, controller: PortfolioController) {
    var tab by rememberSaveable(detail.accountId) { mutableStateOf(InvTab.POSITIONS.name) }
    Column(
        Modifier.verticalScroll(rememberScrollState()).padding(horizontal = Space.margin),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        FinanceLoadBox(detail.investment, onRetry = controller::reload) { inv ->
            InvestmentHeader(inv)
            val labels = mapOf(
                InvTab.POSITIONS to stringResource(Res.string.fin_inv_tab_positions), InvTab.PERFORMANCE to stringResource(Res.string.fin_inv_tab_performance),
                InvTab.LOTS to stringResource(Res.string.fin_inv_tab_lots), InvTab.MOVEMENTS to stringResource(Res.string.fin_inv_tab_movements),
                InvTab.DIVIDENDS to stringResource(Res.string.fin_inv_tab_dividends),
            )
            ChipRow(InvTab.entries, InvTab.valueOf(tab), { labels.getValue(it) }, { it?.let { t -> tab = t.name } }, allLabel = null, gutter = 0.dp)
            when (InvTab.valueOf(tab)) {
                InvTab.POSITIONS -> PositionsCard(inv)
                InvTab.PERFORMANCE -> PerformanceCard(inv, detail.period, controller::setPeriod)
                InvTab.LOTS -> LotsCard(inv)
                InvTab.MOVEMENTS -> MovementsCard(inv)
                InvTab.DIVIDENDS -> DividendsCard(inv)
            }
        }
        Spacer(Modifier.height(Space.xxl * 2))
    }
}

@Composable
private fun InvestmentHeader(inv: InvestmentAccount) {
    val c = BrainTheme.colors
    val a = inv.account
    SectionCard(a.name, Icons.AutoMirrored.Rounded.ShowChart, c.aqua) {
        Text(listOfNotNull(a.institution, kindLabel("investment")).joinToString(" · "), style = BrainType.meta, color = c.t3)
        Spacer(Modifier.height(Space.xs))
        Text(
            FinanceFmt.money(a.value, a.currency),
            style = BrainType.bigNumber.copy(fontSize = 32.sp, lineHeight = 34.sp, letterSpacing = (-1.1).sp), color = c.t1,
        )
        inv.returns.unrealisedGain?.let { g ->
            Text(
                FinanceFmt.signed(g, a.currency) + " " + stringResource(Res.string.fin_inv_unrealised),
                style = BrainType.meta, color = if (g >= 0) c.aqua else c.rose,
            )
        }
        BasisLine(inv.basis)
    }
}

@Composable
private fun PositionsCard(inv: InvestmentAccount) {
    val c = BrainTheme.colors
    val currency = inv.meta.currency
    SectionCard(stringResource(Res.string.fin_inv_tab_positions), Icons.AutoMirrored.Rounded.ShowChart, c.aqua) {
        if (inv.positions.isEmpty()) { Text(stringResource(Res.string.fin_inv_nopositions), style = BrainType.bodySmall, color = c.t2); return@SectionCard }
        val weight = stringResource(Res.string.fin_col_weight)
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            inv.positions.forEach { p ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    InitialsCircle(p.name.ifBlank { p.symbol })
                    Spacer(Modifier.width(Space.md))
                    Column(Modifier.weight(1f)) {
                        Text(p.name.ifBlank { p.symbol }, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text("${p.symbol} · $weight ${Money.pct(p.weight * 100).removePrefix("+")}", style = BrainType.meta, color = c.t3)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(FinanceFmt.money(p.value, p.currency.ifBlank { currency }), style = BrainType.body, color = c.t1)
                        p.gain?.let { g ->
                            Text(
                                FinanceFmt.signed(g, p.currency.ifBlank { currency }) + (p.gainRatio?.let { " (${FinanceFmt.ratio(it)})" } ?: ""),
                                style = BrainType.meta, color = if (g >= 0) c.aqua else c.rose,
                            )
                        }
                    }
                }
            }
            inv.account.cash?.let { cash ->
                Row(Modifier.fillMaxWidth().padding(top = Space.xs)) {
                    Text(stringResource(Res.string.fin_inv_cash), style = BrainType.body, color = c.t2, modifier = Modifier.weight(1f))
                    Text(FinanceFmt.money(cash, currency), style = BrainType.body, color = c.t1)
                }
            }
        }
    }
}

/** The two returns, never merged: the strategy (time-weighted) and the investor (money-weighted), each with its own label. */
@Composable
private fun PerformanceCard(inv: InvestmentAccount, period: String, onPeriod: (String) -> Unit) {
    val c = BrainTheme.colors
    val r = inv.returns
    val currency = inv.meta.currency
    val periodLabels = FINANCE_PERIODS.associateWith { periodShort(it) }
    SectionCard(stringResource(Res.string.fin_perf_title), Icons.AutoMirrored.Rounded.ShowChart, c.lilac) {
        ChipRow(FINANCE_PERIODS, period, { periodLabels.getValue(it) }, { it?.let(onPeriod) }, allLabel = null, gutter = 0.dp)
        Spacer(Modifier.height(Space.md))
        if (!r.hasTwr() && !r.hasMwr()) { NotAvailableHint(); return@SectionCard }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Space.lg)) {
            ReturnBlock(
                label = if (r.twrLabel == "time-weighted") stringResource(Res.string.fin_perf_twr) else r.twrLabel,
                value = r.twr,
                subtext = r.twrAnnualised?.let { stringResource(Res.string.fin_perf_annualised, FinanceFmt.ratio(it)) },
                modifier = Modifier.weight(1f),
            )
            ReturnBlock(
                label = if (r.mwrLabel == "money-weighted") stringResource(Res.string.fin_perf_mwr) else r.mwrLabel,
                value = r.mwrAnnualised,
                subtext = r.mwrAnnualised?.let { stringResource(Res.string.fin_perf_annualised_always) },
                modifier = Modifier.weight(1f),
            )
        }
        Spacer(Modifier.height(Space.md))
        r.unrealisedGain?.let { PerfRow(stringResource(Res.string.fin_perf_unrealised), FinanceFmt.signed(it, currency), if (it >= 0) c.aqua else c.rose) }
        r.realisedGain?.let { PerfRow(stringResource(Res.string.fin_perf_realised), FinanceFmt.signed(it, currency), if (it >= 0) c.aqua else c.rose) }
        r.dividends?.let { PerfRow(stringResource(Res.string.fin_perf_dividends), FinanceFmt.money(it, currency), c.aqua) }
        r.fees?.let { PerfRow(stringResource(Res.string.fin_perf_fees), FinanceFmt.money(-kotlin.math.abs(it), currency), c.rose) }
        Spacer(Modifier.height(Space.sm))
        Text(
            stringResource(Res.string.fin_perf_explain) + " " + stringResource(if (r.source == "computed") Res.string.fin_perf_computed else Res.string.fin_perf_provider),
            style = BrainType.meta, color = c.t3,
        )
        r.notes.forEach { Text(it, style = BrainType.meta, color = c.t3) }
    }
}

@Composable
private fun ReturnBlock(label: String, value: Double?, subtext: String?, modifier: Modifier) {
    val c = BrainTheme.colors
    Column(modifier) {
        Text(label, style = BrainType.overline, color = c.t3)
        Text(
            value?.let { FinanceFmt.ratio(it) } ?: "—", style = BrainType.bigNumber.copy(fontSize = 26.sp, lineHeight = 28.sp),
            color = if (value == null) c.t3 else if (value >= 0) c.aqua else c.rose,
        )
        subtext?.let { Text(it, style = BrainType.meta, color = c.t3) }
    }
}

@Composable
private fun PerfRow(label: String, value: String, tone: androidx.compose.ui.graphics.Color) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
        Text(label, style = BrainType.body, color = c.t2, modifier = Modifier.weight(1f))
        Text(value, style = BrainType.body, color = tone)
    }
}

@Composable
private fun LotsCard(inv: InvestmentAccount) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_inv_tab_lots), Icons.AutoMirrored.Rounded.ShowChart, c.lilac) {
        when (val lots = inv.lotsAvail()) {
            is Avail.NotAvailable -> NotAvailableHint()
            is Avail.Value -> if (lots.value.isEmpty()) {
                Text(stringResource(Res.string.fin_inv_nolots), style = BrainType.bodySmall, color = c.t2)
            } else Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                lots.value.forEach { l ->
                    Row(Modifier.fillMaxWidth()) {
                        Column(Modifier.weight(1f)) {
                            Text(l.symbol, style = BrainType.body, color = c.t1)
                            Text(l.opened, style = BrainType.meta, color = c.t3)
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            Text(units(l.quantity), style = BrainType.body, color = c.t1)
                            Text(stringResource(Res.string.fin_col_cost) + " " + FinanceFmt.money(l.unitCost, inv.meta.currency, cents = true), style = BrainType.meta, color = c.t3)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MovementsCard(inv: InvestmentAccount) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_inv_tab_movements), Icons.AutoMirrored.Rounded.ShowChart, c.amber) {
        if (inv.movements.isEmpty()) { Text(stringResource(Res.string.fin_inv_nomovements), style = BrainType.bodySmall, color = c.t2); return@SectionCard }
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            inv.movements.forEach { m ->
                val what = listOf(movementLabel(m.type), m.symbol).filter { it.isNotBlank() }.joinToString(" · ") + (m.quantity?.let { " · " + units(it) } ?: "")
                val fee = if (m.fee > 0) " · " + stringResource(Res.string.fin_movement_fee_note, FinanceFmt.money(m.fee, m.currency, cents = true)) else ""
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
                    Column(Modifier.weight(1f)) {
                        Text(what, style = BrainType.body, color = c.t1)
                        Text(m.date + fee + (m.note.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""), style = BrainType.meta, color = c.t3)
                    }
                    Text(FinanceFmt.money(m.amount, m.currency, cents = true), style = BrainType.body, color = c.t1)
                }
            }
        }
    }
}

@Composable
private fun DividendsCard(inv: InvestmentAccount) {
    val c = BrainTheme.colors
    val currency = inv.meta.currency
    SectionCard(stringResource(Res.string.fin_inv_tab_dividends), Icons.AutoMirrored.Rounded.ShowChart, c.aqua) {
        if (inv.dividends.isEmpty()) { Text(stringResource(Res.string.fin_inv_nodividends), style = BrainType.bodySmall, color = c.t2); return@SectionCard }
        val total = inv.dividends.sumOf { it.amount }
        val peak = inv.dividends.maxOf { it.amount }.coerceAtLeast(1.0)
        val chart = stringResource(Res.string.fin_div_chart)
        val bar = c.aqua
        Text(FinanceFmt.money(total, currency, cents = true), style = BrainType.bigNumber.copy(fontSize = 26.sp, lineHeight = 28.sp), color = c.aqua)
        Spacer(Modifier.height(Space.sm))
        Canvas(Modifier.fillMaxWidth().height(56.dp).semantics { contentDescription = chart }) {
            val n = inv.dividends.size
            val gap = 4.dp.toPx()
            val w = ((size.width - gap * (n - 1)) / n).coerceAtLeast(2f)
            inv.dividends.forEachIndexed { i, d ->
                val h = (size.height * (d.amount / peak)).toFloat().coerceAtLeast(3.dp.toPx())
                drawRoundRect(bar, Offset(i * (w + gap), size.height - h), Size(w, h), CornerRadius(3.dp.toPx()))
            }
        }
        Spacer(Modifier.height(Space.sm))
        inv.dividends.forEach { d ->
            Row(Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
                Column(Modifier.weight(1f)) {
                    Text(d.symbol, style = BrainType.body, color = c.t1)
                    Text(d.date, style = BrainType.meta, color = c.t3)
                }
                Text(FinanceFmt.money(d.amount, currency, cents = true), style = BrainType.body, color = c.aqua)
            }
        }
        Text(stringResource(Res.string.fin_div_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
}
