// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.Avail
import io.github.enricof64.eri.finance.Dividend
import io.github.enricof64.eri.finance.FinanceCapability
import io.github.enricof64.eri.finance.InvestmentAccount
import io.github.enricof64.eri.finance.Lot
import io.github.enricof64.eri.finance.Movement
import io.github.enricof64.eri.finance.Position
import io.github.enricof64.eri.finance.Returns
import io.github.enricof64.eri.finance.lotsAvail
import io.github.enricof64.eri.finance.supports
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.components.BrainCard
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

// One investment account: the header (value, unrealised gain, basis), one row of chips for the block, and the block itself. Everything
// comes from the read contract (`accounts/{id}/investment`); no return is computed here, a missing figure is a dash, and no amount is logged.

private val PERIODS = listOf("1M", "3M", "6M", "1Y", "ALL")

/** The lazy items of an investment account: the long blocks (movements, dividends) compose only the rows on screen. */
internal fun LazyListScope.investmentItems(inv: InvestmentAccount, section: InvSection, onSection: (InvSection) -> Unit, period: String, onPeriod: (String) -> Unit, style: NumberStyle) {
    val cur = inv.meta.currency
    item { InvestmentHeader(inv, style) }
    item {
        ChipChoice(InvSection.entries, section, { sectionLabel(it) }, onSection)
    }
    when (section) {
        InvSection.POSITIONS -> positionItems(inv, style)
        InvSection.PERFORMANCE -> item { PerformanceCard(inv.returns, cur, period, onPeriod, style) }
        InvSection.LOTS -> lotItems(inv, cur, style)
        InvSection.MOVEMENTS -> movementItems(inv, style)
        InvSection.DIVIDENDS -> dividendItems(inv, cur, style)
    }
}

@Composable
private fun sectionLabel(s: InvSection): String = stringResource(
    when (s) {
        InvSection.POSITIONS -> Res.string.invd_sec_positions
        InvSection.PERFORMANCE -> Res.string.invd_sec_performance
        InvSection.LOTS -> Res.string.invd_sec_lots
        InvSection.MOVEMENTS -> Res.string.invd_sec_movements
        InvSection.DIVIDENDS -> Res.string.invd_sec_dividends
    },
)

@Composable
private fun InvestmentHeader(inv: InvestmentAccount, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = inv.account.currency
    BrainCard {
        Text(inv.account.name, style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.detail_value), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(FinanceFormat.money(inv.account.value, cur, style), style = BrainType.amountHero, color = c.t1)
        val gain = inv.returns.unrealisedGain
        Text(stringResource(Res.string.invd_unrealised), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(InvestmentDetailMath.money(gain, cur, style, signed = true), style = BrainType.amount, color = gainColor(gain))
        BasisLine(inv.basis)
    }
}

/** Rose for a loss; the text colour for the rest, so a gain is not carried by colour alone (its sign is in the text). */
@Composable
private fun gainColor(v: Double?): Color = if (v != null && v < 0) BrainTheme.colors.rose else BrainTheme.colors.t1

// ── positions ──────────────────────────────────────────────────────────────

private fun LazyListScope.positionItems(inv: InvestmentAccount, style: NumberStyle) {
    val cash = inv.account.cash
    item {
        BrainCard {
            Text(stringResource(Res.string.detail_holdings), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
            if (inv.positions.isEmpty()) Text(stringResource(Res.string.invd_positions_empty), style = BrainType.body, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.sm))
            inv.positions.forEachIndexed { i, p ->
                if (i > 0) HorizontalDivider(color = BrainTheme.colors.line)
                PositionRow(p, inv.meta.currency, style)
            }
        }
    }
    if (cash != null) item {
        val c = BrainTheme.colors
        val cur = inv.account.currency
        BrainCard {
            val text = FinanceFormat.money(cash, cur, style)
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).describe(stringResource(Res.string.invd_cash) + ": " + text), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.invd_cash), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                Text(text, style = BrainType.amount, color = c.t1, maxLines = 1)
            }
        }
    }
}

