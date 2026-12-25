// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.shared.filing.FilingCard
import io.github.enricof64.eri.shared.filing.FilingFolder
import io.github.enricof64.eri.shared.filing.FilingStep
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

// «To tidy» (SPEC §999.5), the phone's screen: ONE row in Documenti that shows how much waits, and a dialog with the card (one question,
// one tap) or the weekly session (a timer, one step at a time). Draws nothing while the filer is off or nothing waits. File and folder
// names are content: drawn as they are, never translated.

private fun noteText(n: FilingNote): StringResource = when (n) {
    FilingNote.MOVED -> Res.string.filing_note_moved
    FilingNote.DONE -> Res.string.filing_note_done
    FilingNote.RELOAD -> Res.string.filing_note_reload
    FilingNote.SENSITIVE -> Res.string.filing_note_sensitive
    FilingNote.FOLDER_GONE -> Res.string.filing_note_folder_gone
    FilingNote.ALREADY -> Res.string.filing_note_already
    FilingNote.BLOCKED -> Res.string.filing_note_blocked
    FilingNote.REFUSED -> Res.string.filing_note_refused
    FilingNote.OFFLINE -> Res.string.filing_note_offline
    FilingNote.ERROR -> Res.string.filing_note_error
}

@Composable
fun FilingPanel(controller: FilingController, modifier: Modifier = Modifier) {
    val ui by controller.state.collectAsStateWithLifecycle()
    var open by rememberSaveable { mutableStateOf(false) }
    if (!ui.hasWork) return
    val waiting = ui.cards.size + ui.later + ui.waiting.total
    SectionCard(
        stringResource(Res.string.filing_title), Icons.Rounded.FolderOpen, BrainTheme.colors.aqua,
        modifier.padding(horizontal = Space.margin, vertical = Space.xs), onClick = { open = true },
        trailing = { Pill(waiting.toString()) },
    ) { Text(stringResource(Res.string.filing_blurb, assistantLabel()), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    if (open) FilingDialog(controller, onClose = { open = false })
}

@Composable
private fun FilingDialog(controller: FilingController, onClose: () -> Unit) {
    val ui by controller.state.collectAsStateWithLifecycle()
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(if (ui.step != null) Res.string.filing_session else Res.string.filing_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                ui.note?.let { n ->
                    Text(stringResource(noteText(n)), color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodyMedium)
                }
                val step = ui.step
                if (step != null) StepBody(controller, ui, step) else CardBody(controller, ui)
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(Res.string.filing_close)) } },
    )
}

@Composable
private fun CardBody(controller: FilingController, ui: FilingUi) {
    val card = ui.card
    if (card == null) {
        Text(stringResource(Res.string.filing_no_cards), style = MaterialTheme.typography.bodyMedium)
        SessionInvite(controller, ui)
        return
    }
    Text(card.name, style = MaterialTheme.typography.titleMedium)
    val where = if (card.keepFirst) card.anyway.firstOrNull() else card.folder
    if (where != null) Text("→ ${where.text}", style = MaterialTheme.typography.titleSmall)
    if (card.warning.isNotBlank() || ui.warned) {
        Text(card.warning.ifBlank { stringResource(Res.string.filing_note_sensitive) }, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
    }
    if (card.reason.isNotBlank()) Text(card.reason, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (card.keepFirst || ui.warned) AnywayRow(ui.anyway, controller::setAnyway)
    if (card.keepFirst) {
        Button(onClick = { controller.answer("keep") }, enabled = !ui.busy, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.filing_keep_here)) }
        if (where != null) OutlinedButton(onClick = { controller.answer("other", where) }, enabled = !ui.busy && ui.anyway, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(Res.string.filing_yes_anyway))
        }
    } else {
        Button(onClick = { controller.answer("approve") }, enabled = !ui.busy, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.filing_yes)) }
    }
    OutlinedButton(onClick = { controller.openPicker() }, enabled = !ui.busy, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.filing_elsewhere)) }
    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
        if (!card.keepFirst) TextButton(onClick = { controller.answer("keep") }, enabled = !ui.busy) { Text(stringResource(Res.string.filing_never)) }
        TextButton(onClick = { controller.answer("later") }, enabled = !ui.busy) { Text(stringResource(Res.string.filing_later)) }
    }
    if (ui.picking) Picker(controller, ui, card)
    if (ui.cards.size > 1) Text(stringResource(Res.string.filing_more, ui.cards.size - 1), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    SessionInvite(controller, ui)
}

