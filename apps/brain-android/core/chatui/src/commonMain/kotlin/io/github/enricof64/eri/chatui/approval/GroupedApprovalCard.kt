// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.GroupUi
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalGroup
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** What the person can do on a group card; the host wraps the approve in ONE unlock for the whole call (deny needs none). */
class GroupActions(
    val onToggle: (id: String) -> Unit,
    val onSelectAll: (all: Boolean) -> Unit,
    /** Called after the confirmation sheet with the ids the sheet LISTED: unlock once, then the batch call for exactly those. */
    val onApprove: (ids: Set<String>) -> Unit,
    val onDenyAll: () -> Unit,
    val onDenyItem: (id: String) -> Unit,
    val onDismiss: () -> Unit = {},
)

/**
 * SPEC §312: ONE card for the pending requests of a group: a summary line, an expandable list with EVERY item's real
 * details and its tick (a higher-risk item starts unticked and marked), «Approve selected (N)» behind a confirmation
 * sheet that lists them all, «Deny all» and a per-item «Deny». Every per-item outcome of the last call is shown.
 */
@Composable
fun GroupedApprovalCard(
    group: ApprovalGroup,
    ui: GroupUi,
    strings: ApprovalStrings,
    actions: GroupActions,
    modifier: Modifier = Modifier,
    /** The list starts open (screenshots and tests). */
    startOpen: Boolean = false,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    var open by remember(group.id) { mutableStateOf(startOpen) }
    var confirm by remember(group.id) { mutableStateOf(false) }
    val selected = group.cards.filter { it.id in ui.selection.on }
    val title = group.title.ifBlank { null }
    val summary = when {
        title != null -> strings.summary(group.cards.size, title)
        group.cards.firstOrNull()?.agent?.isNotBlank() == true -> strings.summaryNoTitle(group.cards.size, group.cards.first().agent)
        else -> strings.summaryPlain(group.cards.size)
    }
    Column(
        modifier.fillMaxWidth().clip(shape).background(c.amberDeep).border(BorderStroke(1.dp, c.amberContainer), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(strings.label, style = BrainType.overline, color = c.amber)
        Text(summary, style = BrainType.cardTitle, color = c.t1)
        GroupResultLine(ui, strings)
        ui.callError?.let { Text(strings.callError(it), style = BrainType.bodySmall, color = c.rose) }
        if (group.cards.any { it.higherRisk }) Text(strings.risk, style = BrainType.bodySmall, color = c.amber)
        TextButton(onClick = { open = !open }) { Text(if (open) strings.hide else strings.showAll(group.cards.size), color = c.t1) }
        if (open) {
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                val all = selected.size == group.cards.count { !it.higherRisk } && selected.none { it.higherRisk }
                TextButton(onClick = { actions.onSelectAll(!all) }) { Text(if (all) strings.selectNone else strings.selectAll, color = c.t1) }
            }
            group.cards.forEach { card ->
                GroupItemRow(card, card.id in ui.selection.on, ui.failed[card.id], !ui.sending, strings, actions)
            }
            ui.decided.forEach { d ->
                Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                    Text(d.label, style = BrainType.bodySmall, color = c.t2)
                    Text(strings.itemResult(d.result), style = BrainType.meta, color = c.t2)
                }
            }
        }
        if (ui.sending) Text(strings.sending, style = BrainType.bodySmall, color = c.t2)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainButton(strings.approve(selected.size), onClick = { confirm = true }, height = 40.dp,
                enabled = selected.isNotEmpty() && !ui.sending, modifier = Modifier.weight(1f))
            TextButton(onClick = actions.onDenyAll, enabled = !ui.sending) { Text(strings.denyAll, color = c.t1) }
        }
    }
    // the sheet lists what is selected when it OPENS; a member that arrives while it is open is not approved
    val shownIds = remember(confirm) { selected.map { it.id }.toSet() }
    if (confirm) ConfirmApproveSheet(selected.filter { it.id in shownIds }, strings, onCancel = { confirm = false }, onConfirm = { confirm = false; actions.onApprove(shownIds) })
}

