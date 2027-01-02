// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.Accounts
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Overview
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

private val INVESTMENT_PERIODS = listOf("1M", "3M", "6M", "1Y", "ALL")

/**
 * The Investments tab (personal scope only): what is invested and its value over time, the allocation, the investment accounts (each opens the account detail with
 * positions, performance, lots, movements and dividends; Back returns here) and the main movers. One scroll, one row of chips per card.
 * Returns are NOT drawn here: the contract supplies them per account, never for the whole portfolio, and the app does not average them.
 */
@Composable
internal fun InvestmentsScreen(session: FinanceSession, onOpenAccount: (AccountSummary) -> Unit) {
    LaunchedEffect(session) { session.today.start(); session.portfolio.start() }
    val today by session.today.state.collectAsState()
    val portfolio by session.portfolio.state.collectAsState()
    val style = rememberNumberStyle()
    val c = BrainTheme.colors
    val accounts = (portfolio.accounts as? FinanceLoad.Ready<Accounts>)?.data?.accounts.orEmpty()
    val invested = InvestmentsMath.invested(accounts)
    val ov = (today.overview as? FinanceLoad.Ready<Overview>)?.data
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        BrainCard {
            Text(stringResource(Res.string.inv_invested), style = BrainType.overline, color = c.t3)
            if (invested != null) Text(FinanceFormat.money(invested.first, invested.second, style), style = BrainType.amountHero, color = c.t1, modifier = Modifier.padding(top = Space.xs))
            Text(stringResource(Res.string.inv_chart_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(top = Space.md))
            ChipChoice(INVESTMENT_PERIODS, today.period.takeIf { it in INVESTMENT_PERIODS } ?: "ALL", { periodLabel(it) }, session.today::setPeriod, Modifier.padding(vertical = Space.xs))
            val date = rememberFriendlyDate()
            if (ov != null) {
                val pts = InvestmentsMath.portfolioLine(ov.netWorth.history)
                if (pts.size < 2) Text(stringResource(Res.string.inv_too_short), style = BrainType.bodySmall, color = c.t2)
                else {
                    val cur = ov.netWorth.meta.currency
                    val first = pts.first()
                    val last = pts.last()
                    val summary = stringResource(Res.string.inv_chart_desc, FinanceFormat.money(first.portfolio ?: 0.0, cur, style), date(first.date), FinanceFormat.money(last.portfolio ?: 0.0, cur, style), date(last.date))
                    LineChart(pts.map { it.portfolio ?: 0.0 }, summary, c.aqua)
                    Text(stringResource(Res.string.inv_chart_note), style = BrainType.meta, color = c.t3)
                }
            } else LoadBox(today.overview, onRetry = session.today::reload) { }
        }
        AllocationCard(session)
        LoadBox(portfolio.accounts, onRetry = session.portfolio::reload) { acc: Accounts ->
            InvestmentAccountsCard(InvestmentsMath.investmentAccounts(acc.accounts), style, onOpenAccount)
        }
        val movers = ov?.movers
        if (ov != null && movers != null && (movers.best.isNotEmpty() || movers.worst.isNotEmpty())) MoversCard(movers.best, movers.worst, ov.meta.currency)
    }
}

@Composable
private fun InvestmentAccountsCard(rows: List<AccountSummary>, style: NumberStyle, onOpen: (AccountSummary) -> Unit) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.inv_accounts_title), style = BrainType.cardTitle, color = c.t1)
        if (rows.isEmpty()) {
            Text(stringResource(Res.string.inv_accounts_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            return@BrainCard
        }
        Text(stringResource(Res.string.inv_accounts_hint), style = BrainType.meta, color = c.t3)
        rows.sortedByDescending { it.value }.forEachIndexed { i, a ->
            if (i > 0) HorizontalDivider(color = c.line)
            AccountRow(a, style, onOpen)
        }
    }
}

/** The chip text of a period of the contract in the language of the screen («1Y» and «ALL» are not words in Italian). */
@Composable
internal fun periodLabel(p: String): String = stringResource(
    when (p) {
        "1M" -> Res.string.period_1m
        "3M" -> Res.string.period_3m
        "6M" -> Res.string.period_6m
        "1Y" -> Res.string.period_1y
        else -> Res.string.period_all
    },
)
