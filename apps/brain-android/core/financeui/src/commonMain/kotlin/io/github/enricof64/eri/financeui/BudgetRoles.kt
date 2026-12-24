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
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.AccountRole
import io.github.enricof64.eri.finance.CASHFLOW_ROLES
import io.github.enricof64.eri.finance.CashflowEdit
import io.github.enricof64.eri.finance.CashflowRoles
import io.github.enricof64.eri.finance.CashflowTransfers
import io.github.enricof64.eri.finance.CashflowUi
import io.github.enricof64.eri.finance.ConfirmedPair
import io.github.enricof64.eri.finance.PairQueueEntry
import io.github.enricof64.eri.finance.Reserve
import io.github.enricof64.eri.finance.RoleSuggestion
import io.github.enricof64.eri.finance.isHidden
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

@Composable
internal fun roleLabel(role: String): String = stringResource(
    when (role) {
        "income" -> Res.string.bg_role_income
        "spending" -> Res.string.bg_role_spending
        "shared_household" -> Res.string.bg_role_shared_household
        "side_activity" -> Res.string.bg_role_side_activity
        "savings" -> Res.string.bg_role_savings
        else -> Res.string.bg_role_other
    },
)

@Composable
private fun rolesText(roles: List<String>): String {
    if (roles.isEmpty()) return stringResource(Res.string.bg_role_none)
    val names = roles.map { roleLabel(it) }
    return names.joinToString(" · ")
}

@Composable
private fun confidenceLabel(c: String): String = stringResource(
    when (c) { "high" -> Res.string.bg_conf_high; "low" -> Res.string.bg_conf_low; else -> Res.string.bg_conf_medium },
)

/** Accounts and roles, and the review of the transfers between the person's own accounts: both reached from «Questo mese». Nothing is applied until the person confirms. */
@Composable
internal fun RolesScreen(session: FinanceSession, ui: CashflowUi, editable: Boolean, onBack: () -> Unit) {
    val style = rememberNumberStyle()
    val cur = rememberBudgetCurrency(session)
    var picking by remember { mutableStateOf<Pair<String, List<String>>?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        SubHeader(stringResource(Res.string.bg_roles_title), onBack)
        Text(stringResource(Res.string.bg_roles_intro), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(horizontal = Space.xs))
        LoadBox(ui.roles, onRetry = session.cashflow::reload) { r: CashflowRoles ->
            AccountsCard(r, accountNames(ui), editable) { acc, current -> picking = acc to current }
            r.suggestions.forEach { s ->
                SuggestionCard(s, editable, onConfirm = { session.cashflow.propose(CashflowEdit.RoleSet(s.account, s.roles.ifEmpty { listOf(s.role) })) }, onChange = { picking = s.account to s.roles.ifEmpty { listOf(s.role) } })
            }
        }
        if (!ui.transfers.isHidden()) LoadBox(ui.transfers, onRetry = session.cashflow::reload) { t: CashflowTransfers -> PairsCard(t, cur, style, editable, session) }
    }
    picking?.let { (acc, current) ->
        val name = accountNames(ui)[acc] ?: acc
        RolePickerDialog(name, current, onDismiss = { picking = null }) { chosen -> picking = null; session.cashflow.propose(CashflowEdit.RoleSet(acc, chosen)) }
    }
}

@Composable
private fun AccountsCard(r: CashflowRoles, names: Map<String, String>, editable: Boolean, onChange: (String, List<String>) -> Unit) {
    val c = BrainTheme.colors
    BrainCard {
        if (r.roles.isEmpty()) Text(stringResource(Res.string.bg_roles_empty), style = BrainType.bodySmall, color = c.t2)
        r.roles.forEachIndexed { i: Int, a: AccountRole ->
            if (i > 0) HorizontalDivider(color = c.line)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(a.name.ifBlank { a.account }, style = BrainType.body, color = c.t1)
                    Text(rolesText(a.roles.ifEmpty { listOf(a.role).filter { it.isNotEmpty() } }), style = BrainType.meta, color = c.t3)
                }
                if (editable) TextButton(onClick = { onChange(a.account, a.roles.ifEmpty { listOf(a.role).filter { it.isNotEmpty() } }) }) { Text(stringResource(Res.string.bg_roles_change)) }
            }
        }
        if (r.unassigned.isNotEmpty()) {
            Text(stringResource(Res.string.bg_roles_unassigned), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            r.unassigned.forEach { id ->
                Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Text(names[id] ?: id, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                    if (editable) TextButton(onClick = { onChange(id, emptyList()) }) { Text(stringResource(Res.string.bg_roles_set)) }
                }
            }
        }
    }
}

@Composable
private fun SuggestionCard(s: RoleSuggestion, editable: Boolean, onConfirm: () -> Unit, onChange: () -> Unit) {
    val c = BrainTheme.colors
    BrainCard {
        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
            Text(stringResource(Res.string.bg_roles_suggestion), style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
            Text(confidenceLabel(s.confidence), style = BrainType.label, color = c.t2)
        }
        Text(s.name.ifBlank { s.account } + " → " + rolesText(s.roles.ifEmpty { listOf(s.role) }), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.xs))
        if (editable) Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.xs)) {
            BrainButton(stringResource(Res.string.bg_roles_confirm), onConfirm, height = 34.dp)
            BrainButton(stringResource(Res.string.bg_roles_change), onChange, filled = false, height = 34.dp)
        }
    }
}

