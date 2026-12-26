// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.AccountDetailUi
import io.github.enricof64.eri.finance.BankAccount
import io.github.enricof64.eri.finance.FinanceTransaction
import io.github.enricof64.eri.finance.InvestmentAccount
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** One account: its balance and its transactions (bank) or its holdings (investment). The Back button closes it. */
@Composable
internal fun DetailScreen(session: FinanceSession, detail: AccountDetailUi) {
    val style = rememberNumberStyle()
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        TextButton(onClick = session.portfolio::close) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, null, tint = BrainTheme.colors.t2)
            Text(stringResource(Res.string.back), style = BrainType.label, color = BrainTheme.colors.t2, modifier = Modifier.padding(start = Space.sm))
        }
        if (detail.kind == "bank") {
            LoadBox(detail.bank, onRetry = session.portfolio::reload) { b: BankAccount ->
                BankDetail(b, style)
            }
        } else {
            LoadBox(detail.investment, onRetry = session.portfolio::reload) { inv: InvestmentAccount ->
                InvestmentDetail(inv, style)
            }
        }
    }
}

@Composable
private fun BankDetail(b: BankAccount, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = b.meta.currency
    BrainCard {
        Text(b.accountName, style = BrainType.cardTitle, color = c.t1)
        b.balance?.let {
            Text(stringResource(Res.string.detail_balance), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            Text(FinanceFormat.money(it, cur, style, cents = true), style = BrainType.bigNumber, color = c.t1)
            BasisLine(b.basis)
        }
        Row(Modifier.fillMaxWidth().padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.xl)) {
            Column {
                Text(stringResource(Res.string.detail_in), style = BrainType.overline, color = c.t3)
                Text(FinanceFormat.signed(b.totalIn, cur, style), style = BrainType.body, color = c.t1)
            }
            Column {
                Text(stringResource(Res.string.detail_out), style = BrainType.overline, color = c.t3)
                Text(FinanceFormat.signed(-b.totalOut, cur, style), style = BrainType.body, color = c.t1)
            }
        }
    }
    if (b.days.isEmpty()) {
        BrainCard { Text(stringResource(Res.string.detail_empty), style = BrainType.body, color = c.t2) }
        return
    }
    b.days.forEach { day ->
        BrainCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(day.date, style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
                Text(FinanceFormat.signed(day.total, cur, style), style = BrainType.meta, color = c.t3)
            }
            day.items.forEachIndexed { i, t ->
                if (i > 0) HorizontalDivider(color = c.line)
                TransactionRow(t, cur, style)
            }
        }
    }
}

@Composable
private fun TransactionRow(t: FinanceTransaction, currency: String, style: NumberStyle) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = Space.md), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(t.merchant.ifBlank { t.description }, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val sub = listOfNotNull(t.category.takeIf { it.isNotBlank() }, if (t.joint) stringResource(Res.string.txn_joint) else null).joinToString(" · ")
            if (sub.isNotEmpty()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text(FinanceFormat.signed(t.amount, currency, style), style = BrainType.body, color = if (t.amount > 0) c.aqua else c.t1, maxLines = 1)
    }
}

@Composable
private fun InvestmentDetail(inv: InvestmentAccount, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = inv.meta.currency
    BrainCard {
        Text(inv.account.name, style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.detail_value), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(FinanceFormat.money(inv.account.value, inv.account.currency, style), style = BrainType.bigNumber, color = c.t1)
        BasisLine(inv.basis)
    }
    BrainCard {
        Text(stringResource(Res.string.detail_holdings), style = BrainType.cardTitle, color = c.t1)
        if (inv.positions.isEmpty()) Text(stringResource(Res.string.detail_holdings_empty), style = BrainType.body, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        inv.positions.forEachIndexed { i, p ->
            if (i > 0) HorizontalDivider(color = c.line)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.md), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(p.name.ifBlank { p.symbol }, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(p.symbol, style = BrainType.meta, color = c.t3)
                }
                Text(FinanceFormat.money(p.value, p.currency.ifBlank { cur }, style), style = BrainType.body, color = c.t1, maxLines = 1)
            }
        }
    }
}
