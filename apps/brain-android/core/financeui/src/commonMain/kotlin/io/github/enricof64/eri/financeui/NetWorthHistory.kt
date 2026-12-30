// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Overview
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

private val HISTORY_PERIODS = listOf("1M", "3M", "6M", "1Y", "ALL")

/** Net worth over time, from the history the overview already carries: the same read as the headline, so no extra request. */
@Composable
internal fun NetWorthHistoryCard(session: FinanceSession) {
    val today by session.today.state.collectAsState()
    val style = rememberNumberStyle()
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.nwh_title), style = BrainType.cardTitle, color = c.t1)
        Segmented(HISTORY_PERIODS, today.period.takeIf { it in HISTORY_PERIODS } ?: "ALL", { it }, session.today::setPeriod, Modifier.fillMaxWidth().padding(vertical = Space.sm))
        val load = today.overview
    val date = rememberFriendlyDate()
        if (load is FinanceLoad.Ready<Overview>) {
            val nw = load.data.netWorth
            val pts = nw.history
            if (pts.size < 2) Text(stringResource(Res.string.nwh_too_short), style = BrainType.bodySmall, color = c.t2)
            else {
                val cur = nw.meta.currency
                val first = pts.first()
                val last = pts.last()
                val summary = stringResource(Res.string.nwh_desc, FinanceFormat.money(first.net, cur, style), date(first.date), FinanceFormat.money(last.net, cur, style), date(last.date))
                LineChart(pts.map { it.net }, summary, c.aqua)
                nw.changeAbs?.let { Text(stringResource(Res.string.nwh_change, FinanceFormat.signed(it, cur, style, cents = false) + (nw.changeRatio?.let { r -> " (" + ChartMath.percent(r, style) + ")" } ?: "")), style = BrainType.meta, color = c.t3) }
            }
        }
    }
}
