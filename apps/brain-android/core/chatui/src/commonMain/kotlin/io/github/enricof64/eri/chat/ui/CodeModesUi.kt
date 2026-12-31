// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.code.CodeAutoView
import io.github.enricof64.eri.chatui.composer.modelPriceLabels
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodePlans
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodePlanTask
import io.github.enricof64.eri.shared.history.CodeRiskyItem
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue

// ── labels ──────────────────────────────────────────────────────────────────

@Composable
fun codeModeLabel(mode: String): String = stringResource(when (mode) {
    CodeMode.PLAN -> Res.string.code_mode_plan
    CodeMode.SEMI_AUTO -> Res.string.code_mode_semi_auto
    CodeMode.FULL_AUTO -> Res.string.code_mode_full_auto
    else -> Res.string.code_mode_classic
})

@Composable
fun codeModeLabelHelp(mode: String): String = stringResource(when (mode) {
    CodeMode.PLAN -> Res.string.code_mode_plan_help
    CodeMode.SEMI_AUTO -> Res.string.code_mode_semi_auto_help
    CodeMode.FULL_AUTO -> Res.string.code_mode_full_auto_help
    else -> Res.string.code_mode_classic_help
})

@Composable
fun planStateLabel(state: String?): String = stringResource(when (state) {
    CodePlans.EXPLORING -> Res.string.code_plan_state_exploring
    CodePlans.PROPOSED -> Res.string.code_plan_state_proposed
    CodePlans.REVISING -> Res.string.code_plan_state_revising
    CodePlans.APPROVED -> Res.string.code_plan_state_approved
    CodePlans.APPLYING -> Res.string.code_plan_state_applying
    CodePlans.BLOCKED -> Res.string.code_plan_state_blocked
    CodePlans.VERIFYING -> Res.string.code_plan_state_verifying
    CodePlans.ARCHIVED -> Res.string.code_plan_state_archived
    CodePlans.FAILED -> Res.string.code_plan_state_failed
    CodePlans.REJECTED -> Res.string.code_plan_state_rejected
    else -> Res.string.code_plan_state_none
})

@Composable
private fun PlanStateChip(state: String?) {
    val (fg, bg) = when (state) {
        CodePlans.PROPOSED, CodePlans.BLOCKED -> BrainTheme.colors.amber to BrainTheme.colors.amberContainer
        CodePlans.FAILED, CodePlans.REJECTED -> BrainTheme.colors.rose to BrainTheme.colors.roseContainer
        CodePlans.ARCHIVED -> BrainTheme.colors.t2 to BrainTheme.colors.s3
        null -> BrainTheme.colors.t2 to BrainTheme.colors.s3
        else -> BrainTheme.colors.aqua to BrainTheme.colors.aquaContainer
    }
    Text(planStateLabel(state), style = MaterialTheme.typography.labelSmall, color = fg, maxLines = 1,
        modifier = Modifier.clip(CircleShape).background(bg).padding(horizontal = Space.sm, vertical = 3.dp))
}

/** «Piano (3/7)» once there are tasks. */
@Composable
fun planTabTitle(o: OpenSession): String {
    val p = o.plan
    return if (p != null && p.total > 0) stringResource(Res.string.code_tab_plan_n, p.done, p.total) else stringResource(Res.string.code_tab_plan)
}

// ── new session: the mode picker ────────────────────────────────────────────

