// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.AssistMode
import io.github.enricof64.eri.mail.AssistPreset
import io.github.enricof64.eri.mail.AssistRequest
import io.github.enricof64.eri.mail.AssistState
import io.github.enricof64.eri.mail.AssistTone
import io.github.enricof64.eri.mail.ComposeMode
import io.github.enricof64.eri.mail.ComposePhase
import io.github.enricof64.eri.mail.ComposeState
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.RewriteKind
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** The composer: From, To / Cc with contact suggestions, Subject, the text, and the writing assistant. [backSignal] counts back presses from the system. */
@Composable
internal fun ComposeScreen(env: MailAppEnv, session: MailSession, s: ComposeState, inbox: InboxState, backSignal: Int) {
    val colors = BrainTheme.colors
    val cc = session.compose
    var leaving by remember { mutableStateOf(false) }
    var toText by remember(s.cardId) { mutableStateOf("") }
    var ccText by remember(s.cardId) { mutableStateOf("") }
    var showCc by remember(s.cardId) { mutableStateOf(s.cc.isNotEmpty()) }
    var showBcc by remember(s.cardId) { mutableStateOf(s.bcc.isNotEmpty()) }
    var bccText by remember(s.cardId) { mutableStateOf("") }
    var discarding by remember { mutableStateOf(false) }
    var badAddress by remember { mutableStateOf(false) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    // one assistant per message: an answer left over from another one can never land in this body
    val assist = remember(s.cardId) { io.github.enricof64.eri.mail.AssistController(session.repo.backend, scope) }
    val phone = env.phoneContacts
    var phoneOn by remember { mutableStateOf(phone?.granted() == true) }
    LaunchedEffect(phoneOn) { cc.phoneContacts = if (phone != null && phoneOn) { q -> phone.search(q) } else null }
    fun leave() { if (s.dirty) leaving = true else cc.close() }
    LaunchedEffect(backSignal) { if (backSignal > 0) { if (s.dirty) leaving = true else cc.close() } }
    fun commit() { if (toText.isNotBlank()) { badAddress = !cc.addTo(toText); if (!badAddress) toText = "" }; if (ccText.isNotBlank() && cc.addCc(ccText)) ccText = ""; if (bccText.isNotBlank() && cc.addBcc(bccText)) bccText = "" }

    Column(Modifier.fillMaxSize().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(start = Space.xs, end = Space.margin, top = Space.sm), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
            IconButton(onClick = ::leave) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.action_back), tint = colors.t1) }
            Text(
                stringResource(when (s.mode) { ComposeMode.NEW -> Res.string.compose_title_new; ComposeMode.FORWARD -> Res.string.compose_title_forward; else -> Res.string.compose_title_reply }),
                style = BrainType.screenTitle, color = colors.t1, modifier = Modifier.weight(1f).semantics { heading() },
            )
            if (s.phase == ComposePhase.EDITING || s.phase == ComposePhase.SAVING || s.phase == ComposePhase.SENDING) {
                TextButton(onClick = { commit(); cc.saveDraft() }, enabled = s.phase == ComposePhase.EDITING && s.dirty) { Text(stringResource(Res.string.compose_save_draft), color = colors.t2) }
                Button(onClick = { commit(); cc.send() }, enabled = s.phase == ComposePhase.EDITING && s.uploading.isEmpty() && !s.carrying, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text(stringResource(if (s.phase == ComposePhase.SENDING) Res.string.compose_sending else Res.string.compose_send))
                }
            }
        }
        when (s.phase) {
            ComposePhase.LOADING -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
                    Text(stringResource(Res.string.compose_loading), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.sm))
                }
            }
            ComposePhase.FAILED_TO_START -> Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(stringResource(Res.string.compose_err_start, s.error?.code.orEmpty()), style = BrainType.bodySmall, color = colors.t1)
                OutlinedButton(onClick = { cc.start(s.mailbox, s.mode, s.messageId) }, modifier = Modifier.padding(top = Space.md)) { Text(stringResource(Res.string.thread_retry)) }
                TextButton(onClick = cc::close) { Text(stringResource(Res.string.action_close), color = colors.t2) }
            }
            else -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.margin)) {
                s.error?.let { e -> Banner(errorText(e), colors.rose, Modifier.padding(horizontal = 0.dp)) }
                if (s.draftSaved && !s.dirty && s.error == null) Text(stringResource(Res.string.compose_draft_saved), style = BrainType.meta, color = colors.aqua, modifier = Modifier.padding(vertical = Space.xs))
                if (s.fromOptions.size > 1) FromPicker(s, cc::setFrom)
                else if (s.from.isNotBlank()) Text(stringResource(Res.string.compose_from) + ": " + s.from, style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(vertical = Space.xs))
                RecipientField(stringResource(Res.string.compose_to), s.to, toText, { toText = it; badAddress = false; cc.suggestFor(it) }, cc::removeTo, ::commit, s, badAddress,
                    onPick = { a -> cc.addTo(a); toText = ""; cc.clearSuggestions() })
                if (phone != null && !phoneOn) TextButton(onClick = { phone.request { ok -> phoneOn = ok } }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.compose_phone_contacts), color = colors.t2) }
                if (showCc) RecipientField(stringResource(Res.string.compose_cc), s.cc, ccText, { ccText = it; cc.suggestFor(it) }, cc::removeCc, ::commit, s, false,
                    onPick = { a -> cc.addCc(a); ccText = ""; cc.clearSuggestions() })
                if (showBcc) {
                    RecipientField(stringResource(Res.string.compose_bcc), s.bcc, bccText, { bccText = it; cc.suggestFor(it) }, cc::removeBcc, ::commit, s, false,
                        onPick = { a -> cc.addBcc(a); bccText = ""; cc.clearSuggestions() })
                    Text(stringResource(Res.string.compose_bcc_note), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
                }
                if (!showCc || !showBcc) Row(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                    if (!showCc) TextButton(onClick = { showCc = true }) { Text(stringResource(Res.string.compose_add_cc), color = colors.t2) }
                    if (!showBcc) TextButton(onClick = { showBcc = true }) { Text(stringResource(Res.string.compose_add_bcc), color = colors.t2) }
                }
                OutlinedTextField(
                    s.subject, cc::setSubject, label = { Text(stringResource(Res.string.compose_subject)) }, singleLine = true, modifier = Modifier.fillMaxWidth().padding(top = Space.xs),
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = ImeAction.Next),
                )
                AttachmentsSection(env, cc, s)
                TemplatePicker(session, s, inbox.features.templates)
                if (inbox.features.assistDraft) AssistBar(session, assist, s, inbox.tone)
                OutlinedTextField(
                    s.body, cc::setBody, label = { Text(stringResource(Res.string.compose_body)) }, minLines = 10,
                    modifier = Modifier.fillMaxWidth().padding(top = Space.sm),
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                )
                TextButton(onClick = { discarding = true }, enabled = s.phase == ComposePhase.EDITING, modifier = Modifier.heightIn(min = 48.dp).padding(bottom = Space.xl)) {
                    Text(stringResource(Res.string.compose_discard), color = colors.rose)
                }
            }
        }
    }
    if (discarding) AlertDialog(
        onDismissRequest = { discarding = false },
        title = { Text(stringResource(Res.string.compose_discard_title)) },
        text = { Text(stringResource(Res.string.compose_discard_body)) },
        confirmButton = { TextButton(onClick = { discarding = false; cc.discard() }) { Text(stringResource(Res.string.compose_discard), color = colors.rose) } },
        dismissButton = { TextButton(onClick = { discarding = false }) { Text(stringResource(Res.string.compose_keep_editing)) } },
    )
    if (leaving) AlertDialog(
        onDismissRequest = { leaving = false },
        title = { Text(stringResource(Res.string.compose_leave_title)) },
        text = { Text(stringResource(Res.string.compose_leave_body)) },
        confirmButton = { TextButton(onClick = { leaving = false; cc.saveDraft { cc.close() } }) { Text(stringResource(Res.string.compose_save_draft)) } },
        dismissButton = {
            Row {
                TextButton(onClick = { leaving = false }) { Text(stringResource(Res.string.compose_keep_editing)) }
                TextButton(onClick = { leaving = false; cc.discard() }) { Text(stringResource(Res.string.compose_discard), color = colors.rose) }
            }
        },
    )
}