@Composable
private fun Picker(controller: FilingController, ui: FilingUi, card: FilingCard) {
    val suggested: List<FilingFolder> = (card.others + card.anyway).distinctBy { it.uid }
    suggested.forEach { f -> OutlinedButton(onClick = { controller.answer("other", f) }, modifier = Modifier.fillMaxWidth()) { Text(f.text) } }
    SearchField(ui.query, controller::setQuery, stringResource(Res.string.filing_search))
    if (ui.choices.isEmpty()) Text(stringResource(Res.string.filing_no_folder), style = MaterialTheme.typography.bodySmall)
    ui.choices.forEach { f -> TextButton(onClick = { controller.answer("other", f) }, modifier = Modifier.fillMaxWidth()) { Text(f.text) } }
}

@Composable
private fun AnywayRow(checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
        Checkbox(checked, onChange)
        Text(stringResource(Res.string.filing_anyway), style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun SessionInvite(controller: FilingController, ui: FilingUi) {
    if (ui.waiting.total == 0) return
    Spacer(Modifier.height(Space.xs))
    Text(stringResource(Res.string.filing_session_intro, ui.waiting.minutes), style = MaterialTheme.typography.bodySmall)
    OutlinedButton(onClick = controller::startSession, enabled = !ui.busy, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.filing_start)) }
}

@Composable
private fun StepBody(controller: FilingController, ui: FilingUi, step: FilingStep) {
    if (step.closed) {
        Text(step.message, style = MaterialTheme.typography.titleSmall)
        Button(onClick = controller::closeSession, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.filing_close)) }
        return
    }
    // the timer the person sees: counted down on screen from the seconds the server gave for this step
    var seconds by remember(step.id) { mutableIntStateOf(step.secondsLeft) }
    LaunchedEffect(step.id) { while (seconds > 0) { delay(1000); seconds -= 1 } }
    Text("${(seconds / 60).toString().padStart(2, '0')}:${(seconds % 60).toString().padStart(2, '0')}", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Text(
        when (step.kind) {
            "card" -> stringResource(Res.string.filing_step_card)
            "group" -> stringResource(Res.string.filing_step_group, step.items.size)
            "backlog" -> stringResource(Res.string.filing_step_backlog)
            "rule" -> stringResource(Res.string.filing_step_rule, step.docType, step.domain.ifBlank { step.correspondent })
            "audit" -> stringResource(Res.string.filing_step_audit, assistantLabel())
            else -> stringResource(Res.string.filing_step_unknown)
        },
        style = MaterialTheme.typography.titleSmall,
    )
    step.items.forEach { i -> Text(if (i.target.isNotBlank()) "${i.label} → ${i.target}" else i.label, style = MaterialTheme.typography.bodyMedium) }
    if (step.folder.isNotEmpty()) Text("→ " + (if (step.space.isNotBlank()) "${step.space} / " else "") + step.folder.joinToString(" / "), style = MaterialTheme.typography.titleSmall)
    if (step.reason.isNotBlank() && !step.needsAnyway) Text(step.reason, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (step.needsAnyway) {
        Text(stringResource(Res.string.filing_note_sensitive), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        AnywayRow(ui.anyway, controller::setAnyway)
    }
    filingStepActions(step).forEach { a ->
        val label = when (a) { "yes" -> Res.string.filing_yes; "no" -> Res.string.filing_no; else -> Res.string.filing_skip }
        val enabled = !ui.busy && !(a == "yes" && step.needsAnyway && !ui.anyway)
        if (a == "yes") Button(onClick = { controller.answerStep(a) }, enabled = enabled, modifier = Modifier.fillMaxWidth()) { Text(stringResource(label)) }
        else OutlinedButton(onClick = { controller.answerStep(a) }, enabled = enabled, modifier = Modifier.fillMaxWidth()) { Text(stringResource(label)) }
    }
    TextButton(onClick = { controller.answerStep("stop") }, enabled = !ui.busy) { Text(stringResource(Res.string.filing_stop)) }
}
