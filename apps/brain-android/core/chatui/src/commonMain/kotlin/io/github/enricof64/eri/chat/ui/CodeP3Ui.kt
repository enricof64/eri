// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.CodeBudgetView
import io.github.enricof64.eri.chat.code.CodeErrorKind
import io.github.enricof64.eri.chat.code.CodeErrors
import io.github.enricof64.eri.chat.code.CodeFormat
import io.github.enricof64.eri.shared.history.CodeCost
import io.github.enricof64.eri.shared.history.CodeMemory
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** The localized text of a known ERI Code / paid-model error (P3). */
fun codeErrorRes(kind: CodeErrorKind): org.jetbrains.compose.resources.StringResource = when (kind) {
    CodeErrorKind.DISK_LOW -> Res.string.code_err_disk_low
    CodeErrorKind.RUNNER_DOWN -> Res.string.code_err_runner_down
    CodeErrorKind.NOT_CONFIGURED -> Res.string.code_err_not_configured
    CodeErrorKind.STATE -> Res.string.code_err_state
    CodeErrorKind.MODEL -> Res.string.code_err_model
    CodeErrorKind.BUDGET_EXCEEDED -> Res.string.code_err_budget_exceeded
    CodeErrorKind.FORBIDDEN -> Res.string.code_err_forbidden
    CodeErrorKind.ENGINE_EXIT -> Res.string.code_err_engine_exit
    CodeErrorKind.SANDBOX_NETWORK -> Res.string.code_err_sandbox_network
    CodeErrorKind.SANDBOX_START -> Res.string.code_err_sandbox_start
    CodeErrorKind.WORKSPACE_MISSING -> Res.string.code_err_workspace_missing
    CodeErrorKind.RUNNER_RESTART -> Res.string.code_err_runner_restart
    CodeErrorKind.BUDGET_CALLS -> Res.string.code_err_budget_calls
    CodeErrorKind.BUDGET_WALL -> Res.string.code_err_budget_wall
    CodeErrorKind.STALL -> Res.string.code_err_stall
    CodeErrorKind.LOOP -> Res.string.code_err_loop
    CodeErrorKind.MODEL_ERROR -> Res.string.code_err_model_error
    CodeErrorKind.AUTO_CAP_WALL -> Res.string.code_err_auto_cap_wall
    CodeErrorKind.AUTO_CAP_CALLS -> Res.string.code_err_auto_cap_calls
    CodeErrorKind.AUTO_CAP_FAILURES -> Res.string.code_err_auto_cap_failures
    CodeErrorKind.AUTO_PAUSED_FAILURES -> Res.string.code_err_auto_paused_failures
    CodeErrorKind.AUTO_CONFIRM -> Res.string.code_err_auto_confirm
    CodeErrorKind.MODE_WORKSPACE -> Res.string.code_err_mode_workspace
    CodeErrorKind.OPENSPEC_CONSENT -> Res.string.code_err_openspec_consent
    CodeErrorKind.MODE_NOT_STRICTER -> Res.string.code_err_mode_not_stricter
    CodeErrorKind.MODE_BUSY -> Res.string.code_err_mode_busy
    CodeErrorKind.PLAN_NONE -> Res.string.code_err_plan_none
    CodeErrorKind.PLAN_FEEDBACK -> Res.string.code_err_plan_feedback
    CodeErrorKind.PLAN_STATE -> Res.string.code_err_plan_state
    CodeErrorKind.PLAN_BUSY -> Res.string.code_err_plan_busy
    CodeErrorKind.SPACE_FORBIDDEN -> Res.string.code_err_space_forbidden
    CodeErrorKind.PROJECT_REQUIRED -> Res.string.code_err_project_required
    CodeErrorKind.NOT_PRIMARY -> Res.string.code_err_not_primary
    CodeErrorKind.MODE_WORK -> Res.string.code_err_mode_work
    CodeErrorKind.PERSONAL_ONLY -> Res.string.code_err_personal_only
    CodeErrorKind.MANAGE_FORBIDDEN -> Res.string.code_err_manage_forbidden
    CodeErrorKind.WORK_ONLY -> Res.string.code_err_work_only
}

@Composable
fun moneyText(amount: Double, currency: String?): String = CodeFormat.money(amount, currency, decimalComma())

/** «a pagamento» / "paid". */
@Composable
fun PaidBadge(modifier: Modifier = Modifier) {
    Text(stringResource(Res.string.code_model_paid), style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.amber, maxLines = 1,
        modifier = modifier.clip(CircleShape).background(BrainTheme.colors.amberContainer).padding(horizontal = Space.sm, vertical = 2.dp))
}