/** The files of the message: what is on the card (name, size, remove), what is going up, the picker, the original's files on a forward, and why one was refused. */
@Composable
private fun AttachmentsSection(env: MailAppEnv, cc: io.github.enricof64.eri.mail.ComposeController, s: ComposeState) {
    val colors = BrainTheme.colors
    val picker = env.filePicker
    val a = s.attachments
    val editing = s.phase == ComposePhase.EDITING
    if (picker == null && s.files.isEmpty() && s.originalFiles.isEmpty() && s.uploading.isEmpty()) return
    Column(Modifier.fillMaxWidth().padding(top = Space.sm).clip(RoundedCornerShape(16.dp)).background(colors.s2).padding(Space.sm)) {
        Text(stringResource(Res.string.compose_attachments), style = BrainType.label, color = colors.t2)
        s.files.forEach { f ->
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(f.name, style = BrainType.body, color = colors.t1, maxLines = 1)
                    Text(sizeText(f.size) + if (f.problem.isNotBlank()) "  ·  " + stringResource(Res.string.compose_attach_problem, f.problem) else "", style = BrainType.meta, color = if (f.problem.isNotBlank()) colors.rose else colors.t3)
                }
                // a file the person added is deleted; one the server carried from elsewhere is unticked there, so only uploads get the button
                if (f.source == "upload") IconButton(onClick = { cc.detach(f.i) }, enabled = editing) {
                    Icon(Icons.Rounded.Close, stringResource(Res.string.compose_attach_remove, f.name), tint = colors.t2, modifier = Modifier.size(18.dp))
                }
            }
        }
        s.uploading.forEach { n ->
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                Text(stringResource(Res.string.compose_attach_uploading, n), style = BrainType.meta, color = colors.t2, maxLines = 1)
            }
        }
        if (s.carrying) Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
            Text(stringResource(Res.string.compose_original_add) + "...", style = BrainType.meta, color = colors.t2)
        }
        if (a != null && a.count > 0) Text(stringResource(Res.string.compose_attach_total, sizeText(a.total), a.count), style = BrainType.meta, color = colors.t3)
        s.attachError?.let { e -> Text(attachErrorText(e), style = BrainType.bodySmall, color = colors.rose, modifier = Modifier.padding(top = Space.xs)) }
        if (s.originalFiles.isNotEmpty()) Column(Modifier.padding(top = Space.xs)) {
            Text(stringResource(Res.string.compose_original_files, s.originalFiles.size) + " " + s.originalFiles.joinToString(", ") { it.name }.take(160), style = BrainType.bodySmall, color = colors.t1)
            Row {
                TextButton(onClick = cc::carryOriginalFiles, enabled = editing && s.uploading.isEmpty() && !s.carrying, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.compose_original_add)) }
                TextButton(onClick = cc::skipOriginalFiles, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.compose_original_skip), color = colors.t2) }
            }
        }
        if (s.skippedFiles.isNotEmpty()) Text(stringResource(Res.string.compose_original_skipped, s.skippedFiles.joinToString(", ") { it.name }.take(200)), style = BrainType.meta, color = colors.rose, modifier = Modifier.padding(top = Space.xs))
        if (picker != null) OutlinedButton(
            onClick = { picker.pick { files -> cc.attach(files) } }, enabled = editing,
            modifier = Modifier.padding(top = Space.xs).heightIn(min = 48.dp),
        ) { Icon(Icons.Rounded.AttachFile, null, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.compose_attach), modifier = Modifier.padding(start = Space.xs)) }
    }
}

