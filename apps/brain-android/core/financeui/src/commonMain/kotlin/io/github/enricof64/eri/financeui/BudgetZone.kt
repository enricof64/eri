// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.finance.CashflowUi
import io.github.enricof64.eri.finance.EditFailure
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.PendingEdit
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

private enum class ZoneView { MONTH, CASH, FLOWS }

/**
 * The «Budget» tab (docs/dev/eri-finance-cashflow.md): This month, Cash and year, and the existing Flows. It exists only while the server says the
 * cash-flow layer is on; when `cashflow/status` does not answer (a part is off, an older server) the person sees the Flows screen exactly as before.
 */
@Composable
internal fun BudgetZone(session: FinanceSession, envelopes: Boolean, editable: Boolean) {
    LaunchedEffect(session) { session.cashflow.start(envelopes) }
    val ui by session.cashflow.state.collectAsState()
    var view by rememberSaveable { mutableStateOf(ZoneView.MONTH.name) }
    var roles by rememberSaveable { mutableStateOf(false) }
    var activities by rememberSaveable { mutableStateOf(false) }
    when (val st = ui.status) {
        is FinanceLoad.Loading -> LoadBox(st, session.cashflow::reload) { }
        is FinanceLoad.Unavailable -> CashflowScreen(session, envelopes)    // no layer for this person or server: the tab is the Flows screen, unchanged
        is FinanceLoad.Ready -> if (roles) {
            RolesScreen(session, ui, editable, onBack = { roles = false })
        } else if (activities) {
            ActivityScreen(session, onBack = { activities = false })
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
                val zone = ZoneView.valueOf(view)
                Segmented(ZoneView.entries, zone, { zoneLabel(it) }, { view = it.name }, Modifier.fillMaxWidth())
                when (zone) {
                    ZoneView.MONTH -> MonthScreen(session, ui, editable, onRoles = { roles = true }, onActivities = { activities = true })
                    ZoneView.CASH -> CashScreen(session, ui, editable)
                    ZoneView.FLOWS -> CashflowScreen(session, envelopes)
                }
            }
        }
    }
    EditHost(ui, session)
}

@Composable
private fun zoneLabel(v: ZoneView): String = stringResource(
    when (v) {
        ZoneView.MONTH -> Res.string.bg_zone_month
        ZoneView.CASH -> Res.string.bg_zone_cash
        ZoneView.FLOWS -> Res.string.bg_zone_flows
    },
)

/** The title row of a screen reached from the zone (accounts and roles): a back arrow and the name. */
@Composable
internal fun SubHeader(title: String, onBack: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.bg_back), tint = BrainTheme.colors.t2) }
        Text(title, style = BrainType.cardTitle, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
    }
}

/**
 * The confirmation of an edit and what went wrong with the last one. An edit is never optimistic: the dialog shows the server's own preview of what
 * would change, and only «Confirm» writes. A failure is said in words (a stale write also shows the new preview).
 */
@Composable
internal fun EditHost(ui: CashflowUi, session: FinanceSession) {
    val c = BrainTheme.colors
    ui.pending?.let { p -> ConfirmDialog(p, BudgetMath.describe(p.edit, ui), rememberBudgetCurrency(session), ui.busy, stale = ui.failure == EditFailure.Stale, onConfirm = session.cashflow::confirm, onCancel = session.cashflow::cancel) }
    val f = ui.failure
    if (f != null && f != EditFailure.Stale && ui.pending == null) {
        val text = when (f) {
            EditFailure.NeedsCard -> stringResource(Res.string.bg_edit_needs_card)
            EditFailure.Off -> stringResource(Res.string.bg_edit_off)
            is EditFailure.Invalid -> stringResource(Res.string.bg_edit_invalid, f.message)
            else -> stringResource(Res.string.bg_edit_error)
        }
        AlertDialog(
            onDismissRequest = session.cashflow::dismissFailure,
            confirmButton = { TextButton(onClick = session.cashflow::dismissFailure) { Text(stringResource(Res.string.bg_edit_dismiss)) } },
            text = { Text(text, style = BrainType.body, color = c.t1) },
            containerColor = c.s1,
        )
    }
}

