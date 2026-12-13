// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.background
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
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.automirrored.rounded.ShowChart
import androidx.compose.material.icons.rounded.SwapVert
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.ChipRow
import io.github.enricof64.eri.brainshell.sections.Pill
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.finance.AttentionCard
import io.github.enricof64.eri.finance.FINANCE_PERIODS
import io.github.enricof64.eri.finance.Goal
import io.github.enricof64.eri.finance.Mover
import io.github.enricof64.eri.finance.Overview
import io.github.enricof64.eri.finance.TodayController
import io.github.enricof64.eri.finance.TodayUi
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.LineChart
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Oggi» (SPEC §906): the total with its basis, the change and the chart for the chosen period, what is stale, what needs the person,
 * the goals, the main movers, and the way to ask the ERI Finance advisor. All of it from ONE read of the contract (`overview`).
 */
@Composable
internal fun FinanceTodayScreen(controller: TodayController, onAsk: (String) -> Unit, modifier: Modifier = Modifier) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    Column(
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = Space.margin),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        FinanceLoadBox(ui.overview, onRetry = controller::reload) { overview ->
            TodayContent(ui, overview, controller, onAsk)
        }
        Spacer(Modifier.height(Space.xxl * 2))
    }
}

@Composable
private fun TodayContent(ui: TodayUi, overview: Overview, controller: TodayController, onAsk: (String) -> Unit) {
    val currency = overview.meta.currency
    HeroCard(ui, overview, controller)
    AttentionSection(FinanceView.attention(overview.attention))
    if (overview.goals.isNotEmpty()) GoalsCard(overview.goals, currency)
    overview.movers?.takeIf { it.best.isNotEmpty() || it.worst.isNotEmpty() }?.let { m ->
        MoversCard(m.best.take(3), m.worst.take(3), currency)
    }
    AdvisorCard(ui.period, onAsk)
}

@Composable
private fun HeroCard(ui: TodayUi, overview: Overview, controller: TodayController) {
    val c = BrainTheme.colors
    val netWorth = overview.netWorth
    val currency = overview.meta.currency
    val headline = ui.headline
    val label = viewLabel(ui.view)
    val viewLabels = TodayController.VIEWS.associateWith { viewShort(it) }
    val periodLabels = FINANCE_PERIODS.associateWith { periodShort(it) }
    SectionCard(label, Icons.AutoMirrored.Rounded.ShowChart, c.aqua) {
        ChipRow(
            TodayController.VIEWS, ui.view, { viewLabels.getValue(it) }, { it?.let(controller::setView) },
            allLabel = null, gutter = 0.dp,
        )
        Spacer(Modifier.height(Space.sm))
        if (headline != null) {
            Text(
                FinanceFmt.money(headline.value, currency),
                style = BrainType.bigNumber.copy(fontSize = 36.sp, lineHeight = 38.sp, letterSpacing = (-1.3).sp),
                color = c.t1,
            )
            BasisLine(headline.basis)
        } else NotAvailableHint()

        val series = remember(netWorth.history, ui.view) { FinanceView.series(netWorth.history, ui.view) }
        // the change of the chosen total over the chosen period; the server's own figure only stands in for the net-worth view
        val change = FinanceView.change(series)
            ?: if (ui.view == "net") netWorth.changeAbs?.let { FinanceView.Change(it, netWorth.changeRatio) } else null
        Spacer(Modifier.height(Space.xs))
        if (change != null) {
            val up = change.abs >= 0
            Pill(
                FinanceFmt.signed(change.abs, currency) + (change.ratio?.let { " (${FinanceFmt.ratio(it)})" } ?: "") + " · " + periodLong(ui.period),
                color = if (up) c.aqua else c.rose,
                icon = if (up) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown,
            )
        } else {
            NotAvailableHint(text = stringResource(Res.string.fin_delta_none))
        }

        Spacer(Modifier.height(Space.md))
        if (series != null) {
            val labels = remember(series, currency) { series.map { "${it.date} · ${FinanceFmt.money(it.value, currency)}" } }
            val description = stringResource(
                Res.string.fin_chart_desc, label, FinanceFmt.money(series.first().value, currency), FinanceFmt.money(series.last().value, currency),
            )
            LineChart(
                series.map { it.value },
                color = if (series.last().value < series.first().value) c.rose else c.aqua,
                height = 170.dp,
                label = { i -> labels[i] },
                description = description,
            )
            ChartDataTable(
                rows = FinanceView.sample(series, 24).map { it.date to FinanceFmt.money(it.value, currency) },
                headerLeft = stringResource(Res.string.fin_col_date),
                headerRight = stringResource(Res.string.fin_col_value),
            )
        } else {
            NotAvailableHint(text = stringResource(Res.string.fin_chart_nodata))
        }

        ChipRow(
            FINANCE_PERIODS, ui.period, { periodLabels.getValue(it) }, { it?.let(controller::setPeriod) },
            allLabel = null, gutter = 0.dp,
        )
        FinanceView.stalest(netWorth.stale)?.let { (worst, more) ->
            Spacer(Modifier.height(Space.sm))
            val line = stringResource(Res.string.fin_stale_line, worst.label, worst.days) + if (more > 0) " " + stringResource(Res.string.fin_stale_more, more) else ""
            Text(line, style = BrainType.meta, color = c.amber)
        }
    }
}