@Composable
private fun PositionRow(p: Position, fallbackCurrency: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = p.currency.ifBlank { fallbackCurrency }
    val name = p.name.ifBlank { p.symbol }
    val value = FinanceFormat.money(p.value, cur, style)
    val weight = InvestmentDetailMath.weight(p.weight, style)
    val gain = InvestmentDetailMath.money(p.gain, cur, style, signed = true)
    val gainPct = InvestmentDetailMath.ratio(p.gainRatio, style)
    val spoken = stringResource(Res.string.invd_position_desc, name, p.symbol, weight, value, gain, gainPct)
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = Space.sm).describe(spoken), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(stringResource(Res.string.invd_position_sub, p.symbol, weight), style = BrainType.meta, color = c.t3)
        }
        Column(horizontalAlignment = Alignment.End) {
            Text(value, style = BrainType.amount, color = c.t1, maxLines = 1)
            Text("$gain · $gainPct", style = BrainType.meta, color = gainColor(p.gain), maxLines = 1)
        }
    }
}

// ── performance ────────────────────────────────────────────────────────────

/** The two returns side by side, each under its own label, never merged; a figure not given is a dash; with neither, one honest line. */
@Composable
private fun PerformanceCard(r: Returns, cur: String, period: String, onPeriod: (String) -> Unit, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.invd_sec_performance), style = BrainType.cardTitle, color = c.t1)
        Segmented(PERIODS, period.takeIf { it in PERIODS } ?: "ALL", { periodLabel(it) }, onPeriod, Modifier.fillMaxWidth().padding(top = Space.sm))
        if (!InvestmentDetailMath.hasAnyReturn(r)) {
            Text(stringResource(Res.string.invd_perf_none), style = BrainType.body, color = c.t2, modifier = Modifier.padding(top = Space.md))
        } else {
            Row(Modifier.fillMaxWidth().padding(top = Space.md), horizontalArrangement = Arrangement.spacedBy(Space.md)) {
                ReturnColumn(
                    title = InvestmentDetailMath.customLabel(r.twrLabel, "time-weighted") ?: stringResource(Res.string.invd_twr),
                    hint = stringResource(Res.string.invd_twr_hint), total = r.twr, annual = r.twrAnnualised, style = style, modifier = Modifier.weight(1f),
                )
                ReturnColumn(
                    title = InvestmentDetailMath.customLabel(r.mwrLabel, "money-weighted") ?: stringResource(Res.string.invd_mwr),
                    hint = stringResource(Res.string.invd_mwr_hint), total = null, annual = r.mwrAnnualised, style = style, modifier = Modifier.weight(1f),
                )
            }
        }
        HorizontalDivider(color = c.line, modifier = Modifier.padding(vertical = Space.sm))
        PerfLine(stringResource(Res.string.invd_unrealised), InvestmentDetailMath.money(r.unrealisedGain, cur, style, signed = true))
        PerfLine(stringResource(Res.string.invd_realised), InvestmentDetailMath.money(r.realisedGain, cur, style, signed = true))
        PerfLine(stringResource(Res.string.invd_dividends), InvestmentDetailMath.money(r.dividends, cur, style))
        PerfLine(stringResource(Res.string.invd_fees), InvestmentDetailMath.money(r.fees, cur, style))
        val who = when (InvestmentDetailMath.source(r)) {
            ReturnSource.PROVIDER -> stringResource(Res.string.invd_src_provider)
            ReturnSource.COMPUTED -> stringResource(Res.string.invd_src_computed)
            ReturnSource.OTHER -> stringResource(Res.string.invd_src_other, r.source)
            ReturnSource.NONE -> stringResource(Res.string.invd_src_none)
        }
        Text(who, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        r.notes.filter { it.isNotBlank() }.forEach { Text(it, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs)) }
    }
}

