package io.github.enricof64.eri.chat.ui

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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Check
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.code.CodeAutoView
import io.github.enricof64.eri.chat.code.CodePermission
import io.github.enricof64.eri.chat.code.CodePlans
import io.github.enricof64.eri.chat.code.CodeSessionMode
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodePlanTask
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space

// ── labels ──────────────────────────────────────────────────────────────────

@Composable
fun sessionModeLabel(mode: String, short: Boolean = false): String = stringResource(when (mode) {
    CodeSessionMode.PLAN -> R.string.code_smode_plan
    CodeSessionMode.TASK -> R.string.code_smode_task
    CodeSessionMode.AUTO -> if (short) R.string.code_smode_auto_short else R.string.code_smode_auto
    else -> R.string.code_smode_classic
})

@Composable
private fun sessionModeHelp(mode: String): String = stringResource(when (mode) {
    CodeSessionMode.PLAN -> R.string.code_smode_plan_help
    CodeSessionMode.TASK -> R.string.code_smode_task_help
    CodeSessionMode.AUTO -> R.string.code_smode_auto_help
    else -> R.string.code_smode_classic_help
})

@Composable
fun planStateLabel(state: String?): String = stringResource(when (state) {
    CodePlans.EXPLORING -> R.string.code_plan_state_exploring
    CodePlans.PROPOSED -> R.string.code_plan_state_proposed
    CodePlans.REVISING -> R.string.code_plan_state_revising
    CodePlans.APPROVED -> R.string.code_plan_state_approved
    CodePlans.APPLYING -> R.string.code_plan_state_applying
    CodePlans.BLOCKED -> R.string.code_plan_state_blocked
    CodePlans.VERIFYING -> R.string.code_plan_state_verifying
    CodePlans.ARCHIVED -> R.string.code_plan_state_archived
    CodePlans.FAILED -> R.string.code_plan_state_failed
    CodePlans.REJECTED -> R.string.code_plan_state_rejected
    else -> R.string.code_plan_state_none
})

@Composable
private fun PlanStateChip(state: String?) {
    val (fg, bg) = when (state) {
        CodePlans.PROPOSED, CodePlans.BLOCKED -> BrainColors.Amber to BrainTheme.colors.amberContainer
        CodePlans.FAILED, CodePlans.REJECTED -> BrainColors.Rose to BrainTheme.colors.roseContainer
        CodePlans.ARCHIVED -> BrainTheme.colors.t2 to BrainTheme.colors.s3
        null -> BrainTheme.colors.t2 to BrainTheme.colors.s3
        else -> BrainColors.Aqua to BrainTheme.colors.aquaContainer
    }
    Text(planStateLabel(state), style = MaterialTheme.typography.labelSmall, color = fg, maxLines = 1,
        modifier = Modifier.clip(CircleShape).background(bg).padding(horizontal = Space.sm, vertical = 3.dp))
}

/** «Piano (3/7)» once there are tasks. */
@Composable
fun planTabTitle(o: OpenSession): String {
    val p = o.plan
    return if (p != null && p.total > 0) stringResource(R.string.code_tab_plan_n, p.done, p.total) else stringResource(R.string.code_tab_plan)
}

// ── new session: the mode picker ────────────────────────────────────────────