/** Several roles can be ticked; the most cautious one decides what counts. The list can never be empty (clearing a role is a different edit). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RolePickerDialog(name: String, current: List<String>, onDismiss: () -> Unit, onSave: (List<String>) -> Unit) {
    val c = BrainTheme.colors
    var chosen by remember { mutableStateOf(current.ifEmpty { listOf("spending") }) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.bg_roles_pick_title, name), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.bg_roles_pick_hint), style = BrainType.bodySmall, color = c.t2)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    CASHFLOW_ROLES.forEach { role ->
                        BrainChip(roleLabel(role), selected = role in chosen, onClick = { chosen = BudgetMath.toggleRole(chosen, role, CASHFLOW_ROLES) })
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(chosen) }) { Text(stringResource(Res.string.bg_roles_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.bg_edit_cancel)) } },
        containerColor = c.s1,
    )
}

// ── own-transfer pairing review ────────────────────────────────────────────

@Composable
private fun PairsCard(t: CashflowTransfers, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.months_short)
    BrainCard {
        Text(stringResource(Res.string.bg_pairs_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.bg_pairs_intro), style = BrainType.meta, color = c.t3)
        if (t.pairs.isEmpty() && t.queue.isEmpty() && t.confirmed.isEmpty()) Text(stringResource(Res.string.bg_pairs_none), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        if (t.pairs.isNotEmpty()) {
            Text(stringResource(Res.string.bg_pairs_auto, t.pairs.size), style = BrainType.label, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            t.pairs.forEach { p ->
                Text(
                    stringResource(Res.string.bg_pairs_row, p.outName, p.inName, FinanceFormat.money(p.amount, cur, style)) + " · " + BudgetMath.shortDate(p.outDay, months),
                    style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(top = Space.xs),
                )
            }
        }
        if (t.queue.isNotEmpty()) {
            Text(stringResource(Res.string.bg_pairs_queue), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
            t.queue.forEach { q -> QueueEntry(q, cur, style, editable, session) }
        }
        if (t.confirmed.isNotEmpty()) {
            Text(stringResource(Res.string.bg_pairs_confirmed), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
            t.confirmed.forEach { p -> ConfirmedRow(p, cur, style, months, editable, session) }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun QueueEntry(q: PairQueueEntry, cur: String, style: NumberStyle, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        val amount = FinanceFormat.money(q.amount, cur, style)
        q.options.forEachIndexed { i, o ->
            Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Text(stringResource(Res.string.bg_pairs_queue_row, amount, i + 1, o.days), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
                if (editable) BrainButton(stringResource(Res.string.bg_pairs_confirm), { session.cashflow.propose(CashflowEdit.PairConfirm(o.out, o.inTx)) }, filled = false, height = 34.dp)
            }
        }
        if (q.truncated) Text(stringResource(Res.string.bg_pairs_queue_more), style = BrainType.meta, color = c.t3)
    }
}

@Composable
private fun ConfirmedRow(p: ConfirmedPair, cur: String, style: NumberStyle, months: List<String>, editable: Boolean, session: FinanceSession) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
        Text(
            stringResource(Res.string.bg_pairs_row, p.outName, p.inName, FinanceFormat.money(p.amount, cur, style)) + " · " + BudgetMath.shortDate(p.outDay, months),
            style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f),
        )
        if (editable) TextButton(onClick = { session.cashflow.propose(CashflowEdit.PairClear(p.outTx, p.inTx)) }) { Text(stringResource(Res.string.bg_pairs_unpair)) }
    }
}

// ── earmark of a reserve on a savings account ──────────────────────────────

@Composable
internal fun EarmarkDialog(reserve: Reserve, savings: List<AccountRole>, cur: String, style: NumberStyle, onDismiss: () -> Unit, onSave: (account: String, cents: Long) -> Unit) {
    val c = BrainTheme.colors
    var account by remember { mutableStateOf(savings.firstOrNull()?.account.orEmpty()) }
    var text by remember { mutableStateOf("") }
    val cents = BudgetMath.parseCents(text)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.bg_earmark_title, reserve.label), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.bg_earmark_hint), style = BrainType.bodySmall, color = c.t2)
                if (savings.size > 1) {
                    Text(stringResource(Res.string.bg_earmark_account), style = BrainType.meta, color = c.t3)
                    savings.forEach { a -> BrainChip(a.name.ifBlank { a.account }, selected = a.account == account, onClick = { account = a.account }) }
                }
                OutlinedTextField(
                    value = text, onValueChange = { text = it.take(12) }, singleLine = true,
                    label = { Text(stringResource(Res.string.bg_earmark_amount) + " (" + FinanceFormat.symbol(cur) + ")") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    isError = text.isNotEmpty() && cents == null,
                )
            }
        },
        confirmButton = { TextButton(onClick = { cents?.let { onSave(account, it) } }, enabled = cents != null && account.isNotEmpty()) { Text(stringResource(Res.string.bg_earmark_ok)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.bg_edit_cancel)) } },
        containerColor = c.s1,
    )
}

/** Account id to name: the roles route names the accounts that have a role or a suggestion, the accounts read names the rest. */
private fun accountNames(ui: CashflowUi): Map<String, String> {
    val out = LinkedHashMap<String, String>()
    (ui.accounts as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.accounts?.forEach { out[it.id] = it.name }
    (ui.roles as? io.github.enricof64.eri.finance.FinanceLoad.Ready)?.data?.let { r ->
        r.suggestions.forEach { if (it.name.isNotBlank()) out[it.account] = it.name }
        r.roles.forEach { if (it.name.isNotBlank()) out[it.account] = it.name }
    }
    return out
}
