// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material3.Icon
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.Allocation
import io.github.enricof64.eri.finance.AttentionCard
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Goal
import io.github.enricof64.eri.finance.Mover
import io.github.enricof64.eri.finance.Overview
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// The cards of the Overview that come after the net-worth history: what needs attention, the allocation, the goals, the movers. Goals,
// movers and attention come from the `overview` read the headline already made (no extra request); the allocation is the portfolio read.
// A card with nothing to show is left out, never drawn empty or as zero.

internal val ALLOCATION_DIMENSIONS = listOf("class", "type", "asset")
private const val ALLOCATION_ROWS = 5

@Composable
internal fun OverviewCards(session: FinanceSession, investmentsTab: Boolean = false, onOpenInvestments: () -> Unit = {}) {
    val today by session.today.state.collectAsState()
    val ov = (today.overview as? FinanceLoad.Ready<Overview>)?.data
    if (ov != null) AttentionCards(ov.attention)
    // the allocation lives in the Investments tab when there is one; without it (a server that has no investments tab) it stays here, never lost
    if (investmentsTab) InvestmentsEntryCard(session, onOpenInvestments) else AllocationCard(session)
    if (ov != null) {
        GoalsCard(ov.goals, ov.meta.currency)
        val movers = ov.movers
        if (movers != null && (movers.best.isNotEmpty() || movers.worst.isNotEmpty())) MoversCard(movers.best, movers.worst, ov.meta.currency)
    }
}

// ── attention ──────────────────────────────────────────────────────────────

@Composable
private fun severityLabel(severity: String): String = stringResource(
    when (severity) {
        "alert" -> Res.string.sev_alert
        "warn" -> Res.string.sev_warn
        else -> Res.string.sev_info
    },
)

@Composable
internal fun AttentionCards(cards: List<AttentionCard>) {
    if (cards.isEmpty()) return
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.attention_title), style = BrainType.cardTitle, color = c.t1)
        cards.forEachIndexed { i, card ->
            if (i > 0) HorizontalDivider(color = c.line, modifier = Modifier.padding(vertical = Space.sm))
            val tone = when (card.severity) {
                "alert" -> c.rose
                "warn" -> c.amber
                else -> c.t3
            }
            val sev = severityLabel(card.severity)
            Column(Modifier.fillMaxWidth().padding(top = Space.sm).describe(listOf(sev, card.title, card.detail).filter { it.isNotBlank() }.joinToString(". "))) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Spacer(Modifier.size(8.dp).clip(CircleShape).background(tone))
                    Spacer(Modifier.width(Space.sm))
                    Text(sev, style = BrainType.overline, color = tone)
                }
                Text(card.title, style = BrainType.body, color = c.t1)
                if (card.detail.isNotBlank()) Text(card.detail, style = BrainType.bodySmall, color = c.t2)
                card.since?.takeIf { it.isNotBlank() }?.let { Text(stringResource(Res.string.attention_since, it), style = BrainType.meta, color = c.t3) }
            }
        }
    }
}

// ── allocation ─────────────────────────────────────────────────────────────

@Composable
private fun dimensionLabel(d: String): String = stringResource(
    when (d) {
        "type" -> Res.string.alloc_dim_type
        "asset" -> Res.string.alloc_dim_asset
        else -> Res.string.alloc_dim_class
    },
)

@Composable
internal fun AllocationCard(session: FinanceSession) {
    LaunchedEffect(session) { session.portfolio.start() }
    val state by session.portfolio.state.collectAsState()
    val style = rememberNumberStyle()
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.alloc_title), style = BrainType.cardTitle, color = c.t1)
        ChipChoice(ALLOCATION_DIMENSIONS, state.dimension, { dimensionLabel(it) }, session.portfolio::setDimension, Modifier.padding(vertical = Space.xs))
        LoadBox(state.allocation, onRetry = session.portfolio::reload) { a: Allocation ->
            val other = stringResource(Res.string.alloc_other)
            val rows = OverviewMath.allocationRows(a.slices, ALLOCATION_ROWS, other)
            if (rows.isEmpty()) {
                Text(stringResource(Res.string.alloc_none), style = BrainType.bodySmall, color = c.t2)
            } else {
                val palette = listOf(c.aqua, c.amber, c.lilac, c.rose, c.t2, c.t3)
                val colors = rows.indices.map { palette[it % palette.size] }
                val summary = stringResource(Res.string.alloc_desc, dimensionLabel(state.dimension), rows.joinToString(", ") { it.label + " " + ChartMath.percent(it.ratio, style) })
                Row(verticalAlignment = Alignment.CenterVertically) {
                    DonutChart(OverviewMath.shares(rows), colors, summary, Modifier.size(112.dp))
                    Spacer(Modifier.width(Space.lg))
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.alloc_total), style = BrainType.overline, color = c.t3)
                        Text(FinanceFormat.money(a.total, a.meta.currency, style), style = BrainType.cardTitle, color = c.t1)
                    }
                }
                rows.forEachIndexed { i, r ->
                    if (i > 0) HorizontalDivider(color = c.line)
                    Row(Modifier.fillMaxWidth().padding(vertical = Space.sm).describe(r.label + " " + FinanceFormat.money(r.value, a.meta.currency, style) + " " + ChartMath.percent(r.ratio, style)), verticalAlignment = Alignment.CenterVertically) {
                        Spacer(Modifier.size(10.dp).clip(CircleShape).background(colors[i]))
                        Spacer(Modifier.width(Space.md))
                        Text(r.label, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                        Text(FinanceFormat.money(r.value, a.meta.currency, style), style = BrainType.amount, color = c.t1, maxLines = 1)
                        Text(ChartMath.percent(r.ratio, style), style = BrainType.meta, color = c.t3, modifier = Modifier.width(52.dp).padding(start = Space.sm), maxLines = 1)
                    }
                }
                if (OverviewMath.partialCoverage(a.coverageRatio)) {
                    Text(stringResource(Res.string.alloc_coverage, ChartMath.percent(a.coverageRatio ?: 0.0, style)), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
                }
                BasisLine(a.basis)
            }
        }
    }
}