@Composable
private fun ReturnColumn(title: String, hint: String, total: Double?, annual: Double?, style: NumberStyle, modifier: Modifier) {
    val c = BrainTheme.colors
    val totalText = InvestmentDetailMath.ratio(total, style)
    val annualText = InvestmentDetailMath.ratio(annual, style)
    val spoken = stringResource(Res.string.invd_return_desc, title, totalText, annualText, hint)
    Column(modifier.describe(spoken)) {
        Text(title, style = BrainType.overline, color = c.t3)
        Text(hint, style = BrainType.meta, color = c.t3)
        Text(stringResource(Res.string.invd_period_return), style = BrainType.meta, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        Text(totalText, style = BrainType.amount, color = c.t1)
        Text(stringResource(Res.string.invd_yearly), style = BrainType.meta, color = c.t2, modifier = Modifier.padding(top = Space.xs))
        Text(annualText, style = BrainType.amount, color = c.t1)
    }
}

@Composable
private fun PerfLine(label: String, value: String) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().heightIn(min = 40.dp).describe("$label: $value"), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = BrainType.body, color = c.t2, modifier = Modifier.weight(1f))
        Text(value, style = BrainType.amount, color = c.t1, maxLines = 1)
    }
}

// ── lots ───────────────────────────────────────────────────────────────────

private fun LazyListScope.lotItems(inv: InvestmentAccount, cur: String, style: NumberStyle) {
    when (val a = inv.lotsAvail()) {
        is Avail.NotAvailable -> item { NoteCard(Res.string.invd_sec_lots, Res.string.invd_lots_na) }
        is Avail.Value -> if (a.value.isEmpty()) item { NoteCard(Res.string.invd_sec_lots, Res.string.invd_lots_empty) }
        else item {
            BrainCard {
                Text(stringResource(Res.string.invd_sec_lots), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                a.value.sortedBy { it.opened }.forEachIndexed { i, l ->
                    if (i > 0) HorizontalDivider(color = BrainTheme.colors.line)
                    LotRow(l, cur, style)
                }
            }
        }
    }
}

@Composable
private fun LotRow(l: Lot, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    val detail = stringResource(Res.string.invd_lot_detail, InvestmentDetailMath.quantity(l.quantity, style), FinanceFormat.money(l.unitCost, cur, style, cents = true))
    val opened = stringResource(Res.string.invd_lot_opened, date(l.opened))
    Column(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = Space.sm).describe("${l.symbol}, $detail, $opened")) {
        Text(l.symbol, style = BrainType.body, color = c.t1)
        Text(detail, style = BrainType.meta, color = c.t2)
        Text(opened, style = BrainType.meta, color = c.t3)
    }
}

@Composable
private fun NoteCard(title: StringResource, body: StringResource) {
    BrainCard {
        Text(stringResource(title), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
        Text(stringResource(body), style = BrainType.body, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.sm))
    }
}

// ── movements ──────────────────────────────────────────────────────────────

private fun LazyListScope.movementItems(inv: InvestmentAccount, style: NumberStyle) {
    item { Text(stringResource(Res.string.invd_sec_movements), style = BrainType.cardTitle, color = BrainTheme.colors.t1, modifier = Modifier.padding(horizontal = Space.xs)) }
    if (inv.movements.isEmpty()) {
        item { NoteCard(Res.string.invd_sec_movements, if (inv.meta.supports(FinanceCapability.MOVEMENTS)) Res.string.invd_mv_empty else Res.string.invd_mv_na) }
        return
    }
    val rows = inv.movements.sortedByDescending { it.date }
    items(rows, key = { it.id }) { m -> BrainCard { MovementRow(m, style) } }
}

@Composable
private fun movementTypeLabel(type: String): String {
    val res = when (InvestmentDetailMath.kind(type)) {
        MovementKind.PURCHASE -> Res.string.invd_mv_purchase
        MovementKind.SALE -> Res.string.invd_mv_sale
        MovementKind.DIVIDEND -> Res.string.invd_mv_dividend
        MovementKind.DEPOSIT -> Res.string.invd_mv_deposit
        MovementKind.WITHDRAWAL -> Res.string.invd_mv_withdrawal
        MovementKind.FEE -> Res.string.invd_mv_fee
        MovementKind.INTEREST -> Res.string.invd_mv_interest
        MovementKind.TAX -> Res.string.invd_mv_tax
        MovementKind.TRANSFER -> Res.string.invd_mv_transfer
        null -> return InvestmentDetailMath.unknownType(type)
    }
    return stringResource(res)
}

