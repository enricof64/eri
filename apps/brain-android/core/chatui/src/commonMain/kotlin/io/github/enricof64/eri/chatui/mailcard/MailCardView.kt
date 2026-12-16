// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.mailcard

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.clickable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import org.jetbrains.compose.resources.decodeToImageBitmap
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Image as ImageIcon
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Warning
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
    var preview by remember { mutableStateOf<MailAttachment?>(null) }
    fun bump() { rev++ }
    fun act(block: suspend () -> Unit) { scope.launch { block(); bump() } }
    fun recheck() { scope.launch { controller.recheck(); bump() } }
    /**
     * Send (or save to drafts). An address typed in To or Cc but never confirmed as a chip is added first, or the send
     * stops with a message: it was silently dropped before (SPEC §865).
     */
    fun trySend(mode: String) {
        val r = state.flushPending(addTo, addCc)
        if (!r.ok) {
            state.error = if (r.over) strings.tooManyRecipients else strings.pendingAddress(r.bad.joinToString(" "))
            bump(); return
        }
        val hadTyped = addTo.isNotBlank() || addCc.isNotBlank()
        addTo = ""; addCc = ""
        if (hadTyped) recheck()
        act { controller.send(mode) }
    }

    // the window: tick the countdown, poll the server until it decides
    LaunchedEffect(state.polling) {
        while (state.polling) {
            clock = nowMs(); delay(1000)
            controller.refresh(); bump()
        }
    }

    val editable = state.editable
    val stateColor = when (state.phase) {
        MailCardPhase.SENT -> MaterialTheme.colorScheme.tertiary
        MailCardPhase.FAILED, MailCardPhase.UNKNOWN -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.primary
    }
    Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, tonalElevation = 1.dp,
        border = androidx.compose.foundation.BorderStroke(1.dp, if (state.phase == MailCardPhase.DRAFT) MaterialTheme.colorScheme.outlineVariant else stateColor)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Text(strings.title.uppercase(), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                Surface(shape = RoundedCornerShape(50), color = androidx.compose.ui.graphics.Color.Transparent,
                    border = androidx.compose.foundation.BorderStroke(1.dp, stateColor)) {
                    Text(strings.stateLabel(state.phase), Modifier.padding(horizontal = 10.dp, vertical = 2.dp),
                        style = MaterialTheme.typography.labelMedium, color = stateColor)
                }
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

            if (state.attachments.isNotEmpty()) {
                AttachmentsSection(controller, strings, editable, onOpen = { preview = it }, onChange = { bump() })
            }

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
                MailCardPhase.DISPATCHING -> Column {
                    Text(strings.dispatching, style = MaterialTheme.typography.titleSmall)
                    Text(strings.dispatchingNote, style = MaterialTheme.typography.bodySmall)
                }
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
                // a recipient typed in To but not yet confirmed counts: Send confirms it
                val canTry = problem == null || (problem == MailProblem.RECIPIENT && addTo.isNotBlank())
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    Button({ trySend("now") }, enabled = canTry) {
                        Icon(Icons.AutoMirrored.Rounded.Send, null); Text(" " + strings.send)
                    }
                    IconButton({ menu = true }, enabled = canTry) { Icon(Icons.Rounded.ExpandMore, strings.sendMenu) }
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem(text = { Text(strings.sendNow) }, onClick = { menu = false; trySend("now") })
                        DropdownMenuItem(text = { Text(strings.saveDraft) }, onClick = { menu = false; trySend("draft") })
                    }
                }
                if (problem != null && !canTry) Text(strings.problem(problem), style = MaterialTheme.typography.bodySmall,
                    color = if (problem == MailProblem.ATTACH_SIZE || problem == MailProblem.ATTACH_COUNT || problem == MailProblem.ATTACH_GONE) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            }
        }
    }
    preview?.let { f -> AttachmentPreview(f, controller, strings) { preview = null } }
}

/** The attached files (SPEC §865): thumbnail, name, size, source, a warning line, remove / put back, tap to open. */
@Composable
private fun AttachmentsSection(
    controller: MailCardController, strings: MailCardStrings, editable: Boolean,
    onOpen: (MailAttachment) -> Unit, onChange: () -> Unit,
) {
    val state = controller.state
    val files = if (editable) state.attachments else state.attached
    val over = state.attachOver != MailAttachOver.NONE
    Surface(Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.medium, tonalElevation = 2.dp,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Icon(Icons.Rounded.AttachFile, null, Modifier.size(18.dp))
                    Text("${strings.attachTitle} · ${strings.attachCount(state.attachCount)}", style = MaterialTheme.typography.titleSmall)
                }
                if (state.attachCount > 0) Text("${humanSize(state.attachTotal)} / ${humanSize(state.attachLimits.totalBytes)}",
                    style = MaterialTheme.typography.labelSmall, color = if (over) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
            }
            files.forEach { f ->
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    AttachmentThumb(f, controller, Modifier.clickable { onOpen(f) }, strings)
                    Column(Modifier.weight(1f)) {
                        Text(f.name, style = MaterialTheme.typography.bodyMedium,
                            textDecoration = if (f.include) null else androidx.compose.ui.text.style.TextDecoration.LineThrough)
                        Text(humanSize(f.size) + " · " + strings.attachSource(f.source) + (if (f.include) "" else " · " + strings.attachRemoved),
                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (f.problem.isNotEmpty()) Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            Icon(Icons.Rounded.Warning, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.error)
                            Text(strings.attachProblem(f.problem), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
                        }
                    }
                    if (editable) {
                        if (f.include) IconButton({ state.setAttachment(f.i, false); onChange() }) { Icon(Icons.Rounded.Close, strings.attachRemove(f.name)) }
                        else TextButton({ state.setAttachment(f.i, true); onChange() }) { Text(strings.attachPutBack) }
                    }
                }
            }
            if (over) Text(strings.problem(if (state.attachOver == MailAttachOver.COUNT) MailProblem.ATTACH_COUNT else MailProblem.ATTACH_SIZE),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        }
    }
}

