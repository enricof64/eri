// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.Cancel
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.HourglassEmpty
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.model.ApprovalOutcomes
import io.github.enricof64.eri.shared.model.OutcomeRow
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

internal fun outcomeIcon(status: String): ImageVector = when (status) {
    "failed" -> Icons.Rounded.ErrorOutline
    "partial" -> Icons.Rounded.WarningAmber
    "requested" -> Icons.Rounded.Schedule
    "denied" -> Icons.Rounded.Block
    "expired" -> Icons.Rounded.HourglassEmpty
    "cancelled" -> Icons.Rounded.Cancel
    else -> Icons.Rounded.TaskAlt
}

@Composable
internal fun outcomeTint(status: String): Color {
    val c = BrainTheme.colors
    return when (status) { "failed" -> c.rose; "partial" -> c.amber; "done" -> c.t2; else -> c.t2 }
}

/**
 * The outcome of one or more approvals as a COMPACT row (SPEC §312.4): status icon, the action's title and one sentence, with an
 * expander for the readable fields; the raw result only behind «Technical details». Two or more (a batch) = ONE grouped row
 * («12 done, 2 failed») with the per-item rows under its expander, failures first. Also rebuilt from the history.
 */
@Composable
fun ApprovalOutcomeView(rows: List<OutcomeRow>, strings: OutcomeStrings, modifier: Modifier = Modifier, startOpen: Boolean = false,
                        progressStrings: ProgressStrings = ProgressStrings.english()) {
    if (rows.isEmpty()) return
    // SPEC §312.5b: an outcome whose display is a progress list (a batch's per-item results) is that card
    rows.singleOrNull()?.progress?.let { p -> ProgressDisplayCard(p, rows[0].key, progressStrings, modifier); return }
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(14.dp)
    Column(modifier.fillMaxWidth().clip(shape).border(BorderStroke(1.dp, c.line2), shape).padding(horizontal = 12.dp, vertical = 6.dp)) {
        if (rows.size == 1) OutcomeLine(rows[0], strings, nested = false, startOpen = startOpen)
        else GroupedOutcome(rows, strings, startOpen)
    }
}

@Composable
private fun GroupedOutcome(rows: List<OutcomeRow>, strings: OutcomeStrings, startOpen: Boolean) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(startOpen) }
    val sorted = remember(rows) { ApprovalOutcomes.sort(rows) }
    val counts = remember(rows) { ApprovalOutcomes.counts(rows) }
    val summary = strings.counts(counts)
    val worst = sorted.first().status
    val state = if (open) strings.collapse else strings.expand
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }.padding(vertical = 6.dp).semantics { stateDescription = state; contentDescription = summary },
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(outcomeIcon(if (ApprovalOutcomes.needsLook(worst)) worst else "done"), null, Modifier.size(18.dp), tint = outcomeTint(worst))
        Column(Modifier.weight(1f)) {
            Text(strings.groupTitle(rows.size), style = BrainType.bodySmall, color = c.t1)
            Text(summary, style = BrainType.meta, color = outcomeTint(worst))
        }
        Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3)
    }
    if (open) Column(Modifier.padding(start = 28.dp, bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        sorted.forEachIndexed { i, r -> androidx.compose.runtime.key(r.key.ifEmpty { "row-$i" }) { OutcomeLine(r, strings, nested = true) } }
    }
}

@Composable
private fun OutcomeLine(r: OutcomeRow, strings: OutcomeStrings, nested: Boolean, startOpen: Boolean = false) {
    val c = BrainTheme.colors
    var open by remember(r.key) { mutableStateOf(startOpen) }
    var tech by remember(r.key) { mutableStateOf(false) }
    val expandable = r.fields.isNotEmpty() || r.tech.isNotEmpty()
    val status = strings.status(r.status)
    val state = if (open) strings.collapse else strings.expand
    val title = r.title.ifBlank { status }
    Row(
        Modifier.fillMaxWidth().then(if (expandable) Modifier.clickable(role = Role.Button) { open = !open } else Modifier)
            .padding(vertical = if (nested) 4.dp else 6.dp)
            .semantics { if (expandable) stateDescription = state; contentDescription = listOf(status, title, r.summary).filter { it.isNotBlank() }.joinToString(": ") },
        verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(outcomeIcon(r.status), null, Modifier.size(18.dp), tint = outcomeTint(r.status))
        Column(Modifier.weight(1f)) {
            Text(title, style = BrainType.bodySmall, color = c.t1)
            if (r.summary.isNotBlank()) Text(r.summary, style = BrainType.meta, color = if (r.status == "failed") c.rose else c.t2)
            OutcomeCheckBadge(r.check, Modifier.padding(top = 2.dp))        // SPEC §420: only when the server sent a verdict
        }
        if (expandable) Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3)
    }
    if (open) Column(Modifier.padding(start = 28.dp, bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        r.fields.forEach { f ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(f.label, style = BrainType.meta, color = c.t3, modifier = Modifier.weight(0.38f))
                Text(f.value, style = BrainType.meta, color = c.t1, modifier = Modifier.weight(0.62f))
            }
        }
        if (r.tech.isNotEmpty()) {
            Text(strings.tech, style = BrainType.meta, color = c.t2, modifier = Modifier.clickable(role = Role.Button) { tech = !tech }.padding(vertical = 4.dp))
            if (tech) Text(r.tech, style = BrainType.mono, color = c.t2, modifier = Modifier.horizontalScroll(rememberScrollState()))
        }
    }
}
