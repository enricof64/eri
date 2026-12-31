// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.AttachmentInfo
import io.github.enricof64.eri.mail.ComposeMode
import io.github.enricof64.eri.mail.InviteController
import io.github.enricof64.eri.mail.MailCodes
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.LangGuess
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.FinanceOrderSender
import io.github.enricof64.eri.mail.MessageTranslator
import io.github.enricof64.eri.mail.TranslateUi
import io.github.enricof64.eri.mail.SenderCards
import io.github.enricof64.eri.mail.SignalCards
import io.github.enricof64.eri.mail.ThreadMessage
import io.github.enricof64.eri.mail.UnsubscribeController
import io.github.enricof64.eri.mail.hasCalendarPart
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.stringResource

/** What one message's header can do. A null lambda means the server (or the mailbox's switches) does not offer it, and the menu leaves it out. */
internal class MessageActions(
    /** Reply / reply all / forward on this message: only where the mailbox can send. */
    val reply: ((ComposeMode, ThreadMessage) -> Unit)?,
    /** Star or un-star this one message: only where the mailbox takes writes. */
    val setStar: ((ThreadMessage, Boolean) -> Unit)?,
    /** This message and every later one become unread. */
    val unreadFromHere: ((ThreadMessage) -> Unit)?,
    /** Tell the server's mail filter this message is spam (only with the filter on). */
    val reportSpam: ((ThreadMessage) -> Unit)?,
    val copy: (String) -> Unit,
    /** Translates single messages (only when the server offers it); null leaves «Translate» and the bar out. */
    val translator: MessageTranslator? = null,
    /** The phone's language («it»), to tell when a message is written in another one; blank = no bar. */
    val phoneLang: String = "",
    /** «Send to the Finance agent» for single messages (only when the server offers it); null leaves the menu item out. */
    val finance: FinanceOrderSender? = null,
)

/** The letter in the round avatar: the first letter or digit of the name, else of the address. */
internal fun initialOf(display: String, addr: String): String =
    (display.ifBlank { addr }).firstOrNull { it.isLetterOrDigit() }?.uppercaseChar()?.toString() ?: "?"

/**
 * One message of the conversation: an avatar and the sender, the time, a star, a reply arrow and a menu (reply, reply all, forward, unread from
 * here, original, copy, spam, unsubscribe), then the body with its cards. Older messages are a line; a tap opens or closes one. [expandTick] moves
 * with the thread's «Expand all» / «Collapse older» button: every message follows [expandAll] (the newest stays open).
 */
