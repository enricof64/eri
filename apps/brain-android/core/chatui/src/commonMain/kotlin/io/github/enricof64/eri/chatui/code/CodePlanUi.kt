package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.CodePlans
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The plan of a Plan-mode session (SPEC 25.16, same words as Android): its state, the change and revision, the progress and the
 * tasks; when it is proposed, «Approve», «Request changes» (with what to change) and «Reject» (after a confirmation). Under the tasks
 * the change's documents (proposal, design, tasks, specs: Markdown, read only, SPEC 500), read when the card shows and again when the plan changes.
 */
@Composable
internal fun PlanCard(controller: CodeController, o: OpenCode) {
    val c = BrainTheme.colors
    val plan = o.plan
    var revising by remember(o.session.id) { mutableStateOf(false) }
    var feedback by remember(o.session.id) { mutableStateOf("") }
    var rejecting by remember(o.session.id) { mutableStateOf(false) }
    val shape = RoundedCornerShape(16.dp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        val state = plan?.state
        Text(stringResource(planStateRes(state)), style = BrainType.cardTitle, color = c.t1)
        if (plan == null || state == null) {
            Text(stringResource(Res.string.codeui_plan_none), style = BrainType.bodySmall, color = c.t3)
            return@Column
        }
        plan.change?.let { Text(stringResource(Res.string.codeui_plan_change, it, plan.revision), style = BrainType.meta, color = c.t3) }
        val total = if (plan.total > 0) plan.total else plan.tasks?.size ?: 0
        if (total > 0) Text(stringResource(Res.string.codeui_plan_progress, if (plan.total > 0) plan.done else plan.tasks?.count { it.done } ?: 0, total),
            style = BrainType.bodySmall, color = c.t2)
        plan.tasks?.takeIf { it.isNotEmpty() }?.let { tasks ->
            Text(stringResource(Res.string.codeui_plan_tasks), style = BrainType.label, color = c.t2)
            tasks.forEach { t -> Text((if (t.done) "✓ " else "▸ ") + t.text, style = BrainType.bodySmall, color = if (t.done) c.t3 else c.t1) }
        }
        PlanDocsView(controller, o)
        if (o.canReview) {
            Text(stringResource(Res.string.codeui_plan_review_hint), style = BrainType.bodySmall, color = c.t2)
            if (revising) {
                OutlinedTextField(feedback, { feedback = it }, minLines = 2, maxLines = 6, modifier = Modifier.fillMaxWidth(),
                    label = { Text(stringResource(Res.string.codeui_plan_revise_hint)) })
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrainButton(stringResource(Res.string.codeui_plan_revise_send), onClick = { controller.reviewPlan("revise", feedback); revising = false; feedback = "" },
                        enabled = feedback.isNotBlank(), height = 40.dp, modifier = Modifier.weight(1f))
                    TextButton(onClick = { revising = false }) { Text(stringResource(Res.string.chat_cancel), color = c.t1) }
                }
            } else Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                BrainButton(stringResource(Res.string.codeui_plan_approve), onClick = { controller.reviewPlan("approve") }, height = 44.dp, modifier = Modifier.fillMaxWidth())
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrainButton(stringResource(Res.string.codeui_plan_revise), onClick = { revising = true }, filled = false, height = 40.dp, modifier = Modifier.weight(1f))
                    BrainButton(stringResource(Res.string.codeui_plan_reject), onClick = { rejecting = true }, filled = false, height = 40.dp, modifier = Modifier.weight(1f))
                }
            }
        }
    }
    if (rejecting) AlertDialog(
        onDismissRequest = { rejecting = false },
        title = { Text(stringResource(Res.string.codeui_plan_reject_title)) },
        text = { Text(stringResource(Res.string.codeui_plan_reject_text)) },
        confirmButton = { TextButton(onClick = { rejecting = false; controller.reviewPlan("reject") }) { Text(stringResource(Res.string.codeui_plan_reject)) } },
        dismissButton = { TextButton(onClick = { rejecting = false }) { Text(stringResource(Res.string.chat_cancel)) } },
    )
}

private fun planStateRes(state: String?) = when (state) {
    CodePlans.EXPLORING -> Res.string.codeui_plan_state_exploring
    CodePlans.PROPOSED -> Res.string.codeui_plan_state_proposed
    CodePlans.REVISING -> Res.string.codeui_plan_state_revising
    CodePlans.APPROVED -> Res.string.codeui_plan_state_approved
    CodePlans.APPLYING -> Res.string.codeui_plan_state_applying
    CodePlans.BLOCKED -> Res.string.codeui_plan_state_blocked
    CodePlans.VERIFYING -> Res.string.codeui_plan_state_verifying
    CodePlans.ARCHIVED -> Res.string.codeui_plan_state_archived
    CodePlans.FAILED -> Res.string.codeui_plan_state_failed
    CodePlans.REJECTED -> Res.string.codeui_plan_state_rejected
    else -> Res.string.codeui_plan_state_none
}

/** The documents of the change, each folded (the proposal opens first); nothing is shown when the server has none. */
@Composable
private fun PlanDocsView(controller: CodeController, o: OpenCode) {
    val c = BrainTheme.colors
    LaunchedEffect(o.session.id) { if (o.planDocs == null) controller.loadPlanDocs() }
    val st = o.planDocs ?: return
    val d = st.docs
    st.error?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
    if (d == null) return
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.chat_copy_code),
        copied = stringResource(Res.string.chat_copied),
        code = stringResource(Res.string.chat_code),
    )
    val proposal = d.proposal?.takeIf { it.isNotBlank() }
    val design = d.design?.takeIf { it.isNotBlank() }
    val tasks = d.tasks?.takeIf { it.isNotBlank() }
    if (proposal == null && design == null && tasks == null && d.specs.isEmpty()) return
    Text(stringResource(Res.string.codeui_live_plan_docs), style = BrainType.label, color = c.t2)
    proposal?.let { DocSection(o.session.id + "proposal", stringResource(Res.string.codeui_live_plan_doc_proposal), it, labels, startOpen = true) }
    design?.let { DocSection(o.session.id + "design", stringResource(Res.string.codeui_live_plan_doc_design), it, labels) }
    tasks?.let { DocSection(o.session.id + "tasks", stringResource(Res.string.codeui_live_plan_doc_tasks), it, labels) }
    if (d.specs.isNotEmpty()) {
        val md = d.specs.joinToString("\n\n") { sp -> "#### `${sp.path}`\n\n${sp.text}" }
        DocSection(o.session.id + "specs", stringResource(Res.string.codeui_live_plan_doc_specs) + " (${d.specs.size})", md, labels)
    }
}

@Composable
private fun DocSection(key: String, title: String, md: String, labels: ChatMarkdownLabels, startOpen: Boolean = false) {
    val c = BrainTheme.colors
    var open by remember(key) { mutableStateOf(startOpen) }
    val shape = RoundedCornerShape(12.dp)
    Column(Modifier.fillMaxWidth().clip(shape).border(BorderStroke(1.dp, c.line), shape)) {
        Row(
            Modifier.fillMaxWidth().background(c.s2).clickable { open = !open }.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(18.dp), tint = c.t3)
            Text(title, style = BrainType.label, color = c.t1)
        }
        if (open) Box(Modifier.fillMaxWidth().padding(12.dp)) { ChatMarkdown(md, labels) }
    }
}