/**
 * Where a model runs, as a small coloured tag right of its name (SPEC §197): «API» (lilac), «locale» on the
 * owner's server (blue), «telefono» on the device (green). Replaces the yellow «a pagamento» badge in pickers.
 */
@Composable
fun ModelTag(loc: io.github.enricof64.eri.shared.history.ModelLocation, modifier: Modifier = Modifier) {
    val (fg, bg) = when (loc) {
        io.github.enricof64.eri.shared.history.ModelLocation.API -> BrainTheme.colors.lilac to BrainTheme.colors.lilacContainer
        io.github.enricof64.eri.shared.history.ModelLocation.SERVER ->
            androidx.compose.ui.graphics.Color(0xFF8DBBFF) to androidx.compose.ui.graphics.Color(0xFF16304F)
        io.github.enricof64.eri.shared.history.ModelLocation.LOCAL -> BrainTheme.colors.aqua to BrainTheme.colors.aquaContainer
    }
    Text(locationTag(loc), style = MaterialTheme.typography.labelSmall, color = fg, maxLines = 1,
        modifier = modifier.clip(CircleShape).background(bg).padding(horizontal = Space.sm, vertical = 2.dp))
}

/** The detail line of a model in a picker: label, «a pagamento», price per Mtok, why unavailable. */
@Composable
fun modelDetail(m: CodeModelInfo, withLabel: Boolean = true, withPaid: Boolean = true): String {
    val comma = decimalComma()
    val price = CodeFormat.pricePerMtok(m.cost, comma)?.let { (i, o) -> stringResource(Res.string.code_price_mtok, i, o) }
    return listOfNotNull(
        m.label.ifBlank { null }?.takeIf { withLabel && it != m.id },
        if (m.paid && withPaid) stringResource(Res.string.code_model_paid) else null,
        io.github.enricof64.eri.chat.conversation.ChatModels.vendorName(m.vendor),
        if (io.github.enricof64.eri.chat.conversation.ChatModels.isSpaceKey(m)) stringResource(Res.string.model_space_key) else null,
        price,
        m.reason?.let { stringResource(Res.string.code_model_unavailable, it) },
    ).joinToString(" · ")
}

/**
 * SPEC §125, §722: a Code session's model as people read it — «Qwen 3.8 27B · Alto»: the name and the picker's «Effort» word
 * (the chip of ERI Chat's composer says the same level); the raw [fallback] id only from an older server.
 */
@Composable
fun codeModelText(ref: io.github.enricof64.eri.shared.history.CodeModelRef?, fallback: String?): String? {
    val r = ref?.reasoning?.takeIf { it.isNotBlank() }?.let { effortName(it) }
    return io.github.enricof64.eri.chat.code.CodeModelChoice.display(ref, fallback) { r ?: it }
}

/** SPEC §125, §722: a model picked in the new-session form, by name, with its effort. */
@Composable
fun codeModelText(rows: List<CodeModelInfo>, id: String?, reasoning: String?): String? {
    val name = io.github.enricof64.eri.chat.code.CodeModelChoice.label(rows, id) ?: return null
    return listOfNotNull(name, reasoning?.let { effortName(it) }).joinToString(" · ")
}

/** The compact picker tag of [ModelLocation]: «Server» / «Locale» / «API». */
@Composable
fun locationTag(loc: ModelLocation): String = stringResource(when (loc) {
    ModelLocation.SERVER -> Res.string.model_tag_server
    ModelLocation.LOCAL -> Res.string.model_tag_local
    ModelLocation.API -> Res.string.model_tag_api
})

/** «Costo ≈ 0,42 $ (stima)». */
@Composable
fun costText(c: CodeCost): String {
    val amount = moneyText(c.amount, c.currency)
    return if (c.estimated) stringResource(Res.string.code_cost_estimated, amount) else stringResource(Res.string.code_cost, amount)
}

/** «LLM 12/60 · 3:10 / 20:00 · 45k token» with a thin bar of the fuller limit. */
@Composable
fun BudgetBar(b: CodeBudgetView, modifier: Modifier = Modifier) {
    val parts = listOfNotNull(
        if (b.maxLlmCalls > 0) stringResource(Res.string.code_budget_calls, b.llmCalls, b.maxLlmCalls) else null,
        if (b.wallS > 0) stringResource(Res.string.code_budget_time, CodeFormat.duration(b.elapsedS), CodeFormat.duration(b.wallS)) else null,
        if (b.tokens > 0) stringResource(Res.string.code_budget_tokens, CodeFormat.tokens(b.tokens)) else null,
    )
    Column(modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Text(parts.joinToString(" · "), style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(3.dp))
        val f = b.fraction
        LinearProgressIndicator(
            progress = { f },
            color = if (f >= 0.85f) BrainTheme.colors.amber else BrainTheme.colors.aqua,
            trackColor = MaterialTheme.colorScheme.surfaceContainerHighest,
            drawStopIndicator = {},
            modifier = Modifier.fillMaxWidth().height(3.dp).clip(CircleShape),
        )
    }
}