@Composable
internal fun MessageCard(
    m: ThreadMessage, env: MailAppEnv, c: MailController, mailbox: String, newest: Boolean, onNeedBody: () -> Unit, senders: SenderCards, ownAddress: String,
    unsub: UnsubscribeController?, canSend: Boolean, invites: InviteController?, canAnswerInvite: Boolean, signals: SignalCards,
    acts: MessageActions, expandTick: Int, expandAll: Boolean, serverCodes: List<String>? = null,
) {
    val colors = BrainTheme.colors
    var open by rememberSaveable(m.id) { mutableStateOf(newest) }
    var formatted by rememberSaveable(m.id) { mutableStateOf(false) }
    var details by rememberSaveable(m.id) { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var original by remember { mutableStateOf(false) }
    var note by remember(m.id) { mutableStateOf<String?>(null) }
    LaunchedEffect(expandTick) {
        if (expandTick > 0) { open = expandAll || newest; if (open && m.text == null) onNeedBody() }
    }
    val tr = acts.translator
    val trState = if (tr != null) tr.state.collectAsState().value[m.id] else null
    val detected = remember(m.id, m.text, acts.phoneLang) { LangGuess.foreign(m.text, acts.phoneLang) }
    val foreign = if (tr != null && trState == null) detected else null
    val time = whenText(m.date, env.nowMs(), env.utcOffsetMinutes())
    val starred = "flagged" in m.flags
    val sender = m.from.display.ifBlank { stringResource(Res.string.unknown_sender) }
    val everyone = m.to + m.cc + m.bcc
    Column(Modifier.fillMaxWidth().clickable { open = !open; if (open && m.text == null) onNeedBody() }.padding(horizontal = Space.margin, vertical = Space.md)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(36.dp).clip(CircleShape).background(colors.s3), contentAlignment = Alignment.Center) {
                Text(initialOf(m.from.display, m.from.addr), style = BrainType.label, color = colors.t1)
            }
            Column(Modifier.weight(1f).padding(start = Space.sm)) {
                Text(sender, style = BrainType.cardTitle, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (!open) Text(m.snippet, style = BrainType.meta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                else if (m.to.isNotEmpty()) Text(stringResource(Res.string.thread_to, m.to.joinToString(", ")), style = BrainType.meta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (m.hasAtt) Icon(Icons.Rounded.AttachFile, stringResource(Res.string.attachment_label), tint = colors.t3, modifier = Modifier.size(14.dp))
            Text(time, style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(start = Space.xs))
            if (open) {
                if (acts.setStar != null) IconButton(onClick = { acts.setStar.invoke(m, !starred) }) {
                    Icon(if (starred) Icons.Rounded.Star else Icons.Rounded.StarBorder, stringResource(if (starred) Res.string.msg_unstar else Res.string.msg_star), tint = if (starred) colors.amber else colors.t2)
                }
                if (acts.reply != null) IconButton(onClick = { acts.reply.invoke(ComposeMode.REPLY, m) }) {
                    Icon(Icons.AutoMirrored.Rounded.Reply, stringResource(Res.string.msg_reply_one), tint = colors.t1)
                }
                Box {
                    IconButton(onClick = { menu = true }) { Icon(Icons.Rounded.MoreVert, stringResource(Res.string.msg_options), tint = colors.t1) }
                    DropdownMenu(menu, { menu = false }) {
                        if (acts.reply != null) {
                            DropdownMenuItem({ Text(stringResource(Res.string.action_reply)) }, onClick = { menu = false; acts.reply.invoke(ComposeMode.REPLY, m) })
                            if (everyone.size > 1) DropdownMenuItem({ Text(stringResource(Res.string.action_reply_all)) }, onClick = { menu = false; acts.reply.invoke(ComposeMode.REPLY_ALL, m) })
                            DropdownMenuItem({ Text(stringResource(Res.string.action_forward)) }, onClick = { menu = false; acts.reply.invoke(ComposeMode.FORWARD, m) })
                        }
                        if (acts.unreadFromHere != null) DropdownMenuItem({ Text(stringResource(Res.string.msg_mark_unread_here)) }, onClick = { menu = false; acts.unreadFromHere.invoke(m) })
                        DropdownMenuItem({ Text(stringResource(Res.string.msg_show_original)) }, onClick = { menu = false; original = true })
                        if (tr != null && !m.text.isNullOrBlank() && trState !is TranslateUi.Ready) DropdownMenuItem({ Text(stringResource(Res.string.msg_translate)) }, onClick = { menu = false; tr.translate(m.id) })
                        if (acts.finance != null) DropdownMenuItem({ Text(stringResource(Res.string.fin_send)) }, onClick = { menu = false; acts.finance.send(m.id) })
                        if (unsub != null && m.unsubscribe) DropdownMenuItem({ Text(stringResource(Res.string.msg_unsubscribe)) }, onClick = { menu = false; unsub.open(mailbox, m.id) })
                        if (!m.text.isNullOrBlank()) DropdownMenuItem({ Text(stringResource(Res.string.msg_copy_text)) }, onClick = { menu = false; acts.copy(m.text!!); note = "" })
                        if (acts.reportSpam != null) DropdownMenuItem({ Text(stringResource(Res.string.msg_report_spam)) }, onClick = { menu = false; acts.reportSpam.invoke(m) })
                    }
                }
            }
        }
        if (open) {
            if (everyone.isNotEmpty() || m.from.addr.isNotBlank()) TextButton(onClick = { details = !details }, modifier = Modifier.heightIn(min = 36.dp)) {
                Text(stringResource(if (details) Res.string.msg_details_hide else Res.string.msg_details_show), style = BrainType.meta, color = colors.t2)
            }
            if (details) Column(Modifier.padding(bottom = Space.xs)) {
                if (m.from.addr.isNotBlank()) Text(stringResource(Res.string.msg_from_line, m.from.addr), style = BrainType.meta, color = colors.t3)
                if (m.cc.isNotEmpty()) Text(stringResource(Res.string.msg_cc, m.cc.joinToString(", ")), style = BrainType.meta, color = colors.t3)
                if (m.bcc.isNotEmpty()) Text(stringResource(Res.string.msg_bcc, m.bcc.joinToString(", ")), style = BrainType.meta, color = colors.t3)
            }
            note?.let { n -> Text(if (n.isEmpty()) stringResource(Res.string.msg_copied) else stringResource(Res.string.msg_failed, n), style = BrainType.meta, color = if (n.isEmpty()) colors.aqua else colors.rose) }
            SignalsPanel(signals, mailbox, m.id)
            SenderCardLine(senders, m.from.addr, setOf(ownAddress))
            val htmlHost = env.htmlView
            val canFormat = m.hasHtml && htmlHost != null
            // dark theme: the formatted body is darkened by default; the switch shows the sender's original colours (and back)
            var lightBody by remember(m.id) { mutableStateOf(false) }
            val darkBody = MailDark.useDark(colors.isDark, lightBody)
            if (canFormat) Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { formatted = !formatted }) { Text(stringResource(if (formatted) Res.string.thread_show_text else Res.string.thread_show_formatted), color = colors.t2) }
                if (formatted && MailDark.canSwitch(colors.isDark)) TextButton(onClick = { lightBody = !lightBody }) {
                    Text(stringResource(if (lightBody) Res.string.thread_dark_body else Res.string.thread_original_body), color = colors.t2)
                }
            }
            if (foreign != null) TextButton(onClick = { tr!!.translate(m.id) }, modifier = Modifier.heightIn(min = 48.dp)) {
                Text(stringResource(Res.string.translate_bar, languageName(foreign), languageName(LangGuess.code(acts.phoneLang))), style = BrainType.meta, color = colors.aqua)
            }
            TranslateNotes(trState, onOriginal = { tr?.hide(m.id) })
            if (acts.finance != null) FinanceOrderLine(acts.finance, m.id)
            Box(Modifier.padding(top = Space.sm)) {
                if (trState is TranslateUi.Ready && !formatted) SelectionContainer { Text(trState.text, style = BrainType.body, color = colors.t1) }
                else if (formatted && htmlHost != null) {
                    val html by produceState<Result<String?>?>(null, m.id) { value = runCatching { c.backend.html(mailbox, m.id) } }
                    val r = html
                    when {
                        r == null -> CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        r.getOrNull() == null -> Text(stringResource(Res.string.thread_no_text), style = BrainType.bodySmall, color = colors.t3)
                        else -> Column {
                            // the host sizes itself to the content (capped, so a huge newsletter scrolls inside instead of exceeding the texture limit)
                            htmlHost(MailDark.apply(r.getOrNull()!!, darkBody), Modifier.fillMaxWidth().heightIn(min = 48.dp, max = HTML_MAX_HEIGHT))
                            Text(stringResource(Res.string.thread_blocked), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
                        }
                    }
                } else when {
                    m.text == null -> Text(stringResource(Res.string.thread_body_missing), style = BrainType.bodySmall, color = colors.t3)
                    m.text!!.isBlank() -> Text(stringResource(Res.string.thread_no_text), style = BrainType.bodySmall, color = colors.t3)
                    else -> SelectionContainer { Text(m.text!!, style = BrainType.body, color = colors.t1) }
                }
            }
            CodeChips(m.text, serverCodes?.let { if (newest) it else emptyList() }, acts.copy)
            if (invites != null && m.hasCalendarPart()) InviteCard(invites, mailbox, m.id, canAnswerInvite, env.utcOffsetMinutes())
            if (unsub != null && m.unsubscribe) UnsubscribePanel(unsub, mailbox, m.id, canSend)
            if (m.attachments.isNotEmpty()) {
                Text(stringResource(Res.string.thread_attachments), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.md))
                m.attachments.forEach { a -> AttachmentRow(a, env, c, mailbox, m.id) }
                FilingAction(c, mailbox, m.id)
            }
        }
    }
    if (original) OriginalSheet(c, mailbox, m.id) { original = false }
}

/** A one-time code («your code is 482913») from the server, or found on the phone when the server has not answered: a chip that copies it. Nothing else is done with it. */
@Composable
private fun CodeChips(text: String?, serverCodes: List<String>?, copy: (String) -> Unit) {
    // the server's answer (kind `code`) wins once there is one; until then the on-phone matcher is the fallback
    val codes = remember(text, serverCodes) { serverCodes ?: MailCodes.find(text) }
    if (codes.isEmpty()) return
    val colors = BrainTheme.colors
    Row(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
        codes.forEach { code ->
            OutlinedButton(onClick = { copy(code) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.code_copy, code), color = colors.t1) }
        }
    }
}