/** A ring cut in arcs of [shares] (0..1, clockwise from the top), one colour each; the list beside it carries the same figures. */
@Composable
internal fun DonutChart(shares: List<Float>, colors: List<Color>, summary: String, modifier: Modifier = Modifier) {
    val track = BrainTheme.colors.s3
    Canvas(modifier.semantics { contentDescription = summary }) {
        val stroke = 16.dp.toPx()
        val inset = stroke / 2f
        val box = Size(size.width - stroke, size.height - stroke)
        val topLeft = Offset(inset, inset)
        drawArc(track, 0f, 360f, false, topLeft, box, style = Stroke(stroke))
        val gap = if (shares.count { it > 0f } > 1) 2f else 0f
        var start = -90f
        shares.forEachIndexed { i, s ->
            val sweep = s * 360f
            if (sweep > gap) drawArc(colors[i], start + gap / 2f, sweep - gap, false, topLeft, box, style = Stroke(stroke))
            start += sweep
        }
    }
}

// ── goals ──────────────────────────────────────────────────────────────────

@Composable
private fun GoalsCard(goals: List<Goal>, currency: String) {
    if (goals.isEmpty()) return
    val style = rememberNumberStyle()
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.goals_title), style = BrainType.cardTitle, color = c.t1)
        goals.forEachIndexed { i, g ->
            if (i > 0) HorizontalDivider(color = c.line, modifier = Modifier.padding(top = Space.sm))
            val status = when {
                g.achieved -> stringResource(Res.string.goal_achieved)
                g.onTrack == true -> stringResource(Res.string.goal_on_track)
                g.onTrack == false -> stringResource(Res.string.goal_behind)
                else -> ""
            }
            val figures = stringResource(Res.string.goal_of, FinanceFormat.money(g.current, currency, style), FinanceFormat.money(g.target, currency, style))
            val pct = ChartMath.percent(g.progress, style)
            Column(Modifier.fillMaxWidth().padding(top = Space.sm).describe(listOf(g.name, pct, figures, status).filter { it.isNotBlank() }.joinToString(", "))) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(g.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    Text(pct, style = BrainType.label, color = c.t1)
                }
                ShareBar(g.progress.toFloat(), if (g.onTrack == false) c.amber else c.aqua, Modifier.padding(vertical = Space.xs))
                Text(figures, style = BrainType.meta, color = c.t2)
                val tail = listOfNotNull(status.takeIf { it.isNotEmpty() }, g.targetDate?.takeIf { it.isNotBlank() }?.let { stringResource(Res.string.goal_by, it) }).joinToString(" · ")
                if (tail.isNotEmpty()) Text(tail, style = BrainType.meta, color = c.t3)
            }
        }
    }
}

// ── movers ─────────────────────────────────────────────────────────────────

@Composable
internal fun MoversCard(best: List<Mover>, worst: List<Mover>, currency: String) {
    val style = rememberNumberStyle()
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.movers_title), style = BrainType.cardTitle, color = c.t1)
        MoverGroup(stringResource(Res.string.movers_best), best, currency, style, c.aqua)
        MoverGroup(stringResource(Res.string.movers_worst), worst, currency, style, c.rose)
    }
}

@Composable
private fun MoverGroup(title: String, items: List<Mover>, currency: String, style: NumberStyle, tone: Color) {
    if (items.isEmpty()) return
    val c = BrainTheme.colors
    Text(title, style = BrainType.overline, color = tone, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
    items.forEachIndexed { i, m ->
        if (i > 0) HorizontalDivider(color = c.line)
        val change = FinanceFormat.signed(m.changeAbs, currency, style, cents = false) + (m.changeRatio?.let { " (" + (if (it < 0) FinanceFormat.MINUS else "+") + ChartMath.percent(kotlin.math.abs(it), style) + ")" } ?: "")
        val name = m.name.ifBlank { m.symbol }
        Row(Modifier.fillMaxWidth().padding(vertical = Space.sm).describe("$name, $change"), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (m.name.isNotBlank()) Text(m.symbol, style = BrainType.meta, color = c.t3)
            }
            Text(change, style = BrainType.label, color = c.t1, maxLines = 1)
        }
    }
}

// ── entry to the Investments tab ───────────────────────────────────────────

/** One line on the Overview: what is invested and a way in. No return is computed here: only the sum of the investment accounts the server lists. */
@Composable
private fun InvestmentsEntryCard(session: FinanceSession, onOpen: () -> Unit) {
    LaunchedEffect(session) { session.portfolio.start() }
    val state by session.portfolio.state.collectAsState()
    val style = rememberNumberStyle()
    val c = BrainTheme.colors
    val total = (state.accounts as? FinanceLoad.Ready<io.github.enricof64.eri.finance.Accounts>)?.data?.let { InvestmentsMath.invested(it.accounts) }
    val value = total?.let { FinanceFormat.money(it.first, it.second, style) }
    val name = stringResource(Res.string.tab_investments)
    val label = if (value != null) stringResource(Res.string.inv_card_desc, value) else stringResource(Res.string.inv_card_open)
    BrainCard(Modifier.semantics(mergeDescendants = true) { contentDescription = label }, onClick = onOpen, onClickLabel = stringResource(Res.string.inv_card_open)) {
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(name, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            if (value != null) Text(value, style = BrainType.amount, color = c.t1, maxLines = 1)
            Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = c.t3)
        }
    }
}
