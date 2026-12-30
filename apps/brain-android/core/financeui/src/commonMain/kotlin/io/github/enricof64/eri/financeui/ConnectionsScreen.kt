// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.finance.BankConnection
import io.github.enricof64.eri.finance.ConnectionAccount
import io.github.enricof64.eri.finance.ConnectionAction
import io.github.enricof64.eri.finance.ConnectionOutcome
import io.github.enricof64.eri.finance.ConnectionsController
import io.github.enricof64.eri.finance.ConnectionsView
import io.github.enricof64.eri.finance.FinanceReason
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** Text helpers of the page, pure so a test can pin them. Times come from the server in UTC. */
internal object ConnText {
    /** `2026-10-12 10:00 UTC` from an ISO timestamp; `-` when there is none. */
    fun stamp(iso: String?): String =
        if (iso.isNullOrBlank() || iso.length < 16 || iso[10] != 'T') iso?.take(10)?.ifBlank { "-" } ?: "-" else iso.take(10) + " " + iso.substring(11, 16) + " UTC"

    /** `2026-10-12` from an ISO day or timestamp; `-` when there is none. */
    fun day(iso: String?): String = iso?.take(10)?.takeIf { it.length == 10 }.orEmpty().ifBlank { "-" }

    /** Which consent line applies: `expired`, `expiring`, `ok` or `unknown` (an unknown state from a newer server reads as unknown, never as fine). */
    fun consentKind(state: String): String = if (state in setOf("expired", "expiring", "ok")) state else "unknown"
}

private val PAUSE: Map<String, StringResource> = mapOf(
    "blocked" to Res.string.conn_pause_blocked, "rate_limited" to Res.string.conn_pause_rate_limited,
    "external_consumer" to Res.string.conn_pause_external_consumer, "endpoint_not_allowed" to Res.string.conn_pause_endpoint_not_allowed,
)
private val ERR: Map<String, StringResource> = mapOf(
    "consent_expired" to Res.string.conn_err_consent_expired, "rate_limited" to Res.string.conn_err_rate_limited,
    "provider_error" to Res.string.conn_err_provider_error, "provider_unconfigured" to Res.string.conn_err_provider_unconfigured,
    "ledger_unavailable" to Res.string.conn_err_ledger_unavailable, "raw_ledger" to Res.string.conn_err_raw_ledger,
    "unexpected" to Res.string.conn_err_unexpected,
)
private val WHY: Map<String, StringResource> = mapOf(
    "daily_budget" to Res.string.conn_why_daily_budget, "already_synced_today" to Res.string.conn_why_already_synced_today,
    "ledger_unavailable" to Res.string.conn_why_ledger_unavailable, "consent_expired" to Res.string.conn_why_consent_expired,
    "no_accounts" to Res.string.conn_why_no_accounts, "blocked" to Res.string.conn_why_blocked, "rate_limited" to Res.string.conn_why_rate_limited,
    "external_consumer" to Res.string.conn_why_external_consumer, "endpoint_not_allowed" to Res.string.conn_why_endpoint_not_allowed,
    "min_interval" to Res.string.conn_why_min_interval,
)

/** The words of a server code; a code this app does not know falls back to the server's own sentence, then to a generic line, never to nothing. */
@Composable
private fun word(map: Map<String, StringResource>, code: String, fallback: String, other: StringResource): String =
    map[code]?.let { stringResource(it) } ?: fallback.ifBlank { stringResource(other) }

private fun providerName(id: String): String = when (id) { "enable_banking" -> "Enable Banking"; "powens" -> "Powens"; else -> id }