/** Classic / Plan / Tasks / Auto, Auto's warning, the OpenSpec consent or note. */
@Composable
fun SessionModePicker(f: NewSessionForm, vm: CodeViewModel) {
    Section(stringResource(R.string.code_session_mode))
    CodeSessionMode.ALL.forEach { m ->
        val allowed = f.sessionModeAllowed(m)
        ChoiceRow(f.sessionMode == m, sessionModeLabel(m), sessionModeHelp(m), enabled = allowed) {
            vm.editForm { it.copy(sessionMode = m) }
        }
    }
    if (!f.sessionModeAllowed(CodeSessionMode.PLAN)) {
        Text(stringResource(R.string.code_smode_needs_git), style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs))
    }
    if (f.sessionMode == CodeSessionMode.AUTO) AutoWarning(Modifier.padding(top = Space.sm))
    if (f.needsOpenspecConsent) {
        Row(
            Modifier.fillMaxWidth().padding(top = Space.sm).clip(MaterialTheme.shapes.medium)
                .toggleable(value = f.openspecConsent, role = Role.Checkbox) { v -> vm.editForm { it.copy(openspecConsent = v) } }
                .padding(vertical = Space.xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(checked = f.openspecConsent, onCheckedChange = null)
            Spacer(Modifier.width(Space.sm))
            Text(stringResource(R.string.code_openspec_consent), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        }
    } else if (CodeSessionMode.planned(f.sessionMode)) {
        f.projectOpenspecSpecs?.let { n ->
            Text(pluralStringResource(R.plurals.code_openspec_uses, n, n), style = MaterialTheme.typography.bodySmall,
                color = BrainColors.Lilac, modifier = Modifier.padding(top = Space.xs))
        }
    }
}

@Composable
private fun AutoWarning(modifier: Modifier = Modifier) {
    Row(modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).background(BrainTheme.colors.amberDeep)
        .border(1.dp, BrainTheme.colors.amberContainer, MaterialTheme.shapes.medium).padding(Space.md), verticalAlignment = Alignment.Top) {
        Icon(Icons.Rounded.WarningAmber, null, Modifier.size(18.dp), tint = BrainColors.Amber)
        Spacer(Modifier.width(Space.sm))
        Text(stringResource(R.string.code_smode_auto_warning), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
    }
}

/** The confirm step before an Auto session: only after it `auto_confirmed: true` is sent. */
@Composable
fun AutoConfirmDialog(onConfirm: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(Icons.Rounded.WarningAmber, null, tint = BrainColors.Amber) },
        title = { Text(stringResource(R.string.code_auto_confirm_title)) },
        text = { Text(stringResource(R.string.code_smode_auto_warning)) },
        confirmButton = { TextButton(onClick = onConfirm) { Text(stringResource(R.string.code_auto_confirm_ok), color = BrainColors.Amber) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

// ── session header: badge + «Cambia modalità» ───────────────────────────────

@Composable
fun ModeBadge(o: OpenSession, vm: CodeViewModel) {
    var menu by remember { mutableStateOf(false) }
    val mode = o.sessionMode
    val auto = mode == CodeSessionMode.AUTO
    val (fg, bg) = when (mode) {
        CodeSessionMode.AUTO -> BrainColors.Amber to BrainTheme.colors.amberContainer
        CodeSessionMode.PLAN, CodeSessionMode.TASK -> BrainColors.Lilac to BrainTheme.colors.lilacContainer
        else -> MaterialTheme.colorScheme.onSurfaceVariant to MaterialTheme.colorScheme.surfaceContainerHigh
    }
    val targets = o.modeTargets
    val label = stringResource(R.string.code_mode_badge, sessionModeLabel(mode, short = true))
    Box {
        Row(
            Modifier.clip(CircleShape).background(bg)
                .then(if (targets.isNotEmpty()) Modifier.clickable(role = Role.Button, enabled = o.busy == null) { menu = true } else Modifier)
                .padding(start = Space.sm, end = if (targets.isNotEmpty()) 2.dp else Space.sm, top = 3.dp, bottom = 3.dp)
                .semantics { contentDescription = label },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (auto) {
                Icon(Icons.Rounded.WarningAmber, null, Modifier.size(12.dp), tint = fg)
                Spacer(Modifier.width(3.dp))
            }
            Text(sessionModeLabel(mode, short = true), style = MaterialTheme.typography.labelSmall, color = fg, maxLines = 1,
                fontWeight = if (auto) FontWeight.SemiBold else null)
            if (targets.isNotEmpty()) Icon(Icons.Rounded.ArrowDropDown, null, Modifier.size(16.dp), tint = fg)
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            Text(stringResource(R.string.code_change_mode), style = MaterialTheme.typography.titleSmall,
                modifier = Modifier.padding(horizontal = Space.lg, vertical = Space.xs))
            Text(stringResource(R.string.code_change_mode_help), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = Space.lg))
            targets.forEach { t ->
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(sessionModeLabel(t))
                            Text(sessionModeHelp(t), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    },
                    onClick = { menu = false; vm.changeMode(t) },
                )
            }
        }
    }
}

/** The server asked for the OpenSpec consent to switch: ask, then retry with `openspec_init`. */
@Composable
fun ModeConsentDialog(o: OpenSession, vm: CodeViewModel) {
    val target = o.modeConsent ?: return
    AlertDialog(
        onDismissRequest = vm::cancelModeConsent,
        title = { Text(stringResource(R.string.code_mode_consent_title)) },
        text = { Text(stringResource(R.string.code_mode_consent_text, sessionModeLabel(target))) },
        confirmButton = { TextButton(onClick = vm::confirmModeConsent) { Text(stringResource(R.string.code_mode_consent_ok)) } },
        dismissButton = { TextButton(onClick = vm::cancelModeConsent) { Text(stringResource(R.string.cancel)) } },
    )
}

/** «Auto · LLM 12/200 · 8/60 min · errori 1/5 · 14 approvate da sole» with a bar of the fuller cap. */
@Composable
fun AutoUsageLine(v: CodeAutoView) {
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Text(stringResource(R.string.code_auto_usage, v.calls, v.maxCalls, v.minutes, v.maxMinutes, v.failures, v.maxFailures, v.autoApproved),
            style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, color = BrainColors.Amber)
        val f = listOf(
            if (v.maxCalls > 0) v.calls.toFloat() / v.maxCalls else 0f,
            if (v.maxMinutes > 0) v.minutes.toFloat() / v.maxMinutes else 0f,
            if (v.maxFailures > 0) v.failures.toFloat() / v.maxFailures else 0f,
        ).max().coerceIn(0f, 1f)
        Spacer(Modifier.height(3.dp))
        LinearProgressIndicator(progress = { f }, color = BrainColors.Amber, trackColor = MaterialTheme.colorScheme.surfaceContainerHighest,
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
                Text(stringResource(R.string.code_plan_none), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(vertical = Space.md))
            }
            plan?.error?.takeIf { it.message.isNotBlank() }?.let { e -> item(key = "error") { ErrorBox(e.message) } }
            val tasks = plan?.tasks.orEmpty()
            if (tasks.isNotEmpty()) {
                item(key = "tasks-title") { Section(stringResource(R.string.code_plan_tasks)) }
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
                Text(stringResource(R.string.code_plan_archived, a), style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.sm))
            } }
            if (docs?.loading == true && docs.docs == null) item(key = "docs-loading") {
                Box(Modifier.fillMaxWidth().padding(Space.lg), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(24.dp)) }
            }
            docs?.error?.let { e -> item(key = "docs-error") { ErrorBox(e) } }
            docs?.docs?.let { d -> item(key = "docs") { PlanDocsView(d) } }
        }
        if (o.canReview || (CodePlans.canReview(o.sessionMode, plan) && o.busy == "review")) {
            ReviewBar(o, onApprove = { vm.reviewPlan("approve") }, onRevise = { revise = true }, onReject = { confirmReject = true })
        }
    }
    if (revise) ReviseDialog(onDismiss = { revise = false }) { text -> revise = false; vm.reviewPlan("revise", text) }
    if (confirmReject) ConfirmDialog(
        title = stringResource(R.string.code_plan_reject_title),
        text = stringResource(R.string.code_plan_reject_text),
        confirm = stringResource(R.string.code_plan_reject),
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
                Text(stringResource(R.string.code_plan_change, c, plan.revision), style = MaterialTheme.typography.bodySmall,
                    fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            }
            if (plan != null && CodePlans.working(plan.state)) CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
        }
        if (plan != null && plan.total > 0) {
            Spacer(Modifier.height(Space.sm))
            Text(stringResource(R.string.code_plan_progress, plan.done, plan.total), style = MaterialTheme.typography.labelMedium)
            Spacer(Modifier.height(3.dp))
            val f = CodePlans.progress(plan)
            LinearProgressIndicator(progress = { f }, color = if (f >= 1f) BrainColors.Aqua else MaterialTheme.colorScheme.primary,
                trackColor = MaterialTheme.colorScheme.surfaceContainerHighest, drawStopIndicator = {},
                modifier = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape))
        }
        if (plan?.init == true) Text(stringResource(R.string.code_plan_init), style = MaterialTheme.typography.bodySmall,
            color = BrainColors.Lilac, modifier = Modifier.padding(top = Space.xs))
    }
}

