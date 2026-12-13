// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.ChipRow
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.finance.AccountDetailUi
import io.github.enricof64.eri.finance.BankAccount
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.PortfolioController
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** How long the search waits after the last key before it asks the server (so typing does not make a read per letter). */
private const val SEARCH_DEBOUNCE_MS = 350L

/**
 * A bank account (SPEC §907): the balance and its basis, the search with its direction and category filters, and the transactions by day.
 * The filters stay on screen while a new answer is coming (the last answer is kept), so the keyboard and the focus never get lost.
 */
@Composable
internal fun BankDetail(detail: AccountDetailUi, controller: PortfolioController) {
    val bank = detail.bank
    var last by remember(detail.accountId) { mutableStateOf<BankAccount?>(null) }
    LaunchedEffect(bank) { if (bank is FinanceLoad.Ready) last = bank.data }
    val shown = (bank as? FinanceLoad.Ready)?.data ?: last
    var text by rememberSaveable(detail.accountId) { mutableStateOf(detail.filter.q) }
    LaunchedEffect(text) {
        if (text == detail.filter.q) return@LaunchedEffect
        delay(SEARCH_DEBOUNCE_MS)
        controller.setFilter(detail.filter.copy(q = text.trim()))
    }
    Column(
        Modifier.verticalScroll(rememberScrollState()).padding(horizontal = Space.margin),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        if (shown == null) {
            FinanceLoadBox(bank, onRetry = controller::reload) { }
        } else {
            val c = BrainTheme.colors
            SectionCard(shown.accountName, Icons.Rounded.AccountBalance, c.amber) {
                Text(kindLabel("bank"), style = BrainType.meta, color = c.t3)
                Spacer(Modifier.height(Space.xs))
                Text(
                    shown.balance?.let { FinanceFmt.money(it, shown.meta.currency) } ?: "—",
                    style = BrainType.bigNumber.copy(fontSize = 32.sp, lineHeight = 34.sp, letterSpacing = (-1.1).sp), color = c.t1,
                )
                BasisLine(shown.basis)
            }
            SectionCard(stringResource(Res.string.fin_bank_search), Icons.Rounded.AccountBalance, c.aqua) {
                BrainSearchField(text, { text = it }, stringResource(Res.string.fin_bank_search))
                Spacer(Modifier.height(Space.sm))
                val dirLabels = mapOf("all" to stringResource(Res.string.fin_bank_all), "in" to stringResource(Res.string.fin_bank_in), "out" to stringResource(Res.string.fin_bank_out))
                ChipRow(
                    listOf("all", "in", "out"), detail.filter.direction, { dirLabels.getValue(it) },
                    { it?.let { d -> controller.setFilter(detail.filter.copy(direction = d)) } }, allLabel = null, gutter = 0.dp,
                )
                if (shown.categories.isNotEmpty()) {
                    ChipRow(
                        shown.categories, detail.filter.category.ifEmpty { null }, { it },
                        { cat -> controller.setFilter(detail.filter.copy(category = cat ?: "")) },
                        allLabel = stringResource(Res.string.fin_bank_allcats), gutter = 0.dp,
                    )
                }
                if (bank is FinanceLoad.Loading) {
                    Box(Modifier.fillMaxWidth().padding(Space.md), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = c.t2, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                    }
                } else if (bank is FinanceLoad.Unavailable) {
                    FinanceStateCard(bank.reason, onRetry = controller::reload)
                }
                TransactionList(shown)
            }
        }
        Spacer(Modifier.height(Space.xxl * 2))
    }
}

@Composable
private fun TransactionList(bank: BankAccount) {
    val c = BrainTheme.colors
    val currency = bank.meta.currency
    if (bank.days.isEmpty()) {
        Text(stringResource(Res.string.fin_bank_nomatch), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.md))
        return
    }
    val uncategorised = stringResource(Res.string.fin_bank_uncategorised)
    val joint = stringResource(Res.string.fin_bank_joint)
    Column(Modifier.padding(top = Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        bank.days.forEach { g ->
            Row(Modifier.fillMaxWidth().padding(top = Space.sm)) {
                Text(g.date, style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
                Text(FinanceFmt.signed(g.total, currency, cents = true), style = BrainType.overline, color = c.t3)
            }
            g.items.forEach { t ->
                Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.Top) {
                    Column(Modifier.weight(1f)) {
                        Text(t.description, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        Text(
                            (t.category.ifBlank { uncategorised }) + if (t.joint) " · $joint" else "",
                            style = BrainType.meta, color = c.t3,
                        )
                    }
                    Text(FinanceFmt.signed(t.amount, currency, cents = true), style = BrainType.body, color = if (t.amount > 0) c.aqua else c.t1)
                }
            }
        }
        Text(
            stringResource(
                Res.string.fin_bank_summary, bank.matched.toString(), bank.count.toString(),
                FinanceFmt.money(bank.totalIn, currency, cents = true), FinanceFmt.money(bank.totalOut, currency, cents = true),
            ),
            style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.md),
        )
    }
}