/** The page, full screen over the shell (opened from Settings). [writes] = the server lets the app ask for cards (`app_writes`). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ConnectionsScreen(controller: ConnectionsController, writes: Boolean, close: () -> Unit) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    var confirm by remember { mutableStateOf<BankConnection?>(null) }
    Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.sm),
            verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
            TextButton(close) { Text(stringResource(Res.string.back), style = BrainType.label, color = BrainTheme.colors.t2) }
            Text(stringResource(Res.string.conn_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1, modifier = Modifier.semantics { heading() })
            ActionCard(ui.action, controller)
            LoadBox(ui.view, onRetry = controller::reload) { v: ConnectionsView ->
                BrainCard {
                    Text(stringResource(Res.string.conn_body), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                    Text(stringResource(Res.string.conn_note, v.staleDays), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.xs))
                    if (v.connections.isEmpty()) Text(stringResource(Res.string.conn_none), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.sm))
                    if (v.withoutFeed > 0) Text(stringResource(Res.string.conn_without_feed, v.withoutFeed), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.xs))
                    if (writes && v.connections.isNotEmpty()) {
                        OutlinedButton({ controller.syncNow() }, enabled = !ui.busy && v.connections.any { it.sync.can }, modifier = Modifier.padding(top = Space.sm)) { Text(stringResource(Res.string.conn_sync_all)) }
                    }
                }
                v.connections.forEach { c -> ConnectionCard(c, v.staleDays, writes, ui.busy, controller) { confirm = c } }
            }
        }
    }
    confirm?.let { c ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            text = { Text(stringResource(Res.string.conn_remove_confirm, c.bank.ifBlank { c.institutionId })) },
            confirmButton = { TextButton({ confirm = null; controller.remove(c) }) { Text(stringResource(Res.string.conn_remove_yes)) } },
            dismissButton = { TextButton({ confirm = null }) { Text(stringResource(Res.string.dialog_cancel)) } },
        )
    }
}

@Composable
private fun ActionCard(action: ConnectionAction, controller: ConnectionsController) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    when (action) {
        is ConnectionAction.Idle -> Unit
        is ConnectionAction.Waiting -> BrainCard {
            Text(stringResource(Res.string.conn_waiting_title), style = BrainType.cardTitle, color = c.t1)
            Text(stringResource(Res.string.conn_waiting_body), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs))
            TextButton(controller::stopWaiting) { Text(stringResource(Res.string.conn_waiting_stop)) }
        }
        is ConnectionAction.Finished -> BrainCard {
            val o = action.outcome
            val ok = o is ConnectionOutcome.Done
            Text(stringResource(if (ok) Res.string.conn_done_title else Res.string.conn_notdone_title), style = BrainType.cardTitle, color = c.t1)
            val text = when (o) {
                is ConnectionOutcome.Done -> stringResource(when (action.kind) { "renew" -> Res.string.conn_done_renew; "remove" -> Res.string.conn_done_remove; else -> Res.string.conn_done_sync })
                is ConnectionOutcome.Refused -> o.detail
                is ConnectionOutcome.NotDone -> stringResource(when (o.status) { "denied", "cancelled" -> Res.string.conn_nodone_denied; "expired" -> Res.string.conn_nodone_expired; else -> Res.string.conn_nodone_failed })
                is ConnectionOutcome.Failed -> stringResource(if (o.reason == FinanceReason.DISABLED || o.reason == FinanceReason.NOT_FOUND) Res.string.conn_off else Res.string.conn_failed)
            }
            Text(text, style = BrainType.bodySmall, color = if (ok) c.t2 else c.amber, modifier = Modifier.padding(top = Space.xs))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                (o as? ConnectionOutcome.Done)?.openUrl?.let { url -> Button({ uri.openUri(url) }) { Text(stringResource(Res.string.conn_open_bank)) } }
                TextButton(controller::dismiss) { Text(stringResource(Res.string.conn_dismiss)) }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ConnectionCard(c: BankConnection, staleDays: Int, writes: Boolean, busy: Boolean, controller: ConnectionsController, askRemove: () -> Unit) {
    val col = BrainTheme.colors
    val date = rememberFriendlyDate()
    BrainCard {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(c.bank.ifBlank { c.institutionId }, style = BrainType.cardTitle, color = col.t1, modifier = Modifier.weight(1f))
            Text(providerName(c.provider), style = BrainType.meta, color = col.t3)
        }
        val k = c.consent
        val kind = ConnText.consentKind(k.state)
        val consent = when (kind) {
            "expired" -> stringResource(Res.string.conn_consent_expired, date(k.expiresAt).ifBlank { "-" })
            "expiring" -> stringResource(Res.string.conn_consent_expiring, date(k.expiresAt).ifBlank { "-" }, (k.daysLeft ?: 0).coerceAtLeast(0))
            "ok" -> stringResource(Res.string.conn_consent_ok, date(k.expiresAt).ifBlank { "-" }, (k.daysLeft ?: 0).coerceAtLeast(0))
            else -> stringResource(Res.string.conn_consent_unknown)
        }
        Text(consent, style = BrainType.bodySmall, color = if (kind == "expired" || kind == "expiring") col.amber else col.t2, modifier = Modifier.padding(top = Space.xs))
        Text(
            if (c.stale) stringResource(Res.string.conn_stale, staleDays) else stringResource(Res.string.conn_fresh),
            style = BrainType.meta, color = if (c.stale) col.amber else col.t3,
        )
        val last = c.lastOkAt?.let { ConnText.stamp(it) } ?: stringResource(Res.string.conn_never)
        Text(stringResource(Res.string.conn_last_ok, last), style = BrainType.meta, color = col.t3, modifier = Modifier.padding(top = Space.xs))
        Text(c.nextRunAt?.let { stringResource(Res.string.conn_next, ConnText.stamp(it)) } ?: stringResource(Res.string.conn_next_none), style = BrainType.meta, color = col.t3)
        Text(
            c.budget?.let { stringResource(Res.string.conn_calls, it.usedToday, it.allowedToday, it.remaining) } ?: stringResource(Res.string.conn_calls_unknown),
            style = BrainType.meta, color = col.t3,
        )
        c.paused?.let { p ->
            val why = word(PAUSE, p.code, p.message, Res.string.conn_why_other)
            Text(
                if (p.until.isNullOrBlank()) stringResource(Res.string.conn_paused, why) else stringResource(Res.string.conn_paused_until, why, p.until!!),
                style = BrainType.bodySmall, color = col.amber, modifier = Modifier.padding(top = Space.xs),
            )
        }
        c.lastError?.takeIf { it.code.isNotBlank() && it.code != "consent_expired" }?.let { e ->
            Text(stringResource(Res.string.conn_err_line, word(ERR, e.code, e.message, Res.string.conn_err_other)), style = BrainType.meta, color = col.t2, modifier = Modifier.padding(top = Space.xs))
        }
        if (!c.sync.can && c.paused == null) {
            val why = word(WHY, c.sync.code, c.sync.message, Res.string.conn_why_other)
            Text(why + (c.sync.nextAllowed?.takeIf { it.isNotBlank() }?.let { " $it" } ?: ""), style = BrainType.meta, color = col.t2, modifier = Modifier.padding(top = Space.xs))
        }
        c.accounts.forEach { a ->
            HorizontalDivider(color = col.line, modifier = Modifier.padding(top = Space.sm))
            AccountLine(a)
        }
        if (writes) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
                val first = c.accounts.firstOrNull()
                if (first != null) OutlinedButton({ controller.syncNow(first.id, c.bank) }, enabled = c.sync.can && !busy) { Text(stringResource(Res.string.conn_sync)) }
                if (c.canRenew) Button({ controller.renew(c) }, enabled = !busy) { Text(stringResource(Res.string.conn_renew)) }
                OutlinedButton(askRemove, enabled = !busy) { Text(stringResource(Res.string.conn_remove)) }
            }
            if (c.renewable) Text(stringResource(if (c.canRenew) Res.string.conn_renew_note else Res.string.conn_renew_manual), style = BrainType.meta, color = col.t3, modifier = Modifier.padding(top = Space.xs))
        }
    }
}

@Composable
private fun AccountLine(a: ConnectionAccount) {
    val col = BrainTheme.colors
    val date = rememberFriendlyDate()
    Column(Modifier.padding(top = Space.sm)) {
        Text(a.name + if (a.mask.isNotBlank()) "  ${a.mask}" else "", style = BrainType.body, color = col.t1)
        val last = if (a.lastDataAt.isNullOrBlank()) stringResource(Res.string.conn_acct_none) else stringResource(Res.string.conn_acct_last, date(a.lastDataAt))
        val behind = if (a.stale && (a.daysBehind ?: 0) > 0) " · " + stringResource(Res.string.conn_acct_behind, a.daysBehind ?: 0) else ""
        val calls = a.budget?.let { " · " + stringResource(Res.string.conn_acct_calls, it.usedToday, it.allowedToday) } ?: ""
        Text(last + behind + calls, style = BrainType.meta, color = if (a.stale) col.amber else col.t3)
    }
}