@Composable
private fun PlanTaskRow(t: CodePlanTask, current: Boolean, o: OpenSession) {
    val state = when {
        t.done -> stringResource(R.string.code_plan_done)
        current -> stringResource(R.string.code_plan_current)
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
                t.done -> Icon(Icons.Rounded.Check, null, Modifier.size(18.dp), tint = BrainColors.Aqua)
                current -> CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp, color = BrainColors.Aqua)
                else -> Box(Modifier.size(12.dp).border(1.5.dp, MaterialTheme.colorScheme.outline, CircleShape))
            }
        }
        Spacer(Modifier.width(Space.sm))
        Column(Modifier.weight(1f)) {
            Text(listOf(t.id, t.text).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.bodyMedium,
                color = if (t.done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                fontWeight = if (current) FontWeight.SemiBold else null)
            cp?.let { c ->
                Text(if (c.commit != null) stringResource(R.string.code_plan_checkpoint, t.id, c.commit.take(7))
                    else stringResource(R.string.code_plan_checkpoint_failed, t.id),
                    style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace,
                    color = if (c.commit != null) BrainColors.Lilac else BrainColors.Rose)
            }
        }
    }
}

@Composable
private fun PlanVerify(v: io.github.enricof64.eri.shared.history.CodePlanVerify) {
    @Composable fun verdict(ok: Boolean?) = stringResource(when (ok) {
        true -> R.string.code_plan_ok; false -> R.string.code_plan_ko; null -> R.string.code_plan_no_verdict
    })
    @Composable fun color(ok: Boolean?) = when (ok) { true -> BrainColors.Aqua; false -> BrainColors.Rose; null -> BrainTheme.colors.t2 }
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        Section(stringResource(R.string.code_plan_verify))
        v.check?.let { c -> VerifyLine(stringResource(R.string.code_plan_verify_check, verdict(c.ok)), color(c.ok), c.output) }
        v.validate?.let { c -> VerifyLine(stringResource(R.string.code_plan_verify_validate, verdict(c.ok)), color(c.ok), c.output) }
        v.review?.let { c -> VerifyLine(stringResource(R.string.code_plan_verify_review, verdict(c.ok)), color(c.ok), c.text) }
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
        stringResource(R.string.copy_code), stringResource(R.string.copied), stringResource(R.string.code))
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        Section(stringResource(R.string.code_plan_docs))
        d.proposal?.takeIf { it.isNotBlank() }?.let { DocSection("proposal", stringResource(R.string.code_plan_doc_proposal), it, labels, startOpen = true) }
        d.design?.takeIf { it.isNotBlank() }?.let { DocSection("design", stringResource(R.string.code_plan_doc_design), it, labels) }
        d.tasks?.takeIf { it.isNotBlank() }?.let { DocSection("tasks", stringResource(R.string.code_plan_doc_tasks), it, labels) }
        if (d.specs.isNotEmpty()) {
            val md = d.specs.joinToString("\n\n") { s -> "#### `${s.path}`\n\n${s.text}" }
            DocSection("specs", stringResource(R.string.code_plan_doc_specs) + " (${d.specs.size})", md, labels)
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
        Text(stringResource(R.string.code_plan_review_hint), style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = Space.xs))
        Button(onClick = onApprove, enabled = enabled, modifier = Modifier.fillMaxWidth()) {
            if (o.busy == "review") CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
            else {
                Icon(Icons.Rounded.PlayArrow, null, Modifier.size(18.dp))
                Spacer(Modifier.width(Space.xs))
                Text(stringResource(R.string.code_plan_approve))
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            OutlinedButton(onClick = onRevise, enabled = enabled, modifier = Modifier.weight(1f)) { Text(stringResource(R.string.code_plan_revise)) }
            OutlinedButton(onClick = onReject, enabled = enabled, modifier = Modifier.weight(1f)) {
                Icon(Icons.Rounded.Close, null, Modifier.size(16.dp), tint = BrainColors.Rose)
                Spacer(Modifier.width(Space.xs))
                Text(stringResource(R.string.code_plan_reject), color = BrainColors.Rose)
            }
        }
    }
}

