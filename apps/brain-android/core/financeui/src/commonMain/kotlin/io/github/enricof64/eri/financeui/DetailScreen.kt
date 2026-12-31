// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import io.github.enricof64.eri.finance.BankFilter
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.ui.components.BrainChip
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

/**
 * One account: its balance and its transactions (bank) or its holdings (investment). It is a lazy list of its own, so a long history
 * composes only the days on screen. The shell's top bar carries the Back arrow.
 */
@Composable
internal fun DetailScreen(session: FinanceSession, detail: AccountDetailUi, modifier: Modifier = Modifier) {
    val style = rememberNumberStyle()
    var last by remember(detail.accountId) { mutableStateOf<BankAccount?>(null) }
    var opened by remember(detail.accountId) { mutableStateOf<FinanceTransaction?>(null) }
    // the controls stay while a new search is read, so typing never loses the field: the previous answer is kept under a progress bar until the new one lands
    LaunchedEffect(detail.bank) { (detail.bank as? FinanceLoad.Ready<BankAccount>)?.data?.let { last = it } }
    LazyColumn(modifier, verticalArrangement = Arrangement.spacedBy(Space.cardGap), contentPadding = PaddingValues(horizontal = Space.margin, vertical = Space.sm)) {
        if (detail.kind == "bank") {
            val state = detail.bank
            val shown = (state as? FinanceLoad.Ready<BankAccount>)?.data ?: if (state is FinanceLoad.Loading) last else null
            if (shown != null) {
                if (state is FinanceLoad.Loading) item { LinearProgressIndicator(Modifier.fillMaxWidth(), color = BrainTheme.colors.t2, trackColor = BrainTheme.colors.s3) }
                (state as? FinanceLoad.Ready<BankAccount>)?.offline?.let { off -> item { OfflineBanner(off) } }
                bankItems(shown, style, detail.filter, session.portfolio::setFilter) { opened = it }
            } else item { LoadBox(state, onRetry = session.portfolio::reload) { } }
        } else {
            item { LoadBox(detail.investment, onRetry = session.portfolio::reload) { inv: InvestmentAccount -> InvestmentDetail(inv, style) } }
        }
    }
    opened?.let { t -> TransactionDialog(t, (last?.meta?.currency ?: "EUR"), style) { opened = null } }
}

private fun LazyListScope.bankItems(b: BankAccount, style: NumberStyle, filter: BankFilter, onFilter: (BankFilter) -> Unit, onOpen: (FinanceTransaction) -> Unit) {
    val cur = b.meta.currency
    item {
        val c = BrainTheme.colors
        BrainCard {
            Text(b.accountName, style = BrainType.cardTitle, color = c.t1)
            b.balance?.let {
                Text(stringResource(Res.string.detail_balance), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
                Text(FinanceFormat.money(it, cur, style, cents = true), style = BrainType.amountHero, color = c.t1)
                BasisLine(b.basis)
            }
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.xl)) {
                Column {
                    Text(stringResource(Res.string.detail_in), style = BrainType.overline, color = c.t3)
                    Text(FinanceFormat.signed(b.totalIn, cur, style), style = BrainType.amount, color = c.t1)
                }
                Column {
                    Text(stringResource(Res.string.detail_out), style = BrainType.overline, color = c.t3)
                    Text(FinanceFormat.signed(-b.totalOut, cur, style), style = BrainType.amount, color = c.t1)
                }
            }
        }
    }
    item { MovementFilters(b, filter, onFilter) }
    if (b.days.isEmpty()) {
        item { BrainCard { Text(stringResource(Res.string.detail_empty), style = BrainType.body, color = BrainTheme.colors.t2) } }
        return
    }
    items(b.days) { day ->
        val c = BrainTheme.colors
        val date = rememberFriendlyDate()
        BrainCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(date(day.date), style = BrainType.label, color = c.t2, modifier = Modifier.weight(1f))
                Text(FinanceFormat.signed(day.total, cur, style), style = BrainType.meta, color = c.t3)
            }
            day.items.forEachIndexed { i, t ->
                if (i > 0) HorizontalDivider(color = c.line)
                TransactionRow(t, cur, style, onOpen)
            }
        }
    }
}

