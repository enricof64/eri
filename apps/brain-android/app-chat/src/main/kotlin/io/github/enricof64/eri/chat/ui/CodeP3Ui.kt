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
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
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
import java.text.DecimalFormatSymbols
import java.util.Locale
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** The localized text of a known ERI Code / paid-model error (P3). */
fun codeErrorRes(kind: CodeErrorKind): Int = when (kind) {
    CodeErrorKind.DISK_LOW -> R.string.code_err_disk_low
    CodeErrorKind.RUNNER_DOWN -> R.string.code_err_runner_down
    CodeErrorKind.NOT_CONFIGURED -> R.string.code_err_not_configured
    CodeErrorKind.STATE -> R.string.code_err_state
    CodeErrorKind.MODEL -> R.string.code_err_model
    CodeErrorKind.BUDGET_EXCEEDED -> R.string.code_err_budget_exceeded
    CodeErrorKind.FORBIDDEN -> R.string.code_err_forbidden
    CodeErrorKind.ENGINE_EXIT -> R.string.code_err_engine_exit
    CodeErrorKind.SANDBOX_NETWORK -> R.string.code_err_sandbox_network
    CodeErrorKind.SANDBOX_START -> R.string.code_err_sandbox_start
    CodeErrorKind.WORKSPACE_MISSING -> R.string.code_err_workspace_missing
    CodeErrorKind.RUNNER_RESTART -> R.string.code_err_runner_restart
    CodeErrorKind.BUDGET_CALLS -> R.string.code_err_budget_calls
    CodeErrorKind.BUDGET_WALL -> R.string.code_err_budget_wall
    CodeErrorKind.STALL -> R.string.code_err_stall
    CodeErrorKind.LOOP -> R.string.code_err_loop
    CodeErrorKind.MODEL_ERROR -> R.string.code_err_model_error
    CodeErrorKind.AUTO_CAP_WALL -> R.string.code_err_auto_cap_wall
    CodeErrorKind.AUTO_CAP_CALLS -> R.string.code_err_auto_cap_calls
    CodeErrorKind.AUTO_CAP_FAILURES -> R.string.code_err_auto_cap_failures
    CodeErrorKind.AUTO_PAUSED_FAILURES -> R.string.code_err_auto_paused_failures
    CodeErrorKind.AUTO_CONFIRM -> R.string.code_err_auto_confirm
    CodeErrorKind.MODE_WORKSPACE -> R.string.code_err_mode_workspace
    CodeErrorKind.OPENSPEC_CONSENT -> R.string.code_err_openspec_consent
    CodeErrorKind.MODE_NOT_STRICTER -> R.string.code_err_mode_not_stricter
    CodeErrorKind.MODE_BUSY -> R.string.code_err_mode_busy
    CodeErrorKind.PLAN_NONE -> R.string.code_err_plan_none
    CodeErrorKind.PLAN_FEEDBACK -> R.string.code_err_plan_feedback
    CodeErrorKind.PLAN_STATE -> R.string.code_err_plan_state
    CodeErrorKind.PLAN_BUSY -> R.string.code_err_plan_busy
    CodeErrorKind.SPACE_FORBIDDEN -> R.string.code_err_space_forbidden
    CodeErrorKind.PROJECT_REQUIRED -> R.string.code_err_project_required
    CodeErrorKind.NOT_PRIMARY -> R.string.code_err_not_primary
    CodeErrorKind.MODE_WORK -> R.string.code_err_mode_work
    CodeErrorKind.PERSONAL_ONLY -> R.string.code_err_personal_only
    CodeErrorKind.MANAGE_FORBIDDEN -> R.string.code_err_manage_forbidden
    CodeErrorKind.WORK_ONLY -> R.string.code_err_work_only
}

/** The user's locale writes decimals with a comma (0,012). */
@Composable
fun decimalComma(): Boolean {
    val locale = LocalConfiguration.current.locales[0] ?: Locale.ROOT
    return DecimalFormatSymbols.getInstance(locale).decimalSeparator == ','
}

@Composable
fun moneyText(amount: Double, currency: String?): String = CodeFormat.money(amount, currency, decimalComma())

/** «a pagamento» / "paid". */
@Composable
fun PaidBadge(modifier: Modifier = Modifier) {
    Text(stringResource(Res.string.code_model_paid), style = MaterialTheme.typography.labelSmall, color = BrainColors.Amber, maxLines = 1,
        modifier = modifier.clip(CircleShape).background(BrainTheme.colors.amberContainer).padding(horizontal = Space.sm, vertical = 2.dp))
}

/**
 * Where a model runs, as a small coloured tag right of its name (SPEC §197): «API» (lilac), «locale» on the
 * owner's server (blue), «telefono» on the device (green). Replaces the yellow «a pagamento» badge in pickers.
 */
@Composable
fun ModelTag(loc: io.github.enricof64.eri.shared.history.ModelLocation, modifier: Modifier = Modifier) {
    val (fg, bg) = when (loc) {
        io.github.enricof64.eri.shared.history.ModelLocation.API -> BrainColors.Lilac to BrainColors.LilacContainer
        io.github.enricof64.eri.shared.history.ModelLocation.SERVER ->
            androidx.compose.ui.graphics.Color(0xFF8DBBFF) to androidx.compose.ui.graphics.Color(0xFF16304F)
        io.github.enricof64.eri.shared.history.ModelLocation.LOCAL -> BrainColors.Aqua to BrainColors.AquaContainer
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
 * SPEC §125: a Code session's model as people read it — «Qwen 3.8 27B · Ragiona · Alto»
 * (the chat selector's words); the raw [fallback] id only from an older server.
 */
@Composable
fun codeModelText(ref: io.github.enricof64.eri.shared.history.CodeModelRef?, fallback: String?): String? {
    val r = ref?.reasoning?.takeIf { it.isNotBlank() }?.let { reasoningOptionLabel(it) }
    return io.github.enricof64.eri.chat.code.CodeModelChoice.display(ref, fallback) { r ?: it }
}

/** SPEC §125: a model picked in the new-session form, by name, with its reasoning option. */
@Composable
fun codeModelText(rows: List<CodeModelInfo>, id: String?, reasoning: String?): String? {
    val name = io.github.enricof64.eri.chat.code.CodeModelChoice.label(rows, id) ?: return null
    return listOfNotNull(name, reasoning?.let { reasoningOptionLabel(it) }).joinToString(" · ")
}

/** The compact picker tag of [ModelLocation]: «Server» / «Locale» / «API». */
@Composable
fun locationTag(loc: ModelLocation): String = stringResource(when (loc) {
    ModelLocation.SERVER -> R.string.model_tag_server
    ModelLocation.LOCAL -> R.string.model_tag_local
    ModelLocation.API -> R.string.model_tag_api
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
            color = if (f >= 0.85f) BrainColors.Amber else BrainColors.Aqua,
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
        Icon(Icons.Rounded.Psychology, null, Modifier.size(14.dp), tint = BrainColors.Lilac)
        Spacer(Modifier.width(4.dp))
        Text(stringResource(Res.string.code_context, parts.joinToString(" · ")), style = MaterialTheme.typography.labelSmall,
            color = BrainColors.Lilac, maxLines = 1)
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
            Icon(Icons.Rounded.WarningAmber, null, Modifier.size(18.dp), tint = BrainColors.Rose)
            Spacer(Modifier.width(Space.sm))
            Column(Modifier.weight(1f)) {
                Text(text, style = MaterialTheme.typography.bodyMedium, color = BrainColors.Rose)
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
                    color = BrainColors.Amber, modifier = Modifier.padding(top = Space.sm)) }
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