@Composable
private fun ReviseDialog(onDismiss: () -> Unit, onSend: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.code_plan_revise)) },
        text = {
            OutlinedTextField(text, { text = it }, minLines = 4, maxLines = 10,
                placeholder = { Text(stringResource(R.string.code_plan_revise_hint)) },
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                modifier = Modifier.fillMaxWidth())
        },
        confirmButton = { TextButton(onClick = { onSend(text) }, enabled = text.isNotBlank()) { Text(stringResource(R.string.code_plan_revise_send)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

// ── permission mode chip in the composer (SPEC §25.17) ──────────────────────

@Composable
fun permissionModeLabel(mode: String): String = stringResource(when (mode) {
    CodePermission.AUTO -> R.string.code_perm_auto
    CodePermission.PLAN -> R.string.code_perm_plan
    CodePermission.BYPASS -> R.string.code_perm_bypass
    else -> R.string.code_perm_ask
})

@Composable
private fun permissionModeHelp(mode: String): String = stringResource(when (mode) {
    CodePermission.AUTO -> R.string.code_perm_auto_help
    CodePermission.PLAN -> R.string.code_perm_plan_help
    CodePermission.BYPASS -> R.string.code_perm_bypass_help
    else -> R.string.code_perm_ask_help
})

/** «Chiedi ▾» left of the message field: the modes the server offers, switchable mid-run. */
@Composable
fun PermissionChip(o: OpenSession, vm: CodeViewModel) {
    var menu by remember { mutableStateOf(false) }
    val mode = o.permissionMode
    val (fg, bg) = when (mode) {
        CodePermission.AUTO, CodePermission.BYPASS -> BrainColors.Amber to BrainTheme.colors.amberContainer
        CodePermission.PLAN -> BrainColors.Lilac to BrainTheme.colors.lilacContainer
        else -> MaterialTheme.colorScheme.onSurfaceVariant to MaterialTheme.colorScheme.surfaceContainerHigh
    }
    val label = permissionModeLabel(mode)
    val a11y = stringResource(R.string.code_perm_chip, label)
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
                Text(label, style = MaterialTheme.typography.labelMedium, color = fg, maxLines = 1,
                    fontWeight = if (mode != CodePermission.ASK) FontWeight.SemiBold else null)
                Icon(Icons.Rounded.ArrowDropDown, null, Modifier.size(16.dp), tint = fg)
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            Text(stringResource(R.string.code_perm_title), style = MaterialTheme.typography.titleSmall,
                modifier = Modifier.padding(horizontal = Space.lg, vertical = Space.xs))
            o.permissionOptions.forEach { m ->
                DropdownMenuItem(
                    leadingIcon = { if (m == mode) Icon(Icons.Rounded.Check, null) else Spacer(Modifier.size(24.dp)) },
                    text = {
                        Column {
                            Text(permissionModeLabel(m))
                            Text(permissionModeHelp(m), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            if (m == CodePermission.AUTO && o.session.hostTools) {
                                Text(stringResource(R.string.code_perm_auto_server), style = MaterialTheme.typography.bodySmall,
                                    color = BrainColors.Amber, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    },
                    onClick = { menu = false; vm.changePermission(m) },
                )
            }
            val hostAccess = o.session.hostAccess
            if (hostAccess != null && hostAccess.state != "unavailable") {
                HorizontalDivider()
                DropdownMenuItem(
                    leadingIcon = { Spacer(Modifier.size(24.dp)) },
                    text = {
                        Column {
                            Text(when (hostAccess.state) {
                                "always" -> stringResource(R.string.code_host_access_always)
                                "on" -> stringResource(R.string.code_host_access_on)
                                else -> stringResource(R.string.code_host_access_request)
                            })
                            if (hostAccess.state == "off") {
                                Text(stringResource(R.string.code_host_access_help), style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    },
                    onClick = { menu = false; if (hostAccess.state == "on") vm.revokeHostAccess() else if (hostAccess.state == "off") vm.requestHostAccess() },
                    enabled = hostAccess.state != "always"
                )
            }
        }
    }
}

/** A looser Auto / Bypass: say what changes (on the server: writes still ask), then switch. */
@Composable
fun PermissionConfirmDialog(o: OpenSession, vm: CodeViewModel) {
    val target = o.permConfirm ?: return
    val body = stringResource(if (target == CodePermission.BYPASS) R.string.code_perm_confirm_bypass else R.string.code_perm_confirm_auto)
    val server = if (o.session.hostTools) "\n\n" + stringResource(R.string.code_perm_auto_server) else ""
    AlertDialog(
        onDismissRequest = vm::cancelPermission,
        icon = { Icon(Icons.Rounded.WarningAmber, null, tint = BrainColors.Amber) },
        title = { Text(stringResource(R.string.code_perm_confirm_title, permissionModeLabel(target))) },
        text = { Text(body + server) },
        confirmButton = { TextButton(onClick = vm::confirmPermission) { Text(stringResource(R.string.code_perm_confirm_ok)) } },
        dismissButton = { TextButton(onClick = vm::cancelPermission) { Text(stringResource(R.string.cancel)) } },
    )
}