@Composable
private fun AttentionSection(cards: List<AttentionCard>) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_attention_title), Icons.Rounded.NotificationsActive, c.amber) {
        if (cards.isEmpty()) {
            Text(stringResource(Res.string.fin_attention_none), style = BrainType.bodySmall, color = c.t2)
            return@SectionCard
        }
        Column(verticalArrangement = Arrangement.spacedBy(Space.md)) {
            cards.forEach { card ->
                val tone = when (card.severity) { "alert" -> c.rose; "warn" -> c.amber; else -> c.t3 }
                Row(verticalAlignment = Alignment.Top) {
                    Box(Modifier.padding(top = 6.dp).size(8.dp).clip(CircleShape).background(tone))
                    Spacer(Modifier.width(Space.md))
                    Column(Modifier.weight(1f)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                            Text(card.title.ifBlank { attentionKindLabel(card.kind) }, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f, fill = false))
                            Pill(severityLabel(card.severity), color = tone)
                        }
                        if (card.detail.isNotBlank()) Text(card.detail, style = BrainType.bodySmall, color = c.t2)
                    }
                }
            }
        }
    }
}

@Composable
private fun GoalsCard(goals: List<Goal>, currency: String) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_goals_title), Icons.Rounded.Flag, c.lilac) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.lg)) {
            goals.forEach { g ->
                val fraction = g.progress.coerceIn(0.0, 1.0).toFloat()
                val state = when {
                    g.achieved -> stringResource(Res.string.fin_goals_achieved) to c.aqua
                    g.onTrack == true -> stringResource(Res.string.fin_goals_on_track) to c.aqua
                    g.onTrack == false -> stringResource(Res.string.fin_goals_behind) to c.amber
                    else -> null
                }
                Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                        Text(g.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                        state?.let { (text, tone) -> Pill(text, color = tone) }
                    }
                    Box(Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(c.s3)) {
                        Box(Modifier.fillMaxWidth(fraction).height(6.dp).clip(CircleShape).background(if (g.achieved || g.onTrack != false) c.aqua else c.amber))
                    }
                    val by = g.targetDate?.let { " · " + stringResource(Res.string.fin_goals_by, it) } ?: ""
                    Text(
                        stringResource(Res.string.fin_goals_of, FinanceFmt.money(g.current, currency), FinanceFmt.money(g.target, currency)) + by,
                        style = BrainType.meta, color = c.t2,
                    )
                }
            }
        }
    }
}

@Composable
private fun MoversCard(best: List<Mover>, worst: List<Mover>, currency: String) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_movers_title), Icons.Rounded.SwapVert, c.aqua, trailing = { Pill(stringResource(Res.string.fin_movers_alltime), color = c.t3) }) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            MoverGroup(stringResource(Res.string.fin_movers_best), best, currency)
            MoverGroup(stringResource(Res.string.fin_movers_worst), worst, currency)
        }
    }
}

@Composable
private fun MoverGroup(title: String, movers: List<Mover>, currency: String) {
    if (movers.isEmpty()) return
    val c = BrainTheme.colors
    Text(title, style = BrainType.overline, color = c.t3)
    movers.forEach { m ->
        val up = m.changeAbs >= 0
        Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
            InitialsCircle(m.name.ifBlank { m.symbol })
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Text(m.name.ifBlank { m.symbol }, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(m.symbol, style = BrainType.meta, color = c.t3)
            }
            Column(horizontalAlignment = Alignment.End) {
                Text(FinanceFmt.money(m.value, currency), style = BrainType.body, color = c.t1)
                Text(
                    FinanceFmt.signed(m.changeAbs, currency) + (m.changeRatio?.let { " (${FinanceFmt.ratio(it)})" } ?: ""),
                    style = BrainType.meta, color = if (up) c.aqua else c.rose,
                )
            }
        }
    }
}

/** The ERI Finance advisor: the orb, and three questions that start the conversation (the agent answers with the numbers). */
@Composable
private fun AdvisorCard(period: String, onAsk: (String) -> Unit) {
    val c = BrainTheme.colors
    val periodText = periodLong(period)
    val labels = listOf(stringResource(Res.string.fin_ask_why_label), stringResource(Res.string.fin_ask_attention_label), stringResource(Res.string.fin_ask_afford_label))
    val texts = listOf(
        stringResource(Res.string.fin_ask_why_text, periodText), stringResource(Res.string.fin_ask_attention_text), stringResource(Res.string.fin_ask_afford_text),
    )
    val open = stringResource(Res.string.fin_advisor_open)
    BrainCard(onClick = { onAsk(texts[0]) }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            EriOrb(size = 44.dp, animate = false)
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.fin_advisor_title), style = BrainType.cardTitle, color = c.t1)
                Text(open, style = BrainType.meta, color = c.t2)
            }
        }
        Spacer(Modifier.height(Space.md))
        ChipRow(listOf(0, 1, 2), null, { labels[it] }, { it?.let { i -> onAsk(texts[i]) } }, allLabel = null, gutter = 0.dp)
    }
}
