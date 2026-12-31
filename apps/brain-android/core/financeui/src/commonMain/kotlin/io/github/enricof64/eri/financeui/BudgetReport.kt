// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.MonthReport
import io.github.enricof64.eri.finance.REPORT_WINDOWS
import io.github.enricof64.eri.finance.ReportSlice
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.components.BrainCard
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/**
 * «Resoconto mensile» (CF9): the best month, then the months from the newest, each with what came in, what went out (bills and spending), what was kept and the share of income that
 * went to recurring bills; then where the money went. A month in progress or only partly covered by the history is labelled and never the best; the set-aside is its own line for the
 * current month and is not in «kept». Every row is text, so nothing depends on a chart.
 */
@Composable
internal fun ReportCard(r: MonthReport, cur: String, style: NumberStyle, window: Int, onWindow: (Int) -> Unit) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    fun money(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
    BrainCard {
        Text(stringResource(Res.string.bg_rep_title), style = BrainType.cardTitle, color = c.t1)
        ChipChoice(REPORT_WINDOWS, window, { stringResource(Res.string.bg_rep_window, it) }, onWindow, Modifier.padding(top = Space.xs))
        if (!r.hasData()) {
            Text(stringResource(Res.string.bg_rep_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            return@BrainCard
        }
        val best = r.bestMonth
        Text(
            if (best != null) stringResource(Res.string.bg_rep_best, BudgetMath.reportMonthLabel(best.month, months), money(best.keptCents)) else stringResource(Res.string.bg_rep_no_best),
            style = BrainType.body, color = if (best != null) c.aqua else c.t3, modifier = Modifier.padding(top = Space.sm),
        )
        r.months.asReversed().forEach { m ->
            HorizontalDivider(color = c.line, modifier = Modifier.padding(top = Space.sm))
            val tag = when {
                m.current -> stringResource(Res.string.bg_rep_in_progress)
                !m.full -> stringResource(Res.string.bg_rep_partial)
                best?.month == m.month -> stringResource(Res.string.bg_rep_best_tag)
                else -> ""
            }
            Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(BudgetMath.reportMonthLabel(m.month, months) + if (tag.isEmpty()) "" else " · $tag", style = BrainType.label, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(stringResource(Res.string.bg_rep_kept, money(m.keptCents)), style = BrainType.label, color = if (m.keptCents >= 0) c.t1 else c.rose)
                }
                Text(stringResource(Res.string.bg_rep_line, money(m.inCents), money(m.billsCents), money(m.spendingCents)), style = BrainType.meta, color = c.t3)
                BudgetMath.outShare(m.inCents, m.outCents())?.let { ShareBar(it, if (m.keptCents >= 0) c.aqua else c.rose, Modifier.padding(top = Space.xs)) }
                val share = m.recurringShareBp
                if (share != null) Text(stringResource(Res.string.bg_rep_share, ChartMath.percent(share / 10_000.0, style)), style = BrainType.meta, color = c.t3)
                else if (m.hasMovements()) Text(stringResource(Res.string.bg_rep_share_none), style = BrainType.meta, color = c.t3)
                val aside = m.setAsideCents
                if (m.current && aside != null && aside > 0) Text(stringResource(Res.string.bg_rep_set_aside, money(aside)), style = BrainType.meta, color = c.t3)
            }
        }
        if (r.donut.parts.isNotEmpty()) {
            HorizontalDivider(color = c.line)
            Text(stringResource(Res.string.bg_rep_where), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            r.donut.parts.forEach { p -> SliceRow(p, money(p.cents)) }
        }
        Text(stringResource(Res.string.bg_rep_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
    }
}

@Composable
private fun SliceRow(p: ReportSlice, amount: String) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(if (p.uncategorised()) stringResource(Res.string.bg_rep_uncategorised) else p.name, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(amount, style = BrainType.bodySmall, color = c.t1)
        }
        p.shareBp?.let { ShareBar(it / 10_000f, c.amber) }
    }
}