@Composable
private fun GroupResultLine(ui: GroupUi, strings: ApprovalStrings) {
    if (ui.counts.isEmpty()) return
    val parts = buildList {
        ui.counts["approved"]?.takeIf { it > 0 }?.let { add(strings.resultApproved(it)) }
        ui.counts["denied"]?.takeIf { it > 0 }?.let { add(strings.resultDenied(it)) }
        ui.counts["expired"]?.takeIf { it > 0 }?.let { add(strings.resultExpired(it)) }
        ui.counts["already_decided"]?.takeIf { it > 0 }?.let { add(strings.resultAlready(it)) }
        ui.counts["error"]?.takeIf { it > 0 }?.let { add(strings.resultError(it)) }
    }
    if (parts.isNotEmpty()) Text(parts.joinToString(" · "), style = BrainType.bodySmall,
        color = if (ui.counts["error"].let { it != null && it > 0 }) BrainTheme.colors.rose else BrainTheme.colors.t1)
}

@Composable
private fun GroupItemRow(card: ApprovalCard, checked: Boolean, error: String?, enabled: Boolean, strings: ApprovalStrings, actions: GroupActions) {
    val c = BrainTheme.colors
    val label = card.title.ifBlank { card.text }
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(
            Modifier.fillMaxWidth().toggleable(value = checked, enabled = enabled, role = Role.Checkbox, onValueChange = { actions.onToggle(card.id) })
                .semantics { contentDescription = strings.selectItem(label) },
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Checkbox(checked = checked, onCheckedChange = null, enabled = enabled)
            Column(Modifier.weight(1f)) {
                Text(label, style = BrainType.bodySmall, color = c.t1)
                if (card.higherRisk) Text(strings.risk, style = BrainType.meta, color = c.amber)
            }
            TextButton(onClick = { actions.onDenyItem(card.id) }, enabled = enabled) { Text(strings.denyItem, color = c.t2) }
        }
        if (card.paramsText.isNotBlank()) Text(card.paramsText, style = BrainType.mono, color = c.t2,
            modifier = Modifier.padding(start = 40.dp).horizontalScroll(rememberScrollState()))
        error?.let { Text(strings.itemError(it), style = BrainType.meta, color = c.rose, modifier = Modifier.padding(start = 40.dp)) }
    }
}

/** The explicit confirmation: EVERY selected item with its parameters, from the server's fields. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ConfirmApproveSheet(selected: List<ApprovalCard>, strings: ApprovalStrings, onCancel: () -> Unit, onConfirm: () -> Unit) {
    val c = BrainTheme.colors
    ModalBottomSheet(onDismissRequest = onCancel, containerColor = c.s1) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(strings.confirmTitle(selected.size), style = BrainType.cardTitle, color = c.t1)
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                selected.forEach { card ->
                    Column {
                        Text(card.title.ifBlank { card.text }, style = BrainType.bodySmall, color = c.t1)
                        if (card.paramsText.isNotBlank()) Text(card.paramsText, style = BrainType.mono, color = c.t2)
                        if (card.higherRisk) Text(strings.risk, style = BrainType.meta, color = c.amber)
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
                BrainButton(strings.confirmApprove(selected.size), onClick = onConfirm, height = 44.dp, modifier = Modifier.weight(1f))
                TextButton(onClick = onCancel) { Text(strings.cancel, color = c.t1) }
            }
        }
    }
}

/** The result of a group with nothing left waiting: counts, the items' results and the ones not applied, until dismissed. */
@Composable
fun GroupResultCard(ui: GroupUi, strings: ApprovalStrings, actions: GroupActions, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    Column(modifier.fillMaxWidth().clip(shape).background(c.amberDeep).border(BorderStroke(1.dp, c.amberContainer), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(strings.resultTitle, style = BrainType.overline, color = c.amber)
        GroupResultLine(ui, strings)
        ui.callError?.let { Text(strings.callError(it), style = BrainType.bodySmall, color = c.rose) }
        ui.decided.forEach { d ->
            Column { Text(d.label, style = BrainType.bodySmall, color = c.t1); Text(strings.itemResult(d.result), style = BrainType.meta, color = c.t2) }
        }
        TextButton(onClick = actions.onDismiss) { Text(strings.dismiss, color = c.t1) }
    }
}