/** A 52 dp thumbnail: the server's image when it has one (`thumb`), else the icon of the kind of file. */
@Composable
private fun AttachmentThumb(f: MailAttachment, controller: MailCardController, modifier: Modifier, strings: MailCardStrings) {
    var bmp by remember(f.i) { mutableStateOf<ImageBitmap?>(null) }
    val wants = f.kind != "other" || f.source == "nextcloud" || f.source == "paperless"
    LaunchedEffect(f.i) {
        if (wants) bmp = controller.image(f.i, "thumb")?.let { b -> runCatching { b.decodeToImageBitmap() }.getOrNull() }
    }
    Surface(modifier.size(52.dp).clip(RoundedCornerShape(8.dp)), color = MaterialTheme.colorScheme.surfaceVariant) {
        val img = bmp
        if (img != null) Image(img, strings.attachOpen(f.name), Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Box(Modifier.fillMaxSize(), contentAlignment = androidx.compose.ui.Alignment.Center) {
            Icon(when (f.kind) { "image" -> Icons.Rounded.ImageIcon; "pdf" -> Icons.Rounded.PictureAsPdf; else -> Icons.Rounded.Description },
                strings.attachOpen(f.name), Modifier.size(24.dp))
        }
    }
}

/**
 * Full screen: the server's raster of the file (an image, or the first page of a PDF its source can render), or the plain
 * message that there is none. A PDF is fetched whole and drawn by the platform ([io.github.enricof64.eri.chatui.sources.LocalPdfPlatform]).
 */
@Composable
private fun AttachmentPreview(f: MailAttachment, controller: MailCardController, strings: MailCardStrings, onClose: () -> Unit) {
    val pdfPlatform = io.github.enricof64.eri.chatui.sources.LocalPdfPlatform.current
    // a PDF is drawn in the app from its bytes (the server has no raster of a chat or mail PDF); without a drawer it stays «no preview»
    val asPdf = pdfPlatform != null && f.kind == "pdf"
    var bmp by remember(f.i) { mutableStateOf<ImageBitmap?>(null) }
    var pdf by remember(f.i) { mutableStateOf<ByteArray?>(null) }
    var done by remember(f.i) { mutableStateOf(false) }
    LaunchedEffect(f.i) {
        if (asPdf) pdf = controller.pdf(f.i)
        else bmp = controller.image(f.i, "page")?.let { b -> runCatching { b.decodeToImageBitmap() }.getOrNull() }
        done = true
    }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        val bytes = pdf
        if (asPdf && bytes != null && pdfPlatform != null) {
            io.github.enricof64.eri.chatui.sources.PdfPageScreen(
                io.github.enricof64.eri.chat.conversation.PdfView(f.name, null, loading = false, bytes = bytes), pdfPlatform, onClose)
            return@Dialog
        }
        Surface(Modifier.fillMaxSize(), color = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.92f)) {
            Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Text(f.name, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, color = androidx.compose.ui.graphics.Color.White)
                    TextButton(onClose) { Text(strings.attachClose, color = androidx.compose.ui.graphics.Color.White) }
                }
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = androidx.compose.ui.Alignment.Center) {
                    val img = bmp
                    when {
                        img != null -> Image(img, f.name, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                        done -> Text(strings.attachNoPreview, color = androidx.compose.ui.graphics.Color.White)
                        else -> Text("…", color = androidx.compose.ui.graphics.Color.White)
                    }
                }
            }
        }
    }
}

/** 1536 -> "1.5 KB". */
internal fun humanSize(n: Long): String {
    if (n < 1024) return "$n B"
    var x = n / 1024.0
    val units = listOf("KB", "MB", "GB")
    var i = 0
    while (x >= 1024 && i < units.size - 1) { x /= 1024; i++ }
    val whole = x >= 10
    val v = if (whole) x.toLong().toString() else ((x * 10).toLong() / 10.0).toString()
    return "$v ${units[i]}"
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