/** Unified code mode picker: Classic / Plan / Semi-auto / Full-auto, with option for plan_tasks and confirmations. */
@Composable
fun SessionModePicker(f: NewSessionForm, vm: CodeViewModel) {
    Section(stringResource(Res.string.code_session_mode))
    CodeMode.ALL.forEach { m ->
        val allowed = f.codeModeAllowed(m)
        ChoiceRow(f.codeMode == m, codeModeLabel(m), codeModeLabelHelp(m), enabled = allowed) {
            vm.editForm { it.copy(codeMode = m, planTasks = false) }
        }
    }
    if (!f.codeModeAllowed(CodeMode.PLAN)) {
        Text(stringResource(Res.string.code_smode_needs_git), style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs))
    }
    // Plan mode: show plan_tasks checkbox and OpenSpec consent
    if (f.codeMode == CodeMode.PLAN) {
        Row(
            Modifier.fillMaxWidth().padding(top = Space.sm).clip(MaterialTheme.shapes.medium)
                .toggleable(value = f.planTasks, role = Role.Checkbox) { v -> vm.editForm { it.copy(planTasks = v) } }
                .padding(vertical = Space.xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(checked = f.planTasks, onCheckedChange = null)
            Spacer(Modifier.width(Space.sm))
            Text(stringResource(Res.string.code_plan_tasks_option), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        }
    }
    // Semi-auto: what it never asks and what it asks (display only: the server applies the policy)
    if (f.codeMode == CodeMode.SEMI_AUTO) SemiAutoPolicyCard(Modifier.padding(top = Space.sm))
    // Semi-auto and Full-auto: show warning
    if (f.codeMode in CodeMode.AUTO) AutoWarning(Modifier.padding(top = Space.sm))
    // Full-auto: extra note about phone approval
    if (f.codeMode == CodeMode.FULL_AUTO) {
        Text(stringResource(Res.string.code_full_auto_phone_note), style = MaterialTheme.typography.bodySmall,
            color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.sm))
    }
    // OpenSpec consent or note
    if (f.needsOpenspecConsent) {
        Row(
            Modifier.fillMaxWidth().padding(top = Space.sm).clip(MaterialTheme.shapes.medium)
                .toggleable(value = f.openspecConsent, role = Role.Checkbox) { v -> vm.editForm { it.copy(openspecConsent = v) } }
                .padding(vertical = Space.xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(checked = f.openspecConsent, onCheckedChange = null)
            Spacer(Modifier.width(Space.sm))
            Text(stringResource(Res.string.code_openspec_consent), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        }
    } else if (f.codeMode == CodeMode.PLAN) {
        f.projectOpenspecSpecs?.let { n ->
            Text(pluralStringResource(Res.plurals.code_openspec_uses, n, n), style = MaterialTheme.typography.bodySmall,
                color = BrainTheme.colors.lilac, modifier = Modifier.padding(top = Space.xs))
        }
    }
}

/** What Semi-auto never asks and what it asks, in words (the same two lists as the PR: [SemiAutoPolicy] keeps the ids in step with the runner). */
@Composable
fun SemiAutoPolicyCard(modifier: Modifier = Modifier) {
    Column(modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).background(BrainTheme.colors.s3).padding(Space.md),
        verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        Text(stringResource(Res.string.code_semi_auto_never), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
        Text(stringResource(Res.string.code_semi_auto_asks), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
    }
}

@Composable
private fun AutoWarning(modifier: Modifier = Modifier) {
    Row(modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).background(BrainTheme.colors.amberDeep)
        .border(1.dp, BrainTheme.colors.amberContainer, MaterialTheme.shapes.medium).padding(Space.md), verticalAlignment = Alignment.Top) {
        Icon(Icons.Rounded.WarningAmber, null, Modifier.size(18.dp), tint = BrainTheme.colors.amber)
        Spacer(Modifier.width(Space.sm))
        Text(stringResource(Res.string.code_smode_auto_warning), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
    }
}

/** The confirm step before an Auto session: only after it `auto_confirmed: true` is sent. */
@Composable
fun AutoConfirmDialog(onConfirm: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(Icons.Rounded.WarningAmber, null, tint = BrainTheme.colors.amber) },
        title = { Text(stringResource(Res.string.code_auto_confirm_title)) },
        text = { Text(stringResource(Res.string.code_smode_auto_warning)) },
        confirmButton = { TextButton(onClick = onConfirm) { Text(stringResource(Res.string.code_auto_confirm_ok), color = BrainTheme.colors.amber) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

// ── session header: badge + «Cambia modalità» ───────────────────────────────

/** A pure label (no menu: the composer chip is the one switch, ticket #42). */
@Composable
fun ModeBadge(o: OpenSession, vm: CodeViewModel) {
    val mode = o.codeMode
    val (fg, bg) = when (mode) {
        CodeMode.SEMI_AUTO -> BrainTheme.colors.amber to BrainTheme.colors.amberContainer
        CodeMode.FULL_AUTO -> BrainTheme.colors.rose to BrainTheme.colors.roseContainer
        CodeMode.PLAN -> BrainTheme.colors.lilac to BrainTheme.colors.lilacContainer
        else -> MaterialTheme.colorScheme.onSurfaceVariant to MaterialTheme.colorScheme.surfaceContainerHigh
    }
    val label = stringResource(Res.string.code_mode_badge, codeModeLabel(mode))
    Row(
        Modifier.clip(CircleShape).background(bg).padding(horizontal = Space.sm, vertical = 3.dp)
            .semantics { contentDescription = label },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(codeModeLabel(mode), style = MaterialTheme.typography.labelSmall, color = fg, maxLines = 1)
    }
}

/** The server asked for the OpenSpec consent to switch: ask, then retry with `openspec_init`. */
@Composable
fun ModeConsentDialog(o: OpenSession, vm: CodeViewModel) {
    val target = o.modeConsent ?: return
    AlertDialog(
        onDismissRequest = vm::cancelModeConsent,
        title = { Text(stringResource(Res.string.code_mode_consent_title)) },
        text = { Text(stringResource(Res.string.code_mode_consent_text, codeModeLabel(target))) },
        confirmButton = { TextButton(onClick = vm::confirmModeConsent) { Text(stringResource(Res.string.code_mode_consent_ok)) } },
        dismissButton = { TextButton(onClick = vm::cancelModeConsent) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** «Auto · LLM 12/200 · 8/60 min · errori 1/5 · 14 approvate da sole» with a bar of the fuller cap. */
@Composable
fun AutoUsageLine(v: CodeAutoView) {
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Text(stringResource(Res.string.code_auto_usage, v.calls, v.maxCalls, v.minutes, v.maxMinutes, v.failures, v.maxFailures, v.autoApproved),
            style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, color = BrainTheme.colors.amber)
        val f = listOf(
            if (v.maxCalls > 0) v.calls.toFloat() / v.maxCalls else 0f,
            if (v.maxMinutes > 0) v.minutes.toFloat() / v.maxMinutes else 0f,
            if (v.maxFailures > 0) v.failures.toFloat() / v.maxFailures else 0f,
        ).max().coerceIn(0f, 1f)
        Spacer(Modifier.height(3.dp))
        LinearProgressIndicator(progress = { f }, color = BrainTheme.colors.amber, trackColor = MaterialTheme.colorScheme.surfaceContainerHighest,
            drawStopIndicator = {}, modifier = Modifier.fillMaxWidth().height(3.dp).clip(CircleShape))
    }
}

// ── «Piano» ─────────────────────────────────────────────────────────────────

@Composable
fun PlanPane(o: OpenSession, vm: CodeViewModel) {
    val plan = o.plan
    val docs = o.planDocs
    var revise by rememberSaveable(o.session.id) { mutableStateOf(false) }
    var confirmReject by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), contentPadding = PaddingValues(horizontal = Space.lg, vertical = Space.sm)) {
            item(key = "head") { PlanHeader(plan) }
            if (plan?.state == null && docs?.loading != true) item(key = "none") {
                Text(stringResource(Res.string.code_plan_none), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(vertical = Space.md))
            }
            plan?.error?.takeIf { it.message.isNotBlank() }?.let { e -> item(key = "error") { ErrorBox(e.message) } }
            val tasks = plan?.tasks.orEmpty()
            if (tasks.isNotEmpty()) {
                item(key = "tasks-title") { Section(stringResource(Res.string.code_plan_tasks)) }
                CodePlans.sections(tasks).forEachIndexed { i, (section, list) ->
                    if (section != null) item(key = "sec-$i") {
                        Text(section, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(top = Space.sm, bottom = 2.dp))
                    }
                    list.forEach { t -> item(key = "task-$i-${t.id}") { PlanTaskRow(t, current = plan?.current == t.id, o) } }
                }
            }
            plan?.verify?.let { v -> item(key = "verify") { PlanVerify(v) } }
            plan?.archivedAs?.let { a -> item(key = "archived") {
                Text(stringResource(Res.string.code_plan_archived, a), style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.sm))
            } }
            if (docs?.loading == true && docs.docs == null) item(key = "docs-loading") {
                Box(Modifier.fillMaxWidth().padding(Space.lg), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(24.dp)) }
            }
            docs?.error?.let { e -> item(key = "docs-error") { ErrorBox(e) } }
            docs?.docs?.let { d -> item(key = "docs") { PlanDocsView(d) } }
        }
        if (o.canReview || (o.codeMode == CodeMode.PLAN && plan?.state == CodePlans.PROPOSED && o.busy == "review")) {
            ReviewBar(o, onApprove = { vm.reviewPlan("approve") }, onRevise = { revise = true }, onReject = { confirmReject = true })
        }
    }
    if (revise) ReviseDialog(onDismiss = { revise = false }) { text -> revise = false; vm.reviewPlan("revise", text) }
    if (confirmReject) ConfirmDialog(
        title = stringResource(Res.string.code_plan_reject_title),
        text = stringResource(Res.string.code_plan_reject_text),
        confirm = stringResource(Res.string.code_plan_reject),
        onDismiss = { confirmReject = false },
    ) { vm.reviewPlan("reject") }
}

@Composable
private fun PlanHeader(plan: CodePlan?) {
    Column(Modifier.fillMaxWidth().padding(bottom = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            PlanStateChip(plan?.state)
            Spacer(Modifier.width(Space.sm))
            plan?.change?.let { c ->
                Text(stringResource(Res.string.code_plan_change, c, plan.revision), style = MaterialTheme.typography.bodySmall,
                    fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            }
            if (plan != null && CodePlans.working(plan.state)) CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
        }
        if (plan != null && plan.total > 0) {
            Spacer(Modifier.height(Space.sm))
            Text(stringResource(Res.string.code_plan_progress, plan.done, plan.total), style = MaterialTheme.typography.labelMedium)
            Spacer(Modifier.height(3.dp))
            val f = CodePlans.progress(plan)
            LinearProgressIndicator(progress = { f }, color = if (f >= 1f) BrainTheme.colors.aqua else MaterialTheme.colorScheme.primary,
                trackColor = MaterialTheme.colorScheme.surfaceContainerHighest, drawStopIndicator = {},
                modifier = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape))
        }
        if (plan?.init == true) Text(stringResource(Res.string.code_plan_init), style = MaterialTheme.typography.bodySmall,
            color = BrainTheme.colors.lilac, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun PlanTaskRow(t: CodePlanTask, current: Boolean, o: OpenSession) {
    val state = when {
        t.done -> stringResource(Res.string.code_plan_done)
        current -> stringResource(Res.string.code_plan_current)
        else -> ""
    }
    val cp = o.live.checkpoints.lastOrNull { it.task == t.id }
    Row(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small)
            .background(if (current) BrainTheme.colors.aquaContainer.copy(alpha = 0.35f) else Color.Transparent)
            .heightIn(min = 36.dp).padding(horizontal = Space.xs, vertical = 4.dp)
            .semantics { if (state.isNotEmpty()) stateDescription = state },
        verticalAlignment = Alignment.Top,
    ) {
        Box(Modifier.size(20.dp), contentAlignment = Alignment.Center) {
            when {
                t.done -> Icon(Icons.Rounded.Check, null, Modifier.size(18.dp), tint = BrainTheme.colors.aqua)
                current -> CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp, color = BrainTheme.colors.aqua)
                else -> Box(Modifier.size(12.dp).border(1.5.dp, MaterialTheme.colorScheme.outline, CircleShape))
            }
        }
        Spacer(Modifier.width(Space.sm))
        Column(Modifier.weight(1f)) {
            Text(listOf(t.id, t.text).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.bodyMedium,
                color = if (t.done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                fontWeight = if (current) FontWeight.SemiBold else null)
            cp?.let { c ->
                Text(if (c.commit != null) stringResource(Res.string.code_plan_checkpoint, t.id, c.commit!!.take(7))
                    else stringResource(Res.string.code_plan_checkpoint_failed, t.id),
                    style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace,
                    color = if (c.commit != null) BrainTheme.colors.lilac else BrainTheme.colors.rose)
            }
        }
    }
}

@Composable
private fun PlanVerify(v: io.github.enricof64.eri.shared.history.CodePlanVerify) {
    @Composable fun verdict(ok: Boolean?) = stringResource(when (ok) {
        true -> Res.string.code_plan_ok; false -> Res.string.code_plan_ko; null -> Res.string.code_plan_no_verdict
    })
    @Composable fun color(ok: Boolean?) = when (ok) { true -> BrainTheme.colors.aqua; false -> BrainTheme.colors.rose; null -> BrainTheme.colors.t2 }
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        Section(stringResource(Res.string.code_plan_verify))
        v.check?.let { c -> VerifyLine(stringResource(Res.string.code_plan_verify_check, verdict(c.ok)), color(c.ok), c.output) }
        v.validate?.let { c -> VerifyLine(stringResource(Res.string.code_plan_verify_validate, verdict(c.ok)), color(c.ok), c.output) }
        v.review?.let { c -> VerifyLine(stringResource(Res.string.code_plan_verify_review, verdict(c.ok)), color(c.ok), c.text) }
    }
}

@Composable
private fun VerifyLine(title: String, color: Color, detail: String) {
    var open by rememberSaveable(title) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().padding(vertical = 2.dp).clip(MaterialTheme.shapes.medium)
        .background(MaterialTheme.colorScheme.surfaceContainer)
        .then(if (detail.isNotBlank()) Modifier.clickable(role = Role.Button) { open = !open } else Modifier).padding(Space.sm)) {
        Text(title, style = MaterialTheme.typography.labelLarge, color = color)
        if (open && detail.isNotBlank()) Text(detail.takeLast(3000), style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun PlanDocsView(d: CodePlanDocs) {
    val labels = io.github.enricof64.eri.ui.components.ChatMarkdownLabels(
        stringResource(Res.string.copy_code), stringResource(Res.string.copied), stringResource(Res.string.code))
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        Section(stringResource(Res.string.code_plan_docs))
        d.proposal?.takeIf { it.isNotBlank() }?.let { DocSection("proposal", stringResource(Res.string.code_plan_doc_proposal), it, labels, startOpen = true) }
        d.design?.takeIf { it.isNotBlank() }?.let { DocSection("design", stringResource(Res.string.code_plan_doc_design), it, labels) }
        d.tasks?.takeIf { it.isNotBlank() }?.let { DocSection("tasks", stringResource(Res.string.code_plan_doc_tasks), it, labels) }
        if (d.specs.isNotEmpty()) {
            val md = d.specs.joinToString("\n\n") { s -> "#### `${s.path}`\n\n${s.text}" }
            DocSection("specs", stringResource(Res.string.code_plan_doc_specs) + " (${d.specs.size})", md, labels)
        }
    }
}

@Composable
private fun DocSection(key: String, title: String, md: String, labels: io.github.enricof64.eri.ui.components.ChatMarkdownLabels, startOpen: Boolean = false) {
    var open by rememberSaveable("doc-$key") { mutableStateOf(startOpen) }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, MaterialTheme.shapes.medium)) {
        Row(Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainer).clickable(role = Role.Button) { open = !open }
            .heightIn(min = 44.dp).padding(horizontal = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(18.dp))
            Spacer(Modifier.width(Space.xs))
            Text(title, style = MaterialTheme.typography.labelLarge)
        }
        if (open) Box(Modifier.fillMaxWidth().padding(Space.md)) {
            androidx.compose.foundation.text.selection.SelectionContainer { io.github.enricof64.eri.ui.components.ChatMarkdown(md, labels) }
        }
    }
}

@Composable
private fun ReviewBar(o: OpenSession, onApprove: () -> Unit, onRevise: () -> Unit, onReject: () -> Unit) {
    val enabled = o.busy == null
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)) {
        Text(stringResource(Res.string.code_plan_review_hint), style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = Space.xs))
        Button(onClick = onApprove, enabled = enabled, modifier = Modifier.fillMaxWidth()) {
            if (o.busy == "review") CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
            else {
                Icon(Icons.Rounded.PlayArrow, null, Modifier.size(18.dp))
                Spacer(Modifier.width(Space.xs))
                Text(stringResource(Res.string.code_plan_approve))
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            OutlinedButton(onClick = onRevise, enabled = enabled, modifier = Modifier.weight(1f)) { Text(stringResource(Res.string.code_plan_revise)) }
            OutlinedButton(onClick = onReject, enabled = enabled, modifier = Modifier.weight(1f)) {
                Icon(Icons.Rounded.Close, null, Modifier.size(16.dp), tint = BrainTheme.colors.rose)
                Spacer(Modifier.width(Space.xs))
                Text(stringResource(Res.string.code_plan_reject), color = BrainTheme.colors.rose)
            }
        }
    }
}