/** Search, direction, period and category of the movements: each one is read again on the server, so the totals and the count are of what is listed. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MovementFilters(b: BankAccount, filter: BankFilter, onFilter: (BankFilter) -> Unit) {
    val c = BrainTheme.colors
    var text by rememberSaveable(b.accountId) { mutableStateOf(filter.q) }
    val asOf = b.meta.asOf
    BrainCard {
        Text(stringResource(Res.string.mv_title), style = BrainType.cardTitle, color = c.t1)
        OutlinedTextField(
            value = text, onValueChange = { text = it.take(80) }, singleLine = true,
            label = { Text(stringResource(Res.string.mv_search)) },
            trailingIcon = if (text.isNotEmpty()) {
                { IconButton(onClick = { text = ""; onFilter(filter.copy(q = "")) }) { Icon(Icons.Rounded.Close, stringResource(Res.string.mv_search_clear), tint = c.t2) } }
            } else null,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { onFilter(filter.copy(q = text.trim())) }),
            modifier = Modifier.fillMaxWidth().padding(top = Space.sm),
        )
        val directions = listOf("all", "in", "out")
        Segmented(directions, filter.direction, { directionLabel(it) }, { onFilter(filter.copy(direction = it)) }, Modifier.fillMaxWidth().padding(top = Space.sm))
        ChipChoice(MovementPeriod.entries, MovementMath.periodOf(filter, asOf), { periodLabel(it) }, { onFilter(MovementMath.withPeriod(filter, it, asOf)) }, Modifier.padding(top = Space.xs))
        if (b.categories.isNotEmpty()) {
            FlowRow(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                BrainChip(stringResource(Res.string.mv_cat_all), selected = filter.category.isEmpty(), onClick = { onFilter(filter.copy(category = "")) })
                b.categories.forEach { cat -> BrainChip(cat, selected = filter.category == cat, onClick = { onFilter(filter.copy(category = cat)) }) }
            }
        }
        if (MovementMath.isFiltered(filter)) {
            Text(stringResource(Res.string.mv_matched, b.matched, b.count), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        }
    }
}

@Composable
private fun directionLabel(d: String): String = stringResource(
    when (d) {
        "in" -> Res.string.mv_dir_in
        "out" -> Res.string.mv_dir_out
        else -> Res.string.mv_dir_all
    },
)

@Composable
private fun periodLabel(p: MovementPeriod): String = stringResource(
    when (p) {
        MovementPeriod.ANY -> Res.string.mv_period_any
        MovementPeriod.MONTH -> Res.string.mv_period_month
        MovementPeriod.QUARTER -> Res.string.mv_period_quarter
        MovementPeriod.YEAR -> Res.string.mv_period_year
    },
)

@Composable
private fun typeLabel(type: String): String = stringResource(
    when (type) {
        "income" -> Res.string.tx_type_income
        "expense" -> Res.string.tx_type_expense
        "transfer" -> Res.string.tx_type_transfer
        "investment" -> Res.string.tx_type_investment
        else -> Res.string.tx_type_other
    },
)

/** One movement in full: what the row cuts short (the whole description), its category, type and account. Read only. */
@Composable
private fun TransactionDialog(t: FinanceTransaction, currency: String, style: NumberStyle, onClose: () -> Unit) {
    val c = BrainTheme.colors
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(t.merchant.ifBlank { t.description }, style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(FinanceFormat.signed(t.amount, currency, style), style = BrainType.amountHero, color = if (t.amount > 0) c.aqua else c.t1)
                DetailLine(stringResource(Res.string.tx_date), rememberFriendlyDate()(t.date))
                DetailLine(stringResource(Res.string.tx_type), typeLabel(t.type))
                DetailLine(stringResource(Res.string.tx_category), t.category.ifBlank { stringResource(Res.string.tx_uncategorised) })
                if (t.accountName.isNotBlank()) DetailLine(stringResource(Res.string.tx_account), t.accountName)
                if (t.merchant.isNotBlank() && t.description.isNotBlank() && t.description != t.merchant) DetailLine(stringResource(Res.string.tx_description), t.description)
                if (t.joint) Text(stringResource(Res.string.txn_joint), style = BrainType.meta, color = c.t3)
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(Res.string.tx_close)) } },
        containerColor = c.s1,
    )
}

@Composable
private fun DetailLine(label: String, value: String) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().describe("$label: $value")) {
        Text(label, style = BrainType.overline, color = c.t3)
        Text(value, style = BrainType.body, color = c.t1)
    }
}

@Composable
private fun TransactionRow(t: FinanceTransaction, currency: String, style: NumberStyle, onOpen: (FinanceTransaction) -> Unit) {
    val c = BrainTheme.colors
    val label = stringResource(Res.string.tx_open, t.merchant.ifBlank { t.description })
    Row(
        Modifier.fillMaxWidth().clickable(onClickLabel = label) { onOpen(t) }.semantics { role = Role.Button }.padding(vertical = Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(t.merchant.ifBlank { t.description }, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val sub = listOfNotNull(t.category.takeIf { it.isNotBlank() }, if (t.joint) stringResource(Res.string.txn_joint) else null).joinToString(" · ")
            if (sub.isNotEmpty()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text(FinanceFormat.signed(t.amount, currency, style), style = BrainType.amount, color = if (t.amount > 0) c.aqua else c.t1, maxLines = 1)
    }
}

@Composable
private fun InvestmentDetail(inv: InvestmentAccount, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = inv.meta.currency
    BrainCard {
        Text(inv.account.name, style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.detail_value), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(FinanceFormat.money(inv.account.value, inv.account.currency, style), style = BrainType.amountHero, color = c.t1)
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
                Text(FinanceFormat.money(p.value, p.currency.ifBlank { cur }, style), style = BrainType.amount, color = c.t1, maxLines = 1)
            }
        }
    }
}