/** «Contesto: 2 sessioni · grafo · 1 lezione». */
@Composable
fun ContextChip(m: CodeMemory) {
    val parts = listOfNotNull(
        if (m.sessions > 0) pluralStringResource(Res.plurals.code_context_sessions, m.sessions, m.sessions) else null,
        if (m.graph) stringResource(Res.string.code_context_graph) else null,
        if (m.lessons > 0) pluralStringResource(Res.plurals.code_context_lessons, m.lessons, m.lessons) else null,
        if (m.doc) stringResource(Res.string.code_context_doc) else null,
    )
    Row(Modifier.padding(vertical = 2.dp).clip(CircleShape).background(BrainTheme.colors.lilacContainer)
        .padding(horizontal = Space.sm, vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Rounded.Psychology, null, Modifier.size(14.dp), tint = BrainTheme.colors.lilac)
        Spacer(Modifier.width(4.dp))
        Text(stringResource(Res.string.code_context, parts.joinToString(" · ")), style = MaterialTheme.typography.labelSmall,
            color = BrainTheme.colors.lilac, maxLines = 1)
    }
}

@Composable
fun ParkedNote() {
    Row(Modifier.padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Rounded.Inventory2, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(Space.xs))
        Text(stringResource(Res.string.code_parked), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** The last failure of a session in the user's language, with «Riprendi» when the server says it makes sense. */
@Composable
fun CodeErrorCard(e: CodeErrors.Shown, resumeEnabled: Boolean, onResume: () -> Unit) {
    val text = e.kind?.let { stringResource(codeErrorRes(it)) } ?: e.message.ifBlank { e.code.orEmpty() }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .background(BrainTheme.colors.roseContainer).padding(Space.md)) {
        Row(verticalAlignment = Alignment.Top) {
            Icon(Icons.Rounded.WarningAmber, null, Modifier.size(18.dp), tint = BrainTheme.colors.rose)
            Spacer(Modifier.width(Space.sm))
            Column(Modifier.weight(1f)) {
                Text(text, style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.rose)
                // a known code: the server's own words as detail, when they add something
                if (e.kind != null && e.message.isNotBlank()) Text(e.message, style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 2.dp))
            }
        }
        if (e.resumable) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            TextButton(onClick = onResume, enabled = resumeEnabled) { Text(stringResource(Res.string.code_resume)) }
        }
    }
}

@Composable
fun SummaryCard(summary: String) {
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .background(MaterialTheme.colorScheme.surfaceContainer).padding(Space.md)) {
        Text(stringResource(Res.string.code_summary), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
        Spacer(Modifier.height(Space.xs))
        Text(summary, style = MaterialTheme.typography.bodyMedium)
    }
}

/** Before the FIRST paid turn of a conversation: the model, its price and the cost note; asked once per conversation. */
@Composable
fun PaidConfirmDialog(c: io.github.enricof64.eri.chat.conversation.PaidConfirm, onConfirm: () -> Unit, onDismiss: () -> Unit) {
    val m = c.model
    val comma = decimalComma()
    val price = CodeFormat.pricePerMtok(m.cost, comma)?.let { (i, o) -> stringResource(Res.string.code_price_mtok, i, o) }
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.model_paid_confirm_title)) },
        text = {
            Column {
                Text(stringResource(Res.string.model_paid_confirm_text, m.label.ifBlank { m.id }))
                price?.let { Text(it, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
                    modifier = Modifier.padding(top = Space.sm)) }
                m.costNote?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall,
                    color = BrainTheme.colors.amber, modifier = Modifier.padding(top = Space.sm)) }
                // SPEC §73: what leaves the server, said where the choice is made
                if (io.github.enricof64.eri.chat.conversation.ChatModels.isCloud(m)) {
                    Text(stringResource(Res.string.model_cloud_privacy), style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(top = Space.sm))
                }
            }
        },
        confirmButton = { TextButton(onClick = onConfirm) { Text(stringResource(Res.string.model_paid_confirm_ok)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}