@Composable
private fun ConfirmDialog(p: PendingEdit, summary: BudgetMath.EditSummary, cur: String, busy: Boolean, stale: Boolean, onConfirm: () -> Unit, onCancel: () -> Unit) {
    val c = BrainTheme.colors
    val style = rememberNumberStyle()
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        title = { Text(stringResource(Res.string.bg_edit_title), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(Modifier.semantics { liveRegion = LiveRegionMode.Polite }, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                if (stale) Text(stringResource(Res.string.bg_edit_stale), style = BrainType.bodySmall, color = c.amber)
                Text(editHeadline(summary, cur, style), style = BrainType.body, color = c.t1)
                // the server's own sentence (English) says exactly what changes behind the headline; it is the only description of which movements a pair means
                if (p.prepared.preview.isNotBlank()) {
                    Text(stringResource(Res.string.bg_edit_detail), style = BrainType.overline, color = c.t3)
                    Text(p.prepared.preview, style = BrainType.meta, color = c.t2)
                }
            }
        },
        confirmButton = { TextButton(onClick = onConfirm, enabled = !busy) { Text(stringResource(Res.string.bg_edit_confirm)) } },
        dismissButton = { TextButton(onClick = onCancel, enabled = !busy) { Text(stringResource(Res.string.bg_edit_cancel)) } },
        containerColor = c.s1,
    )
}

/** The currency of the amounts of the zone: the spendable and forecast bodies carry none, so the overview's is used once it is known. */
@Composable
internal fun rememberBudgetCurrency(session: FinanceSession): String {
    val ov by session.today.state.collectAsState()
    return (ov.overview as? FinanceLoad.Ready)?.data?.meta?.currency ?: "EUR"
}

/** The one-line headline of an edit in the language of the screen, from [BudgetMath.describe]. */
@Composable
private fun editHeadline(e: BudgetMath.EditSummary, cur: String, style: NumberStyle): String {
    val money = e.amountCents?.let { FinanceFormat.money(it / 100.0, cur, style, cents = it % 100L != 0L) }.orEmpty()
    val roles = e.roles.map { roleLabel(it) }.joinToString(" · ")
    val res = when (e.kind) {
        "role_set" -> Res.string.bg_h_role_set
        "role_clear" -> Res.string.bg_h_role_clear
        "pair_confirm" -> Res.string.bg_h_pair_confirm
        "pair_clear" -> Res.string.bg_h_pair_clear
        "occ_mark_paid" -> Res.string.bg_h_occ_mark_paid
        "occ_skip" -> Res.string.bg_h_occ_skip
        "occ_confirm" -> Res.string.bg_h_occ_confirm
        "occ_reject" -> Res.string.bg_h_occ_reject
        "occ_undo" -> Res.string.bg_h_occ_undo
        "rec_accept" -> Res.string.bg_h_rec_accept
        "rec_ignore" -> Res.string.bg_h_rec_ignore
        "rec_edit" -> Res.string.bg_h_rec_edit
        "reserve_set" -> Res.string.bg_h_reserve_set
        "reserve_clear" -> Res.string.bg_h_reserve_clear
        "earmark_set" -> Res.string.bg_h_earmark_set
        "earmark_clear" -> Res.string.bg_h_earmark_clear
        "goal_set" -> Res.string.bg_h_goal_set
        "goal_clear" -> Res.string.bg_h_goal_clear
        "debt_set" -> Res.string.bg_h_debt_set
        "alloc_set" -> Res.string.bg_h_alloc_set
        "alloc_reduce" -> Res.string.bg_h_alloc_reduce
        else -> Res.string.bg_h_debt_close
    }
    return stringResource(res, e.subject, if (e.kind == "role_set") roles else money)
}
