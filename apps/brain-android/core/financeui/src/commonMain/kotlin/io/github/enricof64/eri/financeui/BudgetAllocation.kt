// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.CashflowEdit
import io.github.enricof64.eri.finance.MonthAllocation
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Ripartizione» (CF8): the one editor of the month's envelope targets, against the spendable month. A positive remainder is «unassigned» and is fine; the banner appears only
 * when the targets add up to more than the pool, and its words are built here from the numbers (the server's sentence is not read). Both ways of changing the targets go through
 * the same confirmation as every other edit: the person sees the server's preview and only «Confirm» writes. The reduction's plan is listed BEFORE the tap.
 * Only the current month can be edited; without a pool nothing is compared and the reduction is not offered.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun AllocationEditorCard(a: MonthAllocation, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession, derived: List<Pair<org.jetbrains.compose.resources.StringResource, Long>> = emptyList()) {
    val c = BrainTheme.colors
    var editing by remember { mutableStateOf(false) }
    fun money(v: Long) = FinanceFormat.money(v.centsToUnits(), cur, style)
    val canEdit = editable && a.editable()
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_al_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            val r = a.remainderCents
            if (r != null) {
                // a state has words as well as a colour
                if (r >= 0) Text(stringResource(Res.string.bg_alloc_rest, money(r)), style = BrainType.label, color = c.aqua)
                else Text(stringResource(Res.string.bg_alloc_over, money(-r)), style = BrainType.label, color = c.rose)
            }
        }
        val pool = a.poolCents
        Text(
            if (pool == null) stringResource(if (a.current) Res.string.bg_al_no_pool else Res.string.bg_al_other_month)
            else stringResource(Res.string.bg_al_pool, money(pool), money(a.allocatedCents)),
            style = BrainType.meta, color = c.t3,
        )
        if (a.overCents > 0 && pool != null) {
            val plan = a.reduceChoice()
            Column(Modifier.fillMaxWidth().padding(top = Space.sm), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                Text(stringResource(Res.string.bg_al_banner, money(a.overCents)), style = BrainType.amount, color = c.rose)
                Text(stringResource(Res.string.bg_al_banner_note), style = BrainType.meta, color = c.t3)
                if (plan != null && plan.preview.isNotEmpty()) {
                    Text(stringResource(Res.string.bg_al_plan), style = BrainType.overline, color = c.t3)
                    plan.preview.forEach { p ->
                        val name = a.flexible.firstOrNull { it.id == p.id }?.name.orEmpty()
                        Row(Modifier.fillMaxWidth()) {
                            Text(name, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(stringResource(Res.string.bg_al_plan_row, money(p.targetCents), money(p.newCents)), style = BrainType.bodySmall, color = c.t2)
                        }
                    }
                    if (!plan.fits) Text(stringResource(Res.string.bg_al_unfit, money(plan.unfitCents)), style = BrainType.meta, color = c.amber)
                }
                if (canEdit) FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    if (plan != null && plan.preview.isNotEmpty()) BrainButton(stringResource(Res.string.bg_al_reduce), { session.cashflow.propose(CashflowEdit.AllocationReduce) }, height = 34.dp)
                    BrainButton(stringResource(Res.string.bg_al_by_hand), { editing = true }, filled = false, height = 34.dp)
                }
            }
        }
        // the derived part of the month: what the person's own recurring costs, reserves, goals and debts already take out. Read only, never an estimate to edit.
        if (derived.any { it.second > 0 }) {
            Text(stringResource(Res.string.bg_al_derived), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            Text(stringResource(Res.string.bg_al_derived_note), style = BrainType.meta, color = c.t3)
            derived.filter { it.second > 0 }.forEach { (label, cents) -> KeyValue(stringResource(label), "−" + money(cents)) }
            HorizontalDivider(color = c.line, modifier = Modifier.padding(vertical = Space.xs))
        }
        Text(stringResource(Res.string.bg_al_free), style = BrainType.overline, color = c.t3)
        a.flexible.forEachIndexed { i, r ->
            if (i > 0) HorizontalDivider(color = c.line)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(r.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(stringResource(Res.string.bg_al_spent, money(r.spentCents)), style = BrainType.meta, color = c.t3)
                }
                Text(money(r.targetCents), style = BrainType.amount, color = c.t1)
            }
        }
        if (canEdit && a.flexible.isNotEmpty()) BrainButton(stringResource(Res.string.bg_al_edit), { editing = true }, filled = false, height = 34.dp)
        else if (!a.editable()) Text(stringResource(Res.string.bg_al_read_only), style = BrainType.meta, color = c.t3)
        Text(stringResource(Res.string.bg_al_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    }
    if (editing) AllocationDialog(a, cur, style, onDismiss = { editing = false }) { targets -> editing = false; session.cashflow.propose(CashflowEdit.AllocationSet(targets)) }
}

/** One field per flexible envelope, the live sum against the pool, and the suggested split (it only fills the fields). «Review» asks the server what would change; nothing is saved here. */
@Composable
private fun AllocationDialog(a: MonthAllocation, cur: String, style: NumberStyle, onDismiss: () -> Unit, onReview: (List<Pair<String, Long>>) -> Unit) {
    val c = BrainTheme.colors
    val typed = remember { mutableStateMapOf<String, String>().apply { a.flexible.forEach { put(it.id, BudgetMath.centsText(it.targetCents)) } } }
    val targets = BudgetMath.allocationTargets(a.flexible, typed)
    val live = BudgetMath.allocationLive(a, typed)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.bg_al_dialog_title), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                if (live != null) {
                    val line = if (live.overCents > 0) stringResource(Res.string.bg_alloc_over, FinanceFormat.money(live.overCents.centsToUnits(), cur, style))
                    else stringResource(Res.string.bg_al_unassigned, FinanceFormat.money(live.remainderCents.centsToUnits(), cur, style))
                    Text(line, style = BrainType.label, color = if (live.overCents > 0) c.rose else c.aqua)
                }
                a.flexible.forEach { r ->
                    val text = typed[r.id].orEmpty()
                    OutlinedTextField(
                        value = text, onValueChange = { typed[r.id] = it.take(12) }, singleLine = true,
                        label = { Text(r.name + " (" + FinanceFormat.symbol(cur) + ")") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), isError = text.isNotBlank() && BudgetMath.parseCents(text) == null,
                        supportingText = if (text.isNotBlank() && BudgetMath.parseCents(text) == null) ({ Text(stringResource(Res.string.bg_edit_invalid_amount)) }) else null,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                if (a.hasSuggestion()) {
                    BrainButton(stringResource(Res.string.bg_al_suggest), { BudgetMath.suggestedFill(a).forEach { (id, t) -> typed[id] = t } }, filled = false, height = 34.dp)
                    Text(stringResource(if (a.suggestion?.scaled == true) Res.string.bg_al_suggest_note_scaled else Res.string.bg_al_suggest_note), style = BrainType.meta, color = c.t3)
                }
            }
        },
        confirmButton = { TextButton(onClick = { targets?.let(onReview) }, enabled = !targets.isNullOrEmpty()) { Text(stringResource(Res.string.bg_al_review)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.bg_edit_cancel)) } },
        containerColor = c.s1,
    )
}