@Composable
private fun MovementRow(m: Movement, style: NumberStyle) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    val type = movementTypeLabel(m.type)
    val amount = FinanceFormat.money(m.amount, m.currency, style, cents = true)
    val what = listOfNotNull(
        m.symbol.takeIf { it.isNotBlank() },
        m.quantity?.let { q -> stringResource(Res.string.invd_mv_qty, InvestmentDetailMath.quantity(q, style)) },
    ).joinToString(" · ")
    val fee = if (m.fee > 0.0) stringResource(Res.string.invd_mv_fee_line, FinanceFormat.money(m.fee, m.currency, style, cents = true)) else null
    val sub = listOfNotNull(date(m.date), fee).joinToString(" · ")
    val spoken = listOf(type, what, sub, amount).filter { it.isNotBlank() }.joinToString(", ")
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).describe(spoken), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(type, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (what.isNotEmpty()) Text(what, style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(sub, style = BrainType.meta, color = c.t3, maxLines = 1)
        }
        Text(amount, style = BrainType.amount, color = c.t1, maxLines = 1)
    }
}

// ── dividends ──────────────────────────────────────────────────────────────

private fun LazyListScope.dividendItems(inv: InvestmentAccount, cur: String, style: NumberStyle) {
    if (inv.dividends.isEmpty()) {
        item { NoteCard(Res.string.invd_sec_dividends, if (inv.meta.supports(FinanceCapability.DIVIDENDS)) Res.string.invd_div_empty else Res.string.invd_div_na) }
        return
    }
    item { DividendSummary(inv.dividends, cur, style) }
    val rows = InvestmentDetailMath.newestFirst(inv.dividends)
    item {
        BrainCard {
            rows.forEachIndexed { i, d ->
                if (i > 0) HorizontalDivider(color = BrainTheme.colors.line)
                DividendRow(d, cur, style)
            }
        }
    }
}

@Composable
private fun DividendSummary(all: List<Dividend>, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    val bars = InvestmentDetailMath.barPayments(all)
    var table by rememberSaveable { mutableStateOf(false) }
    val total = FinanceFormat.money(InvestmentDetailMath.total(all), cur, style)
    val summary = stringResource(Res.string.invd_div_desc, bars.size, date(bars.first().date), date(bars.last().date), total, FinanceFormat.money(bars.maxOf { it.amount }, cur, style))
    BrainCard {
        Text(stringResource(Res.string.invd_div_total), style = BrainType.overline, color = c.t3)
        Text(total, style = BrainType.amountHero, color = c.t1)
        DividendBars(InvestmentDetailMath.barFractions(bars, LocalAmountsHidden.current), summary, c.aqua, Modifier.padding(top = Space.sm))
        Text(
            stringResource(if (table) Res.string.invd_table_hide else Res.string.invd_table_show), style = BrainType.label, color = c.t1,
            modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable { table = !table }.semantics { role = Role.Button }.padding(vertical = Space.sm),
        )
        if (table) bars.forEachIndexed { i, d ->
            if (i > 0) HorizontalDivider(color = c.line)
            DividendRow(d, cur, style)
        }
    }
}

@Composable
private fun DividendRow(d: Dividend, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    val amount = FinanceFormat.money(d.amount, cur, style, cents = true)
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).describe("${date(d.date)}, ${d.symbol}, $amount"), verticalAlignment = Alignment.CenterVertically) {
        Text(date(d.date), style = BrainType.body, color = c.t2, modifier = Modifier.weight(1f))
        Text(d.symbol, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(end = Space.md))
        Text(amount, style = BrainType.amount, color = c.t1, maxLines = 1)
    }
}

/** One bar per payment, oldest first, on one scale; a screen reader gets [summary] (the figures are in the table and the list). */
@Composable
private fun DividendBars(fractions: List<Float>, summary: String, color: Color, modifier: Modifier = Modifier) {
    Canvas(modifier.fillMaxWidth().height(72.dp).semantics { contentDescription = summary }) {
        if (fractions.isEmpty()) return@Canvas
        val slot = size.width / fractions.size
        val bar = (slot * 0.6f).coerceAtMost(20.dp.toPx())
        fractions.forEachIndexed { i, f ->
            val h = (size.height * f).coerceAtLeast(2.dp.toPx())
            drawRoundRect(color, Offset(slot * i + (slot - bar) / 2f, size.height - h), Size(bar, h), CornerRadius(3.dp.toPx()))
        }
    }
}