@Composable
private fun attachErrorText(e: MailError): String = when (e.code) {
    "mail.attach_size" -> stringResource(Res.string.compose_attach_err_size)
    "mail.attach_count" -> stringResource(Res.string.compose_attach_err_count)
    "mail.attach_blocked" -> stringResource(Res.string.compose_attach_err_blocked)
    "mail.attach_gate" -> stringResource(Res.string.compose_attach_err_gate)
    "mail.attach_empty" -> stringResource(Res.string.compose_attach_err_empty)
    "mail.attach_unreadable" -> stringResource(Res.string.compose_attach_err_unreadable)
    else -> stringResource(Res.string.compose_attach_err_generic, e.code)
}

@Composable
private fun errorText(e: MailError): String =
    if (e.code == "mail.no_recipient") stringResource(Res.string.compose_err_no_recipient) else stringResource(Res.string.compose_err_generic, e.code)

@Composable
private fun FromPicker(s: ComposeState, onPick: (io.github.enricof64.eri.mail.FromOption) -> Unit) {
    val colors = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Box(Modifier.fillMaxWidth().padding(top = Space.xs)) {
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(RoundedCornerShape(12.dp)).clickable { open = true }.padding(horizontal = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.compose_from), style = BrainType.label, color = colors.t3, modifier = Modifier.padding(end = Space.md))
            Text(s.from, style = BrainType.body, color = colors.t1, modifier = Modifier.weight(1f))
        }
        DropdownMenu(open, { open = false }) {
            s.fromOptions.forEach { o -> DropdownMenuItem({ Text(o.email + if (o.name.isNotBlank()) "  ·  " + o.name else "") }, onClick = { open = false; onPick(o) }) }
        }
    }
}