/** «Show original»: the headers the server keeps and the plain text, selectable. Read-only. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun OriginalSheet(c: MailController, mailbox: String, messageId: String, onClose: () -> Unit) {
    val colors = BrainTheme.colors
    val src by produceState<Result<io.github.enricof64.eri.mail.MessageSource?>?>(null, messageId) { value = runCatching { c.backend.messageSource(mailbox, messageId) } }
    ModalBottomSheet(onDismissRequest = onClose, containerColor = colors.s2) {
        Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin).padding(bottom = Space.lg).verticalScroll(rememberScrollState())) {
            Text(stringResource(Res.string.msg_original_title), style = BrainType.cardTitle, color = colors.t1)
            val r = src
            when {
                r == null -> Text(stringResource(Res.string.msg_original_loading), style = BrainType.meta, color = colors.t2, modifier = Modifier.padding(top = Space.sm))
                r.isFailure -> Text(stringResource(Res.string.msg_original_failed, (r.exceptionOrNull() as? MailError)?.code ?: "network"), style = BrainType.bodySmall, color = colors.rose, modifier = Modifier.padding(top = Space.sm))
                r.getOrNull() == null -> Text(stringResource(Res.string.msg_original_failed, "http_404"), style = BrainType.bodySmall, color = colors.rose, modifier = Modifier.padding(top = Space.sm))
                else -> SelectionContainer {
                    Column(Modifier.padding(top = Space.sm)) {
                        r.getOrNull()!!.headers.forEach { (k, v) ->
                            Text(k.replaceFirstChar { it.uppercaseChar() } + ": " + v, style = BrainType.meta, color = colors.t2)
                        }
                        Text(r.getOrNull()!!.text, style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.padding(top = Space.md))
                    }
                }
            }
            TextButton(onClick = onClose, modifier = Modifier.padding(top = Space.sm).heightIn(min = 48.dp)) { Text(stringResource(Res.string.action_close)) }
        }
    }
}

private const val THUMB_MAX_BYTES = 8L * 1024 * 1024

/** One received file: its name and size, a thumbnail when it is a picture, and Open / Share or save (the platform's own pickers). The bytes only ever come scanned from the server. */
@Composable
internal fun AttachmentRow(a: AttachmentInfo, env: MailAppEnv, c: MailController, mailbox: String, messageId: String) {
    val colors = BrainTheme.colors
    val files = env.files
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    fun go(share: Boolean) {
        busy = true; err = null
        scope.launch {
            try {
                val bytes = c.backend.attachment(mailbox, messageId, a.id)
                val ok = if (share) files!!.share(a.name, a.mime, bytes) else files!!.open(a.name, a.mime, bytes)
                if (!ok) err = "no_app"
            } catch (e: MailError) { err = e.code }
            busy = false
        }
    }
    val isPicture = a.mime.startsWith("image/") && a.mime != "image/svg+xml" && a.size in 1..THUMB_MAX_BYTES
    val thumb by produceState<ImageBitmap?>(null, a.id, messageId) {
        if (!isPicture) return@produceState
        value = try {
            val bytes = c.backend.attachmentPreview(mailbox, messageId, a.id)
            if (bytes == null) null else withContext(Dispatchers.Default) { bytes.decodeToImageBitmap() }
        } catch (e: Exception) { if (e is kotlinx.coroutines.CancellationException) throw e; null }
    }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        thumb?.let { bmp ->
            Image(bmp, stringResource(Res.string.attachment_preview_of, a.name), contentScale = ContentScale.Fit,
                modifier = Modifier.padding(bottom = Space.xs).heightIn(max = 180.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(io.github.enricof64.eri.ui.theme.Radii.iconTile)).clickable(enabled = files != null && !busy) { go(false) })
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(a.name.ifBlank { stringResource(Res.string.attachment_label) }, style = BrainType.bodySmall, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (a.size > 0) Text(sizeText(a.size), style = BrainType.meta, color = colors.t3)
            }
            if (files != null) {
                if (busy) CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                else {
                    OutlinedButton(onClick = { go(false) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.attachment_open)) }
                    TextButton(onClick = { go(true) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.attachment_share), color = colors.t2) }
                }
            }
        }
        err?.let { Text(stringResource(Res.string.attachment_failed, it), style = BrainType.meta, color = colors.rose) }
    }
}

