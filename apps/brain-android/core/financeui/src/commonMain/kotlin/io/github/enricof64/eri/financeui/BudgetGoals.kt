// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.CashflowEdit
import io.github.enricof64.eri.finance.SpendDebt
import io.github.enricof64.eri.finance.SpendGoal
import io.github.enricof64.eri.finance.Spendable
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

private val DEBT_KINDS = listOf("loan", "mortgage", "card", "consumer", "other")

/**
 * The standing contributions to goals and the minimum payments of debts that the spendable amount already counts (`lines.G`, `lines.D`). A contribution can be changed
 * or removed here; the goals read of the contract carries no id, so a goal that has no contribution yet cannot be picked from the app (the chat can). A debt is added by
 * hand or closed; a debt that comes from a loan record answers 422 and the screen shows the server's words.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun GoalsDebtsCard(s: Spendable, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    val goals = s.lines.g
    val debts = s.lines.d
    if (goals.isEmpty() && debts.isEmpty() && !editable) return
    var goal by remember { mutableStateOf<SpendGoal?>(null) }
    var addingDebt by remember { mutableStateOf(false) }
    BrainCard {
        Text(stringResource(Res.string.bg_goals_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.bg_goals_hint), style = BrainType.meta, color = c.t3)
        goals.forEachIndexed { i, g ->
            if (i > 0) HorizontalDivider(color = c.line)
            Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(g.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(FinanceFormat.money(g.cents.centsToUnits(), cur, style), style = BrainType.amount, color = c.t1)
                }
                Text(stringResource(if (g.kind == "per_payday") Res.string.bg_goal_per_payday else Res.string.bg_goal_per_month), style = BrainType.meta, color = c.t3)
                if (editable) BrainButton(stringResource(Res.string.bg_goal_change), { goal = g }, filled = false, height = 34.dp)
            }
        }
        if (goals.isNotEmpty() && debts.isNotEmpty()) HorizontalDivider(color = c.line)
        debts.forEachIndexed { i, d ->
            if (i > 0) HorizontalDivider(color = c.line)
            Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(d.label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(FinanceFormat.money(d.cents.centsToUnits(), cur, style), style = BrainType.amount, color = c.t1)
                }
                d.due?.let { Text(stringResource(Res.string.bg_debt_due_line, BudgetMath.shortDate(it, months)), style = BrainType.meta, color = c.t3) }
                if (editable) BrainButton(stringResource(Res.string.bg_debt_close), { session.cashflow.propose(CashflowEdit.DebtTermsSet(action = "close", id = d.id)) }, filled = false, height = 34.dp)
            }
        }
        if (editable) FlowRow(Modifier.padding(top = Space.xs)) { BrainButton(stringResource(Res.string.bg_debt_add), { addingDebt = true }, filled = false, height = 34.dp) }
    }
    goal?.let { g ->
        GoalDialog(g, cur, style, onDismiss = { goal = null }) { cents, kind -> goal = null; session.cashflow.propose(CashflowEdit.GoalContributionSet(g.id, cents, kind)) }
    }
    if (addingDebt) DebtDialog(cur, onDismiss = { addingDebt = false }) { edit -> addingDebt = false; session.cashflow.propose(edit) }
}

@Composable
private fun GoalDialog(g: SpendGoal, cur: String, style: NumberStyle, onDismiss: () -> Unit, onSave: (Long, String) -> Unit) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf(FinanceFormat.number(g.cents.centsToUnits(), NumberStyle("", ".", "%2\$s"), cents = g.cents % 100L != 0L)) }
    var kind by remember { mutableStateOf(g.kind.ifBlank { "per_month" }) }
    val cents = BudgetMath.parseCents(text)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.bg_goal_title, g.name), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(
                    value = text, onValueChange = { text = it.take(12) }, singleLine = true,
                    label = { Text(stringResource(Res.string.bg_goal_amount) + " (" + FinanceFormat.symbol(cur) + ")") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), isError = text.isNotEmpty() && cents == null,
                    supportingText = if (text.isNotEmpty() && cents == null) ({ Text(stringResource(Res.string.bg_edit_invalid_amount)) }) else null,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    BrainChip(stringResource(Res.string.bg_goal_per_month), selected = kind == "per_month", onClick = { kind = "per_month" })
                    BrainChip(stringResource(Res.string.bg_goal_per_payday), selected = kind == "per_payday", onClick = { kind = "per_payday" })
                }
            }
        },
        confirmButton = { TextButton(onClick = { cents?.let { onSave(it, kind) } }, enabled = cents != null) { Text(stringResource(Res.string.bg_earmark_ok)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.bg_edit_cancel)) } },
        containerColor = c.s1,
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DebtDialog(cur: String, onDismiss: () -> Unit, onSave: (CashflowEdit.DebtTermsSet) -> Unit) {
    val c = BrainTheme.colors
    var label by remember { mutableStateOf("") }
    var kind by remember { mutableStateOf("loan") }
    var min by remember { mutableStateOf("") }
    var day by remember { mutableStateOf("") }
    val cents = BudgetMath.parseCents(min)
    val dueDay = day.trim().toIntOrNull()?.takeIf { it in 1..31 }
    val ok = label.isNotBlank() && label.length <= 60 && cents != null && cents > 0 && (day.isBlank() || dueDay != null)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.bg_debt_title), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(value = label, onValueChange = { label = it.take(60) }, singleLine = true, label = { Text(stringResource(Res.string.bg_debt_label)) })
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    DEBT_KINDS.forEach { k -> BrainChip(debtKindLabel(k), selected = k == kind, onClick = { kind = k }) }
                }
                OutlinedTextField(
                    value = min, onValueChange = { min = it.take(12) }, singleLine = true,
                    label = { Text(stringResource(Res.string.bg_debt_min) + " (" + FinanceFormat.symbol(cur) + ")") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), isError = min.isNotEmpty() && (cents == null || cents <= 0),
                    supportingText = if (min.isNotEmpty() && (cents == null || cents <= 0)) ({ Text(stringResource(Res.string.bg_edit_invalid_amount_positive)) }) else null,
                )
                OutlinedTextField(
                    value = day, onValueChange = { day = it.take(2) }, singleLine = true, label = { Text(stringResource(Res.string.bg_debt_day)) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), isError = day.isNotBlank() && dueDay == null,
                    supportingText = if (day.isNotBlank() && dueDay == null) ({ Text(stringResource(Res.string.bg_edit_invalid_day)) }) else null,
                )
            }
        },
        confirmButton = {
            TextButton(onClick = { onSave(CashflowEdit.DebtTermsSet(action = "set", label = label.trim(), kind = kind, minPaymentCents = cents ?: 0, dueDay = dueDay)) }, enabled = ok) { Text(stringResource(Res.string.bg_earmark_ok)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.bg_edit_cancel)) } },
        containerColor = c.s1,
    )
}

@Composable
private fun debtKindLabel(k: String): String = stringResource(
    when (k) {
        "loan" -> Res.string.bg_debt_kind_loan
        "mortgage" -> Res.string.bg_debt_kind_mortgage
        "card" -> Res.string.bg_debt_kind_card
        "consumer" -> Res.string.bg_debt_kind_consumer
        else -> Res.string.bg_debt_kind_other
    },
)