@Composable
private fun RecipientField(
    label: String, values: List<String>, text: String, onText: (String) -> Unit, onRemove: (String) -> Unit, onCommit: () -> Unit, s: ComposeState, bad: Boolean,
    onPick: (String) -> Unit,
) {
    val colors = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(top = Space.xs)) {
        if (values.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            values.forEach { a ->
                Row(Modifier.clip(RoundedCornerShape(16.dp)).background(colors.s3).padding(start = Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Text(a, style = BrainType.bodySmall, color = colors.t1)
                    IconButton(onClick = { onRemove(a) }) { Icon(Icons.Rounded.Close, stringResource(Res.string.action_dismiss) + " " + a, tint = colors.t2, modifier = Modifier.size(16.dp)) }
                }
            }
        }
        OutlinedTextField(
            text, onText, label = { Text(label) }, placeholder = { Text(stringResource(Res.string.compose_recipient_hint)) }, singleLine = true, isError = bad,
            supportingText = if (bad) ({ Text(stringResource(Res.string.compose_err_bad_address)) }) else null,
            modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Next),
            keyboardActions = KeyboardActions(onNext = { onCommit() }),
        )
        if (text.length >= 2) s.suggestions.forEach { c ->
            c.addresses.forEach { a ->
                Column(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable { onPick(a) }.padding(horizontal = Space.sm, vertical = Space.xs)) {
                    Text(c.display, style = BrainType.body, color = colors.t1, maxLines = 1)
                    Text(a, style = BrainType.meta, color = colors.t3, maxLines = 1)
                }
            }
        }
    }
}