internal fun sizeText(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> "${bytes / 1024} KB"
    else -> "${bytes * 10 / (1024 * 1024) / 10}.${bytes * 10 / (1024 * 1024) % 10} MB"
}

/** What the translation of one message says: working, done (with «Show original» and any figure the original does not contain), or why it did not happen. */
@Composable
private fun TranslateNotes(st: TranslateUi?, onOriginal: () -> Unit) {
    val colors = BrainTheme.colors
    when (st) {
        null, TranslateUi.Idle -> Unit
        TranslateUi.Loading -> Row(verticalAlignment = Alignment.CenterVertically) {
            CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(16.dp))
            Text(stringResource(Res.string.translate_working), style = BrainType.meta, color = colors.t2, modifier = Modifier.padding(start = Space.xs))
        }
        is TranslateUi.Ready -> Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.translate_shown, languageName(st.sourceLang)), style = BrainType.meta, color = colors.t3, modifier = Modifier.weight(1f))
                TextButton(onClick = onOriginal, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.translate_original), color = colors.t2) }
            }
            if (st.cut) Text(stringResource(Res.string.translate_cut), style = BrainType.meta, color = colors.amber)
            if (st.warnings.isNotEmpty()) Text(stringResource(Res.string.translate_check, st.warnings.joinToString(", ") { it.removePrefix("unverified:") }), style = BrainType.meta, color = colors.amber)
        }
        is TranslateUi.Skipped -> Text(stringResource(if (st.reason == "same_language") Res.string.translate_same else Res.string.translate_off), style = BrainType.meta, color = colors.t3)
        is TranslateUi.Failed -> Text(stringResource(Res.string.translate_failed, st.code), style = BrainType.meta, color = colors.rose)
    }
}

/** The tallest a formatted body grows before it scrolls inside itself. */
private val HTML_MAX_HEIGHT = 6000.dp