@Composable
private fun ReviseDialog(onDismiss: () -> Unit, onSend: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.code_plan_revise)) },
        text = {
            OutlinedTextField(text, { text = it }, minLines = 4, maxLines = 10,
                placeholder = { Text(stringResource(Res.string.code_plan_revise_hint)) },
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                modifier = Modifier.fillMaxWidth())
        },
        confirmButton = { TextButton(onClick = { onSend(text) }, enabled = text.isNotBlank()) { Text(stringResource(Res.string.code_plan_revise_send)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** Code mode chip left of the message field: shows current mode, opens menu to switch. */
@Composable
fun CodeModeChip(o: OpenSession, vm: CodeViewModel) {
    var menu by remember { mutableStateOf(false) }
    var confirmingMode by remember { mutableStateOf<String?>(null) }
    val mode = o.codeMode
    val (fg, bg) = when (mode) {
        CodeMode.SEMI_AUTO -> BrainTheme.colors.amber to BrainTheme.colors.amberContainer
        CodeMode.FULL_AUTO -> BrainTheme.colors.rose to BrainTheme.colors.roseContainer
        CodeMode.PLAN -> BrainTheme.colors.lilac to BrainTheme.colors.lilacContainer
        else -> MaterialTheme.colorScheme.onSurfaceVariant to MaterialTheme.colorScheme.surfaceContainerHigh
    }
    val label = codeModeLabel(mode)
    val a11y = stringResource(Res.string.code_mode_chip, label)
    Box {
        Row(
            Modifier.heightIn(min = 48.dp).clip(CircleShape)
                .clickable(role = Role.Button, enabled = o.busy == null) { menu = true }
                .padding(horizontal = 2.dp)
                .semantics { contentDescription = a11y },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(Modifier.clip(CircleShape).background(bg).padding(start = Space.sm, end = 2.dp, top = 4.dp, bottom = 4.dp),
                verticalAlignment = Alignment.CenterVertically) {
                Text(label, style = MaterialTheme.typography.labelMedium, color = fg, maxLines = 1)
                Icon(Icons.Rounded.ArrowDropDown, null, Modifier.size(16.dp), tint = fg)
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            o.codeModes.forEach { m ->
                DropdownMenuItem(
                    leadingIcon = { if (m == mode) Icon(Icons.Rounded.Check, null) else Spacer(Modifier.size(24.dp)) },
                    text = {
                        Column {
                            Text(codeModeLabel(m))
                            Text(codeModeLabelHelp(m), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
                        }
                    },
                    onClick = {
                        if (CodeMode.needsConfirm(mode, m)) {
                            confirmingMode = m
                            menu = false
                        } else {
                            menu = false
                            vm.changeMode(m)
                        }
                    },
                )
            }
        }
        if (confirmingMode != null) {
            CodeModeConfirmDialog(confirmingMode!!, mode, o, vm) {
                confirmingMode = null
            }
        }
    }
}

/** Confirm before switching to a stricter mode (Semi-auto or Full-auto). */
@Composable
private fun CodeModeConfirmDialog(target: String, from: String, o: OpenSession, vm: CodeViewModel, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(Icons.Rounded.WarningAmber, null, tint = BrainTheme.colors.amber) },
        title = { Text(stringResource(Res.string.code_mode_confirm_title, codeModeLabel(target))) },
        text = {
            val baseText = stringResource(when (target) {
                CodeMode.SEMI_AUTO -> Res.string.code_mode_semi_auto_help
                CodeMode.FULL_AUTO -> Res.string.code_mode_full_auto_help
                else -> Res.string.code_mode_classic_help
            })
            val fullAutoNote = if (target == CodeMode.FULL_AUTO) "\n\n${stringResource(Res.string.code_full_auto_switch_note)}" else ""
            val semiNote = if (target == CodeMode.SEMI_AUTO) {
                "\n\n${stringResource(Res.string.code_semi_auto_never)}\n\n${stringResource(Res.string.code_semi_auto_asks)}"
            } else ""
            Text(baseText + fullAutoNote + semiNote)
        },
        confirmButton = {
            TextButton(onClick = {
                onDismiss()
                vm.changeMode(target, confirmed = true)
            }) {
                Text(stringResource(Res.string.code_mode_confirm_ok))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

// ── risky actions summary (ticket #42, SPEC update 26/10) ──────────────────

@Composable
private fun riskyCategoryLabel(category: String): String = when (category) {
    "sandbox_risky" -> stringResource(Res.string.code_risky_cat_sandbox_risky)
    "child_agent" -> stringResource(Res.string.code_risky_cat_child_agent)
    "mcp_write" -> stringResource(Res.string.code_risky_cat_mcp_write)
    "delete_outside" -> stringResource(Res.string.code_risky_cat_delete_outside)
    "git_rewrite" -> stringResource(Res.string.code_risky_cat_git_rewrite)
    "push_branch" -> stringResource(Res.string.code_risky_cat_push_branch)
    "push_default" -> stringResource(Res.string.code_risky_cat_push_default)
    "force_push" -> stringResource(Res.string.code_risky_cat_force_push)
    "merge_default" -> stringResource(Res.string.code_risky_cat_merge_default)
    "merge_other" -> stringResource(Res.string.code_risky_cat_merge_other)
    "host_write" -> stringResource(Res.string.code_risky_cat_host_write)
    "host_exec" -> stringResource(Res.string.code_risky_cat_host_exec)
    "host_destructive" -> stringResource(Res.string.code_risky_cat_host_destructive)
    "host_unchecked" -> stringResource(Res.string.code_risky_cat_host_unchecked)
    "host_boot" -> stringResource(Res.string.code_risky_cat_host_boot)
    "host_protected_read" -> stringResource(Res.string.code_risky_cat_host_protected_read)
    "host_protected_write" -> stringResource(Res.string.code_risky_cat_host_protected_write)
    "exfil_known" -> stringResource(Res.string.code_risky_cat_exfil_known)
    "exfil_unknown" -> stringResource(Res.string.code_risky_cat_exfil_unknown)
    "dependency" -> stringResource(Res.string.code_risky_cat_dependency)
    "host_service" -> stringResource(Res.string.code_risky_cat_host_service)
    "host_data" -> stringResource(Res.string.code_risky_cat_host_data)
    "host_move" -> stringResource(Res.string.code_risky_cat_host_move)
    "host_net_write" -> stringResource(Res.string.code_risky_cat_host_net_write)
    "host_file_write" -> stringResource(Res.string.code_risky_cat_host_file_write)
    "host_own_rewrite" -> stringResource(Res.string.code_risky_cat_host_own_rewrite)
    "mcp_code_write" -> stringResource(Res.string.code_risky_cat_mcp_code_write)
    else -> category
}

/** `safety.ref` (a git ref/sha) or `safety.backup_tag`, whichever the server set. */
private fun riskySafetyRef(item: CodeRiskyItem): String? =
    item.safety?.ref?.takeIf { it.isNotBlank() } ?: item.safety?.backupTag?.takeIf { it.isNotBlank() }

/** «Azioni rischiose (N)» under the result of a done turn, one line per item. */
@Composable
fun RiskySummary(items: List<CodeRiskyItem>) {
    if (items.isEmpty()) return
    var open by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .background(BrainTheme.colors.amberDeep).border(1.dp, BrainTheme.colors.amberContainer, MaterialTheme.shapes.medium)) {
        Row(Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }.heightIn(min = 40.dp)
            .padding(horizontal = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.WarningAmber, null, Modifier.size(16.dp), tint = BrainTheme.colors.amber)
            Spacer(Modifier.width(Space.sm))
            Text(stringResource(Res.string.code_risky_summary, items.size), style = MaterialTheme.typography.labelMedium,
                color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = BrainTheme.colors.t2)
        }
        if (open) Column(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.xs)) {
            items.forEach { item ->
                val ref = riskySafetyRef(item)
                val line = riskyCategoryLabel(item.category) + ": " + item.what + (ref?.let { " · $it" } ?: "")
                Text(line, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1,
                    modifier = Modifier.padding(vertical = 2.dp))
            }
        }
    }
}


/**
 * SPEC §125, §722: the composer's model chip «Qwen 3.8 27B · Server ▾» with ERI Chat's picker (groups, descriptions, prices and
 * the «Effort» row, in place of the old list popover and the «Reasoning · High» chip), next to the mode chip. Usable only
 * between prompts (idle, open); a paid model asks the paid confirmation first (the dialog lives in the header).
 */
@Composable
fun CodeModelChips(o: OpenSession, vm: CodeViewModel) {
    val choice = io.github.enricof64.eri.chat.code.CodeModelChoice
    val picker = vm.state.collectAsState().value.picker
    val rows = choice.forRole(o.models, "executor")
    if (rows.isEmpty()) return
    val cur = o.currentModel
    val enabled = o.canChangeModel
    val ref = o.session.modelInfo
    val row = rows.firstOrNull { it.id == cur.model }
    val name = ref?.label?.ifBlank { null } ?: row?.label?.ifBlank { null } ?: cur.model ?: return
    val loc = ref?.let { choice.location(it) } ?: row?.let { choice.location(it) } ?: io.github.enricof64.eri.shared.history.ModelLocation.SERVER
    ModelPickerControl(
        models = rows, selected = cur.model, effort = choice.effort(o.models, cur.model, cur.reasoning), enabled = enabled,
        onSelectModel = { id -> if (id != null) vm.changeModel(id) }, onEffort = vm::changeReasoning,
        fallbackName = name, fallbackLocation = loc,
        surface = picker.surface, pins = picker.pins, onTogglePin = vm::toggleModelPin, spaceScoped = picker.spaceScoped,
    )
    // SPEC §193: the advisor — an API model the agent may consult for a second opinion; any time, applies from the next message
    val apis = rows.filter { it.paid && it.available }
    if (apis.isNotEmpty()) {
        val adv = o.session.advisor
        val on = adv?.enabled == true
        val advLabel = if (on) stringResource(Res.string.code_advisor_chip, adv?.label?.ifBlank { null } ?: adv?.model.orEmpty())
        else stringResource(Res.string.code_advisor_off)
        var advOpen by remember { mutableStateOf(false) }
        Box {
            ChatChip(advLabel, selected = on, onClick = { advOpen = true }, enabled = !o.closed && o.busy == null,
                icon = Icons.Rounded.Lightbulb, height = 34.dp, fontSize = BrainFontSize.s12_5,
                modifier = Modifier.widthIn(max = 220.dp), description = stringResource(Res.string.code_advisor_hint))
            DropdownMenu(expanded = advOpen, onDismissRequest = { advOpen = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.code_advisor_menu_off)) },
                    leadingIcon = { androidx.compose.material3.RadioButton(selected = !on, onClick = null) },
                    onClick = { advOpen = false; vm.changeAdvisor(null) },
                )
                apis.forEach { m ->
                    DropdownMenuItem(
                        text = { ModelRow(m.label.ifBlank { m.id }, choice.location(m), modelPriceLabels(m, decimalComma())) },
                        leadingIcon = { androidx.compose.material3.RadioButton(selected = on && adv?.model == m.id, onClick = null) },
                        onClick = { advOpen = false; vm.changeAdvisor(m.id) },
                    )
                }
            }
        }
    }
}