/** The writing assistant, inside the composer: draft a reply (with a free instruction, presets and a tone), improve what was written. Never sends. */
@Composable
private fun AssistBar(session: MailSession, assist: io.github.enricof64.eri.mail.AssistController, s: ComposeState, defaultTone: AssistTone) {
    val colors = BrainTheme.colors
    val cc = session.compose
    val st by assist.state.collectAsState()
    var dialog by remember { mutableStateOf(false) }
    var sheet by remember { mutableStateOf(false) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val threadDraft = remember(s.cardId, s.threadId) { io.github.enricof64.eri.mail.ThreadDraftController(session.repo.backend, scope, s.mailbox, s.threadId) }
    var rewrite by remember { mutableStateOf(false) }
    var instruction by remember { mutableStateOf("") }
    var tone by remember(defaultTone) { mutableStateOf(defaultTone) }
    // an answer goes into the body once (editable), then the card below offers Undo and Try again
    LaunchedEffect(st) {
        val r = st as? AssistState.Result ?: return@LaunchedEffect
        cc.applyAssist(r.text, r.subject, replace = r.request.mode == AssistMode.REWRITE)
    }
    val answering = s.mode == ComposeMode.REPLY || s.mode == ComposeMode.REPLY_ALL
    fun draftRequest(instr: String) = AssistRequest(s.mailbox, when (s.mode) { ComposeMode.REPLY -> AssistMode.REPLY; ComposeMode.REPLY_ALL -> AssistMode.REPLY_ALL; else -> AssistMode.NEW }, s.messageId.takeIf { answering }, instr, tone)
    Column(Modifier.fillMaxWidth().padding(top = Space.sm).clip(RoundedCornerShape(16.dp)).background(colors.s2).padding(Space.sm)) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
            OutlinedButton(onClick = { if (answering && s.threadId.isNotBlank()) sheet = true else dialog = true }, modifier = Modifier.heightIn(min = 48.dp), enabled = st !is AssistState.Loading) {
                io.github.enricof64.eri.ui.components.EriOrb(size = 22.dp, animate = false); Text(stringResource(Res.string.assist_help_write), modifier = Modifier.padding(start = Space.xs))
            }
            if (s.ownText.isNotBlank()) Box {
                OutlinedButton(onClick = { rewrite = true }, modifier = Modifier.heightIn(min = 48.dp), enabled = st !is AssistState.Loading) { Text(stringResource(Res.string.assist_rewrite)) }
                DropdownMenu(rewrite, { rewrite = false }) {
                    RewriteKind.entries.forEach { k ->
                        DropdownMenuItem({ Text(stringResource(rewriteText(k))) }, onClick = {
                            rewrite = false
                            assist.run(AssistRequest(s.mailbox, AssistMode.REWRITE, null, k.instruction, tone, s.ownText))
                        })
                    }
                }
            }
        }
        when (val x = st) {
            is AssistState.Loading -> Row(Modifier.padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
            }
            is AssistState.Failed -> Column(Modifier.padding(top = Space.sm)) {
                Text(if (x.unavailable) stringResource(Res.string.assist_unavailable) else stringResource(Res.string.assist_failed, x.error.code), style = BrainType.bodySmall, color = colors.t1)
                Row { TextButton(onClick = assist::regenerate) { Text(stringResource(Res.string.thread_retry)) }; TextButton(onClick = assist::dismiss) { Text(stringResource(Res.string.assist_dismiss)) } }
            }
            is AssistState.Result, AssistState.Idle -> if (s.beforeAssist != null) Column(Modifier.padding(top = Space.sm)) {
                Text(stringResource(Res.string.assist_inserted), style = BrainType.meta, color = colors.t2)
                Row {
                    TextButton(onClick = { cc.undoAssist(); assist.dismiss() }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_undo)) }
                    TextButton(onClick = { cc.undoAssist(); assist.regenerate() }, enabled = x is AssistState.Result, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_regenerate)) }
                }
            }
        }
        Text(stringResource(Res.string.assist_note), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
    }
    // a reply is drafted by the thread route: the server reads the WHOLE conversation, not only the message answered
    if (sheet) ThreadDraftSheet(threadDraft, defaultTone, canReplyAll = false, onUse = { text, _ -> sheet = false; cc.applyAssist(text, null, replace = false) }, onClose = { sheet = false })
    if (dialog) AlertDialog(
        onDismissRequest = { dialog = false },
        title = { Text(stringResource(Res.string.assist_reply)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                OutlinedTextField(instruction, { instruction = it.take(400) }, placeholder = { Text(stringResource(Res.string.assist_instruction_hint)) }, minLines = 2, modifier = Modifier.fillMaxWidth())
                FlowRow(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                    AssistPreset.entries.forEach { p -> BrainChip(stringResource(presetLabel(p)), selected = instruction == p.instruction, onClick = { instruction = p.instruction }) }
                }
                Text(stringResource(Res.string.assist_tone), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                    AssistTone.entries.forEach { t -> BrainChip(stringResource(toneText(t)), selected = tone == t, onClick = { tone = t }) }
                }
            }
        },
        confirmButton = { Button(onClick = { dialog = false; assist.run(draftRequest(instruction)) }, enabled = answering || instruction.isNotBlank()) { Text(stringResource(Res.string.assist_generate)) } },
        dismissButton = { TextButton(onClick = { dialog = false }) { Text(stringResource(Res.string.action_dismiss)) } },
    )
}

internal fun toneText(t: AssistTone): StringResource = when (t) {
    AssistTone.FORMAL -> Res.string.tone_formal; AssistTone.NEUTRAL -> Res.string.tone_neutral; AssistTone.FRIENDLY -> Res.string.tone_friendly; AssistTone.SHORT -> Res.string.tone_short
}
internal fun presetLabel(p: AssistPreset): StringResource = when (p) {
    AssistPreset.ACCEPT -> Res.string.preset_accept; AssistPreset.DECLINE -> Res.string.preset_decline; AssistPreset.ASK_DETAILS -> Res.string.preset_details; AssistPreset.THANKS -> Res.string.preset_thanks
}
private fun rewriteText(k: RewriteKind): StringResource = when (k) {
    RewriteKind.FIX -> Res.string.rewrite_fix; RewriteKind.SHORTEN -> Res.string.rewrite_shorten; RewriteKind.FORMAL -> Res.string.rewrite_formal; RewriteKind.FRIENDLY -> Res.string.rewrite_friendly
}
