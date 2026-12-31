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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.finance.HouseholdSplit
import io.github.enricof64.eri.finance.SplitMember
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * Shared expenses and who owes whom (SPEC §920), read only. The household sees what a payer chose to share (day, amount, bucket, note) and
 * the result: there is no field for anybody's accounts, categories or merchants. A balance that cannot be worked out (an income is
 * missing) is written as such, and a member's share or balance that is null is "not available", never 0.
 */
@Composable
internal fun SplitScreen(session: FinanceSession) {
    LaunchedEffect(session) { session.split.start() }
    val ui by session.split.state.collectAsState()
    val style = rememberNumberStyle()
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        LoadBox(ui.split, onRetry = session.split::reload) { s: HouseholdSplit ->
            if (s.expenses.isEmpty() && s.settlements.isEmpty()) EmptySplit() else SplitContent(s, style)
        }
    }
}

@Composable
private fun EmptySplit() {
    BrainCard {
        Text(stringResource(Res.string.split_title), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
        Text(stringResource(Res.string.split_empty_title), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.sm))
        Text(stringResource(Res.string.split_empty_body), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
    }
}

@Composable
private fun ruleLabel(kind: String): String = stringResource(
    when (kind) {
        "income-proportional" -> Res.string.split_rule_income
        "by-category" -> Res.string.split_rule_category
        else -> Res.string.split_rule_equal
    },
)

@Composable
private fun SplitContent(s: HouseholdSplit, style: NumberStyle) {
    val c = BrainTheme.colors
    val cur = s.meta.currency
    val b = s.balance
    BrainCard {
        Text(stringResource(Res.string.split_balance_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.split_period, b.periodStart, b.periodEnd), style = BrainType.meta, color = c.t3)
        when {
            !b.computed -> Text(stringResource(Res.string.split_not_computed), style = BrainType.body, color = c.amber, modifier = Modifier.padding(top = Space.sm))
            b.transfers.isEmpty() -> Text(stringResource(Res.string.split_all_even), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            else -> b.transfers.forEach {
                Text(
                    stringResource(Res.string.split_pays, it.fromPerson, FinanceFormat.money(it.amount, cur, style, cents = true), it.toPerson),
                    style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(top = Space.sm),
                )
            }
        }
        if (b.due) Text(stringResource(Res.string.split_due), style = BrainType.meta, color = c.amber, modifier = Modifier.padding(top = Space.xs))
        b.members.forEachIndexed { i, m -> HorizontalDivider(color = c.line, modifier = Modifier.padding(top = Space.xs)); MemberRow(m, cur, style) }
        Text(stringResource(Res.string.split_note_privacy), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
    }
    BrainCard {
        Text(ruleLabel(s.rule.kind), style = BrainType.cardTitle, color = c.t1)
        if (s.rule.isDefault) Text(stringResource(Res.string.split_rule_default), style = BrainType.meta, color = c.t3)
        s.weights?.takeIf { it.isNotEmpty() }?.let { w ->
            Text(stringResource(Res.string.split_weights, w.joinToString(" / ") { it.person + " " + ChartMath.percent(it.percent / 100.0, style) }), style = BrainType.bodySmall, color = c.t2)
        }
        if (!s.rule.agreed && s.rule.waitingFor.isNotEmpty()) {
            Text(stringResource(Res.string.split_rule_waiting, s.rule.waitingFor.joinToString(", ")), style = BrainType.meta, color = c.amber)
        }
    }
    val buckets = s.spentByBucket()
    if (buckets.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.split_by_bucket), style = BrainType.cardTitle, color = c.t1)
        val widths = ChartMath.relativeWidths(buckets.map { it.second })
        buckets.forEachIndexed { i, (bucket, amount) ->
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Text(bucket, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(FinanceFormat.money(amount, cur, style, cents = true), style = BrainType.amount, color = c.t1, maxLines = 1)
            }
            ShareBar(widths[i], c.aqua, Modifier.padding(top = Space.xs))
        }
    }
    val date = rememberFriendlyDate()
    if (s.expenses.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.split_open_title), style = BrainType.cardTitle, color = c.t1)
        s.expenses.sortedByDescending { it.day }.forEachIndexed { i, e ->
            if (i > 0) HorizontalDivider(color = c.line)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(listOf(e.bucket, e.note).filter { it.isNotBlank() }.joinToString(" · "), style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(date(e.day) + " · " + e.paidBy, style = BrainType.meta, color = c.t3)
                }
                Text(FinanceFormat.money(e.amount, cur, style, cents = true), style = BrainType.amount, color = c.t1, maxLines = 1)
            }
        }
    }
    if (s.settlements.isNotEmpty()) BrainCard {
        Text(stringResource(Res.string.split_history), style = BrainType.cardTitle, color = c.t1)
        s.settlements.forEach { st ->
            val what = st.transfers.map { stringResource(Res.string.split_pays, it.fromPerson, FinanceFormat.money(it.amount, cur, style, cents = true), it.toPerson) }.joinToString(", ")
            Text(stringResource(Res.string.split_settled_line, st.period, what.ifEmpty { stringResource(Res.string.split_all_even) }), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        }
    }
}

@Composable
private fun MemberRow(m: SplitMember, cur: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val na = stringResource(Res.string.not_available)
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Text(if (m.isMe) stringResource(Res.string.split_you, m.person) else m.person, style = BrainType.body, color = c.t1)
        KeyValue(stringResource(Res.string.split_paid), FinanceFormat.money(m.paid, cur, style, cents = true))
        KeyValue(stringResource(Res.string.split_owed), m.owed?.let { FinanceFormat.money(it, cur, style, cents = true) } ?: na)
        KeyValue(stringResource(Res.string.split_net), m.net?.let { FinanceFormat.signed(it, cur, style) } ?: na)
    }
}
