// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.Accounts
import io.github.enricof64.eri.finance.Overview
import io.github.enricof64.eri.finance.TodayController
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** Personal home: the net worth of the person (with the basis of the number) and the accounts with their balances. */
@Composable
internal fun HomeScreen(session: FinanceSession, onOpenAccount: (AccountSummary) -> Unit, hideInvestmentAccounts: Boolean = false, extra: @Composable () -> Unit = {}) {
    LaunchedEffect(session) { session.today.start(); session.portfolio.start() }
    val today by session.today.state.collectAsState()
    val portfolio by session.portfolio.state.collectAsState()
    val style = rememberNumberStyle()
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        BrainCard {
            Text(stringResource(Res.string.home_networth), style = BrainType.overline, color = BrainTheme.colors.t3)
            LoadBox(today.overview, onRetry = session.today::reload) { ov: Overview ->
                val line = today.headline
                if (line != null) {
                    Text(FinanceFormat.money(line.value, ov.meta.currency, style), style = BrainType.amountHero, color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.xs))
                    BasisLine(line.basis)
                    Segmented(TodayController.VIEWS, today.view, { viewLabel(it) }, session.today::setView, Modifier.fillMaxWidth().padding(top = Space.sm))
                } else {
                    // a provider without that total: say so, never draw a zero
                    Text(stringResource(Res.string.state_not_linked_body), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                }
            }
        }
        extra()
        LoadBox(portfolio.accounts, onRetry = session.portfolio::reload) { acc: Accounts ->
            AccountsCard(if (hideInvestmentAccounts) acc.copy(accounts = acc.accounts.filter { it.kind != "investment" }) else acc, style, onOpenAccount)
        }
    }
}

@Composable
internal fun viewLabel(view: String): String = stringResource(
    when (view) {
        "total" -> Res.string.view_total
        "financial" -> Res.string.view_financial
        else -> Res.string.view_net
    },
)

@Composable
private fun kindLabel(kind: String): String = stringResource(
    when (kind) {
        "investment" -> Res.string.kind_investment
        "bank" -> Res.string.kind_bank
        "savings" -> Res.string.kind_savings
        "loan" -> Res.string.kind_loan
        else -> Res.string.kind_other
    },
)

/** Accounts grouped by institution (an account without one goes last under «Other»), the biggest group first and the biggest account first. */
internal fun groupByInstitution(accounts: List<AccountSummary>): List<Pair<String, List<AccountSummary>>> =
    accounts.groupBy { it.institution?.takeIf { n -> n.isNotBlank() } ?: "" }
        .map { (inst, rows) -> inst to rows.sortedByDescending { it.value } }
        .sortedWith(compareBy<Pair<String, List<AccountSummary>>> { it.first.isEmpty() }.thenByDescending { (_, rows) -> rows.sumOf { it.value } })

@Composable
private fun AccountsCard(acc: Accounts, style: NumberStyle, onOpen: (AccountSummary) -> Unit) {
    val c = BrainTheme.colors
    val shown = acc.accounts.filter { it.active }
    BrainCard {
        Text(stringResource(Res.string.accounts_title), style = BrainType.cardTitle, color = c.t1)
        if (shown.isEmpty()) {
            Text(stringResource(Res.string.accounts_empty_title), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            Text(stringResource(Res.string.accounts_empty_body), style = BrainType.bodySmall, color = c.t2)
            return@BrainCard
        }
        groupByInstitution(shown).forEach { (inst, rows) ->
            Text(inst.ifEmpty { kindLabel("other") }, style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
            rows.forEachIndexed { i, a ->
                if (i > 0) HorizontalDivider(color = c.line)
                AccountRow(a, style, onOpen)
            }
        }
    }
}

@Composable
private fun tagLabel(tag: String): String? = when (tag) {
    "shared" -> stringResource(Res.string.tag_shared)
    "card" -> stringResource(Res.string.tag_card)
    "rental" -> stringResource(Res.string.tag_rental)
    else -> null
}

/** From this font scale an account row stacks its amount under the name. */
private const val STACKED_AMOUNT_FONT_SCALE = 1.3f

@Composable
internal fun AccountRow(a: AccountSummary, style: NumberStyle, onOpen: (AccountSummary) -> Unit) {
    val c = BrainTheme.colors
    // only investment and bank accounts have a detail (the controller refuses the others)
    val opens = a.kind == "investment" || a.kind == "bank"
    val open = stringResource(Res.string.account_open, a.name)
    val date = rememberFriendlyDate()
    val stacked = LocalDensity.current.fontScale > STACKED_AMOUNT_FONT_SCALE
    val money = FinanceFormat.money(a.value, a.currency, style)
    val mod = Modifier.fillMaxWidth().let {
        if (opens) it.clickable(onClickLabel = open) { onOpen(a) }.semantics { role = Role.Button } else it
    }.padding(vertical = Space.md)
    Row(mod, verticalAlignment = Alignment.CenterVertically) {
        Initials(a.institution ?: a.name)
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(a.name, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val sub = (listOf(kindLabel(a.kind)) + a.tags.mapNotNull { tagLabel(it) } + listOfNotNull(a.asOf?.let { stringResource(Res.string.as_of, date(it)) })).joinToString(" · ")
            if (sub.isNotEmpty()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            // at large text sizes the amount drops under the name instead of squeezing the name column toward nothing
            if (stacked) Text(money, style = BrainType.amount, color = c.t1, maxLines = 1)
        }
        if (!stacked) Text(money, style = BrainType.amount, color = c.t1, maxLines = 1)
    }
}
