// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.mailcard

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Redo
import androidx.compose.material.icons.rounded.Undo
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.mail.*
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * The email composer card in the shared chat (SPEC §263): the same fields and actions as the web
 * card. All the rules are in [MailCardState]/[MailCardController]; this only draws them and calls
 * the controller on a click. Nothing in the card runs because of its text: the SEND is the person's
 * tap on [MailCardStrings.send] (or the menu), and the server opens a 10-second window.
 *
 * [nowMs] is the wall clock (injected: the module has no clock of its own). Not attached to a chat
 * message yet: the host wires it where a message carries a [MailCardRef] and declares `cards: ["mail"]`
 * in its `hello`, which is what turns the card on for that client.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MailCardPanel(
    controller: MailCardController,
    strings: MailCardStrings,
    nowMs: () -> Long,
    modifier: Modifier = Modifier,
) {
    val state = controller.state
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboardManager.current
    // the state is plain Kotlin: every change bumps `rev`, which the composition reads
    var rev by remember { mutableStateOf(0) }
    @Suppress("UNUSED_VARIABLE") val observed = rev
    var clock by remember { mutableLongStateOf(nowMs()) }
    var menu by remember { mutableStateOf(false) }
    var ccOpen by remember { mutableStateOf(state.showCc) }
    var addTo by remember { mutableStateOf("") }
    var addCc by remember { mutableStateOf("") }
    var helpText by remember { mutableStateOf("") }
    var helpOpen by remember { mutableStateOf(false) }
    var copied by remember { mutableStateOf(false) }
    fun bump() { rev++ }
    fun act(block: suspend () -> Unit) { scope.launch { block(); bump() } }
    fun recheck() { scope.launch { controller.recheck(); bump() } }

    // the window: tick the countdown, poll the server until it decides
    LaunchedEffect(state.polling) {
        while (state.polling) {
            clock = nowMs(); delay(1000)
            controller.refresh(); bump()
        }
    }

    val editable = state.editable
    Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(strings.title, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                Text(strings.stateLabel(state.phase), style = MaterialTheme.typography.labelMedium)
            }
            // From: the person's own mailboxes only
            if (state.fromOptions.size > 1 && editable) {
                var fromMenu by remember { mutableStateOf(false) }
                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Text("${strings.from}:", style = MaterialTheme.typography.bodyMedium)
                    TextButton({ fromMenu = true }) { Text(state.fromEmail.ifEmpty { state.account }); Icon(Icons.Rounded.ExpandMore, null) }
                    DropdownMenu(fromMenu, { fromMenu = false }) {
                        state.fromOptions.forEach { o ->
                            DropdownMenuItem(text = { Text(o.email.ifEmpty { o.name }) },
                                onClick = { if (state.setAccount(o.name)) recheck(); fromMenu = false; bump() })
                        }
                    }
                }
            } else Text("${strings.from}: ${state.fromEmail.ifEmpty { state.account }}", style = MaterialTheme.typography.bodyMedium)

            RecipientRow(strings.to, state.to, state, "to", addTo, { addTo = it }, strings, editable) { field, text ->
                val r = state.addRecipients(field, text)
                state.error = when { r.bad.isNotEmpty() -> strings.invalidAddress; r.over -> strings.tooManyRecipients; else -> "" }
                addTo = r.bad.joinToString(" "); bump(); if (r.added.isNotEmpty()) recheck()
            }
            if (ccOpen || state.cc.isNotEmpty()) {
                RecipientRow(strings.cc, state.cc, state, "cc", addCc, { addCc = it }, strings, editable) { field, text ->
                    val r = state.addRecipients(field, text)
                    state.error = when { r.bad.isNotEmpty() -> strings.invalidAddress; r.over -> strings.tooManyRecipients; else -> "" }
                    addCc = r.bad.joinToString(" "); bump(); if (r.added.isNotEmpty()) recheck()
                }
            } else if (editable) TextButton({ ccOpen = true }) { Text(strings.addCc) }

            OutlinedTextField(state.subject, { state.setSubject(it); bump() }, Modifier.fillMaxWidth(), enabled = editable,
                label = { Text(strings.subject) }, singleLine = true)
            OutlinedTextField(state.body, { state.setBody(it); bump() }, Modifier.fillMaxWidth(), enabled = editable,
                label = { Text(strings.body) }, minLines = 6, maxLines = 14)

            if (editable) {
                // «Help me write»: rewrites THIS card in place, never sends. Closed by default: the card stays short.
                TextButton({ helpOpen = !helpOpen }) {
                    Icon(Icons.Rounded.AutoAwesome, null)
                    Text(" ${strings.help}", style = MaterialTheme.typography.labelLarge)
                }
                if (helpOpen) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf(MailPreset.SHORTER to strings.presetShorter, MailPreset.FORMAL to strings.presetFormal,
                            MailPreset.ENGLISH to strings.presetEnglish).forEach { (p, label) ->
                            AssistChip(onClick = { act { controller.rewrite(p.instruction) } }, label = { Text(label) })
                        }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        OutlinedTextField(helpText, { helpText = it }, Modifier.weight(1f), placeholder = { Text(strings.helpHint) }, singleLine = true)
                        OutlinedButton({ val t = helpText; helpText = ""; act { controller.rewrite(t) } }, enabled = helpText.isNotBlank()) { Text(strings.helpGo) }
                    }
                }
            }

            Row {
                IconButton({ state.undo(); bump() }, enabled = state.canUndo) { Icon(Icons.Rounded.Undo, strings.undoEdit) }
                IconButton({ state.redo(); bump() }, enabled = state.canRedo) { Icon(Icons.Rounded.Redo, strings.redoEdit) }
                IconButton({ clipboard.setText(AnnotatedString(state.copyText())); copied = true }) { Icon(Icons.Rounded.ContentCopy, strings.copy) }
                if (copied) Text(strings.copied, style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(top = 14.dp))
            }

            HorizontalDivider()
            // the state line: the window, the outcome, the plain «cannot be recalled»
            when (state.phase) {
                MailCardPhase.SENDING -> Column {
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Text(strings.sending(state.secondsLeft(clock)), style = MaterialTheme.typography.titleSmall)
                        OutlinedButton({ act { controller.undoSend() } }, enabled = state.busy.isEmpty()) { Text(strings.undoSend) }
                    }
                    Text(strings.sendingNote, style = MaterialTheme.typography.bodySmall)
                }
                MailCardPhase.SENT -> Column {
                    Text(strings.sent, style = MaterialTheme.typography.titleSmall)
                    if (state.result.isNotEmpty()) Text(state.result, style = MaterialTheme.typography.bodySmall)
                    if (state.undoRefused.isNotEmpty()) Text(strings.tooLate, style = MaterialTheme.typography.bodySmall)
                }
                MailCardPhase.UNKNOWN -> Text(strings.unknown, color = MaterialTheme.colorScheme.error)
                MailCardPhase.UNDONE -> Text(strings.undone)
                MailCardPhase.FAILED -> Text(strings.failed + " " + state.result, color = MaterialTheme.colorScheme.error)
                MailCardPhase.DRAFT -> if (state.result.contains("Draft", ignoreCase = true)) Text(strings.saved)
            }
            if (state.error.isNotEmpty()) Text(state.error, color = MaterialTheme.colorScheme.error)
            if (editable && state.hasWarnings) Text(strings.warnSummary, style = MaterialTheme.typography.bodySmall)

            if (editable) {
                val problem = state.problem()
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    Button({ act { controller.send("now") } }, enabled = problem == null) {
                        Icon(Icons.AutoMirrored.Rounded.Send, null); Text(" " + strings.send)
                    }
                    IconButton({ menu = true }, enabled = problem == null) { Icon(Icons.Rounded.ExpandMore, strings.sendMenu) }
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem(text = { Text(strings.sendNow) }, onClick = { menu = false; act { controller.send("now") } })
                        DropdownMenuItem(text = { Text(strings.saveDraft) }, onClick = { menu = false; act { controller.send("draft") } })
                    }
                }
                if (problem != null) Text(strings.problem(problem), style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RecipientRow(
    label: String, list: List<String>, state: MailCardState, field: String, input: String, onInput: (String) -> Unit,
    strings: MailCardStrings, editable: Boolean, commit: (String, String) -> Unit,
) {
    Column {
        Text(label, style = MaterialTheme.typography.labelMedium)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            list.forEach { a ->
                val w = state.warningFor(a)
                val why = listOfNotNull(if (w?.new == true) strings.warnNew else null,
                    if (w?.external == true) strings.warnExternal else null).joinToString(" · ")
                Column {
                    InputChip(selected = w != null, onClick = { if (editable) { state.removeRecipient(field, a); commit(field, "") } },
                        label = { Text(if (w != null) "! $a" else a) }, enabled = editable || true,
                        trailingIcon = if (editable) {
                            { Icon(Icons.Rounded.Close, strings.remove(a)) }
                        } else null)
                    if (why.isNotEmpty()) Text(why, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
                }
            }
        }
        if (editable) {
            OutlinedTextField(input, { v -> onInput(v); if (v.endsWith(" ") || v.endsWith(",") || v.endsWith(";")) commit(field, v) },
                Modifier.fillMaxWidth(), placeholder = { Text(strings.addAddress) }, singleLine = true)
        }
    }
}
