// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Forward
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.material.icons.automirrored.rounded.ReplyAll
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.AssistMode
import io.github.enricof64.eri.mail.AssistRequest
import io.github.enricof64.eri.mail.AssistController
import io.github.enricof64.eri.mail.AssistState
import io.github.enricof64.eri.mail.ComposeMode
import io.github.enricof64.eri.mail.FilterAction
import io.github.enricof64.eri.mail.FilterLabels
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.InviteController
import io.github.enricof64.eri.mail.hasCalendarPart
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.SenderCards
import io.github.enricof64.eri.mail.ThreadMessage
import io.github.enricof64.eri.mail.ThreadState
import io.github.enricof64.eri.mail.UnsubscribeController
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * One conversation: its messages (the newest open, older ones collapsed to a line), the actions on top, and a bottom bar with Reply, Reply all
 * and Forward where the mailbox can send. HTML is only drawn from the server's sanitised copy, with no network; the plain text is the default.
 */
@Composable
internal fun ThreadScreen(
    env: MailAppEnv, session: MailSession, t: ThreadState, inbox: InboxState, c: MailController,
    startCompose: (String, ComposeMode, String?) -> Unit, embedded: Boolean = false,
) {
    val colors = BrainTheme.colors
    val item = inbox.items.firstOrNull { it.key == t.item.key } ?: t.item
    val box = inbox.accounts.firstOrNull { it.id == item.mailbox.id }
    val writable = inbox.canWrite(item.mailbox.id)
    val canSend = box?.canSend == true
    var snooze by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val noSubject = stringResource(Res.string.no_subject)
    val last = t.messages.lastOrNull()
    val filterDone = stringResource(Res.string.fb_done)
    var filterNote by remember(item.key) { mutableStateOf<String?>(null) }
    val assist = remember(item.key) { AssistController(c.backend, scope) }
    val invites = remember(item.key) { InviteController(c.backend, scope) }
    val unsub = remember(item.key) { UnsubscribeController(c.backend, scope) }
    val senders = remember(item.key) { SenderCards(c.backend, scope) { inbox.features.contacts } }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = Space.xs, end = Space.xs, top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = c::close) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.action_back), tint = colors.t1) }
            Column(Modifier.weight(1f)) {
                Text(MailText.clean(item.subject).ifBlank { noSubject }, style = BrainType.cardTitle, color = colors.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(item.mailbox.label.ifBlank { item.mailbox.address }, style = BrainType.meta, color = colors.t3)
            }
            if (writable) {
                IconButton(onClick = { c.act(item, MailOp.ARCHIVE); c.close() }) { Icon(Icons.Rounded.Archive, stringResource(Res.string.action_archive), tint = colors.t1) }
                IconButton(onClick = { c.act(item, MailOp.TRASH); c.close() }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.action_trash), tint = colors.t1) }
                IconButton(onClick = { c.act(item, if (item.starred) MailOp.UNSTAR else MailOp.STAR) }) {
                    Icon(if (item.starred) Icons.Rounded.Star else Icons.Rounded.StarBorder, stringResource(if (item.starred) Res.string.action_unstar else Res.string.action_star), tint = if (item.starred) colors.amber else colors.t1)
                }
            }
            Box {
                IconButton(onClick = { menu = true }) { Icon(Icons.Rounded.MoreVert, stringResource(Res.string.action_more), tint = colors.t1) }
                DropdownMenu(menu, { menu = false }) {
                    if (writable) DropdownMenuItem({ Text(stringResource(Res.string.action_mark_unread)) }, onClick = { menu = false; c.act(item, MailOp.UNREAD); c.close() })
                    DropdownMenuItem({ Text(stringResource(Res.string.action_snooze)) }, onClick = { menu = false; snooze = true })
                    if (writable) DropdownMenuItem({ Text(stringResource(Res.string.folder_spam)) }, onClick = { menu = false; c.act(item, MailOp.SPAM); c.close() })
                    if (inbox.features.mailFilter && last != null) FilterAction.entries.forEach { a ->
                        DropdownMenuItem({ Text(stringResource(feedbackText(a))) }, onClick = {
                            menu = false
                            scope.launch { filterNote = try { c.backend.filterFeedback(item.mailbox.id, last.id, a); "" } catch (e: MailError) { e.code } }
                        })
                    }
                }
            }
        }
        if (!writable && !embedded) Banner(stringResource(Res.string.no_write_hint), colors.amber)
        if (t.offline) Banner(stringResource(Res.string.thread_offline), colors.amber)
        filterNote?.let { Banner(if (it.isEmpty()) filterDone else stringResource(Res.string.fb_failed, it), if (it.isEmpty()) colors.aqua else colors.rose, actionLabel = stringResource(Res.string.action_dismiss), onAction = { filterNote = null }) }
        if (inbox.features.mailFilter) Box(Modifier.padding(horizontal = Space.margin)) { FilterChips(FilterLabels.of(item)) }
        t.error?.let { e -> if (t.messages.isEmpty()) Banner(stringResource(Res.string.thread_error, e.code), colors.rose, actionLabel = stringResource(Res.string.thread_retry), onAction = { c.open(item) }) }
        when {
            t.messages.isEmpty() && t.loading -> Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
            }
            else -> LazyColumn(Modifier.weight(1f).fillMaxWidth()) {
                if (inbox.features.assistDraft && box?.isAgent != true && t.messages.size >= 3 && last != null) item("summary") {
                    SummaryCard(assist, box?.id ?: item.mailbox.id, last.id)
                }
                itemsIndexed(t.messages, key = { _, m -> m.id }) { i, m ->
                    MessageCard(m, env, c, item.mailbox.id, newest = i == t.messages.lastIndex, onNeedBody = { c.loadBody(m.id) }, senders = senders, ownAddress = box?.address.orEmpty(), unsub = unsub.takeIf { inbox.features.unsubscribe && box?.isAgent != true }, canSend = canSend, invites = invites.takeIf { inbox.features.invites }, canAnswerInvite = inbox.features.inviteAnswers && canSend && box?.isAgent != true)
                    HorizontalDivider(color = colors.line)
                }
            }
        }
        if (canSend && last != null) Row(Modifier.fillMaxWidth().background(colors.s2).padding(horizontal = Space.sm, vertical = Space.xs), horizontalArrangement = Arrangement.SpaceEvenly) {
            ActionButton(Icons.AutoMirrored.Rounded.Reply, Res.string.action_reply) { startCompose(item.mailbox.id, ComposeMode.REPLY, last.id) }
            if (t.messages.any { it.to.size + it.cc.size > 1 }) ActionButton(Icons.AutoMirrored.Rounded.ReplyAll, Res.string.action_reply_all) { startCompose(item.mailbox.id, ComposeMode.REPLY_ALL, last.id) }
            ActionButton(Icons.AutoMirrored.Rounded.Forward, Res.string.action_forward) { startCompose(item.mailbox.id, ComposeMode.FORWARD, last.id) }
        } else if (!canSend && box?.isAgent != true && last != null && !embedded) Text(stringResource(Res.string.cannot_send_hint), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(Space.margin))
    }
    if (snooze) SnoozeDialog(onPick = { c.snooze(item, it); snooze = false; c.close() }, onDismiss = { snooze = false })
}

private fun feedbackText(a: FilterAction) = when (a) {
    FilterAction.NOT_SPAM -> Res.string.fb_not_spam; FilterAction.SPAM -> Res.string.fb_spam; FilterAction.ALWAYS_NOTIFY -> Res.string.fb_always_notify
    FilterAction.NEVER_NOTIFY -> Res.string.fb_never_notify; FilterAction.BLOCK_SENDER -> Res.string.fb_block
}

@Composable
private fun ActionButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: org.jetbrains.compose.resources.StringResource, onClick: () -> Unit) {
    TextButton(onClick = onClick, modifier = Modifier.height(52.dp)) {
        Icon(icon, null, tint = BrainTheme.colors.t1, modifier = Modifier.size(22.dp))
        Text(stringResource(label), style = BrainType.label, color = BrainTheme.colors.t1, modifier = Modifier.padding(start = Space.xs))
    }
}

/** «Summarise this thread» at the top of a long conversation: the server's model reads it, the answer is a card the person can hide. */
@Composable
private fun SummaryCard(assist: AssistController, accountId: String, messageId: String) {
    val colors = BrainTheme.colors
    val s by assist.state.collectAsState()
    Column(Modifier.fillMaxWidth().padding(Space.margin).clip(RoundedCornerShape(16.dp)).background(colors.s2).padding(Space.md)) {
        when (val st = s) {
            AssistState.Idle -> {
                TextButton(onClick = { assist.run(AssistRequest(accountId, AssistMode.SUMMARIZE, messageId)) }) { Text(stringResource(Res.string.assist_summarize), color = colors.t1) }
            }
            is AssistState.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
            }
            is AssistState.Result -> {
                Text(stringResource(Res.string.assist_summary_title), style = BrainType.label, color = colors.t2)
                SelectionContainer { Text(st.text, style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.padding(top = Space.xs)) }
                Row { TextButton(onClick = assist::regenerate) { Text(stringResource(Res.string.assist_regenerate)) }; TextButton(onClick = assist::dismiss) { Text(stringResource(Res.string.assist_dismiss)) } }
            }
            is AssistState.Failed -> {
                Text(if (st.unavailable) stringResource(Res.string.assist_unavailable) else stringResource(Res.string.assist_failed, st.error.code), style = BrainType.bodySmall, color = colors.t1)
                Row { TextButton(onClick = assist::regenerate) { Text(stringResource(Res.string.thread_retry)) }; TextButton(onClick = assist::dismiss) { Text(stringResource(Res.string.assist_dismiss)) } }
            }
        }
    }
}

@Composable
private fun MessageCard(m: ThreadMessage, env: MailAppEnv, c: MailController, mailbox: String, newest: Boolean, onNeedBody: () -> Unit, senders: SenderCards, ownAddress: String, unsub: UnsubscribeController?, canSend: Boolean, invites: InviteController?, canAnswerInvite: Boolean) {
    val colors = BrainTheme.colors
    var open by rememberSaveable(m.id) { mutableStateOf(newest) }
    var formatted by rememberSaveable(m.id) { mutableStateOf(false) }
    val time = whenText(m.date, env.nowMs(), env.utcOffsetMinutes())
    Column(Modifier.fillMaxWidth().clickable { open = !open; if (open && m.text == null) onNeedBody() }.padding(horizontal = Space.margin, vertical = Space.md)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(m.from.display.ifBlank { stringResource(Res.string.unknown_sender) }, style = BrainType.cardTitle, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (m.hasAtt) Icon(Icons.Rounded.AttachFile, stringResource(Res.string.attachment_label), tint = colors.t3, modifier = Modifier.size(14.dp))
            Text(time, style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(start = Space.xs))
        }
        if (!open) {
            Text(m.snippet, style = BrainType.meta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        } else {
            SenderCardLine(senders, m.from.addr, setOf(ownAddress))
            if (m.to.isNotEmpty()) Text(stringResource(Res.string.thread_to, m.to.joinToString(", ")), style = BrainType.meta, color = colors.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val htmlHost = env.htmlView
            val canFormat = m.hasHtml && htmlHost != null
            if (canFormat) Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { formatted = !formatted }) { Text(stringResource(if (formatted) Res.string.thread_show_text else Res.string.thread_show_formatted), color = colors.t2) }
            }
            Box(Modifier.padding(top = Space.sm)) {
                if (formatted && htmlHost != null) {
                    val html by produceState<Result<String?>?>(null, m.id) { value = runCatching { c.backend.html(mailbox, m.id) } }
                    val r = html
                    when {
                        r == null -> CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        r.getOrNull() == null -> Text(stringResource(Res.string.thread_no_text), style = BrainType.bodySmall, color = colors.t3)
                        else -> Column {
                            htmlHost(r.getOrNull()!!, Modifier.fillMaxWidth().height(480.dp))
                            Text(stringResource(Res.string.thread_blocked), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
                        }
                    }
                } else when {
                    m.text == null -> Text(stringResource(Res.string.thread_body_missing), style = BrainType.bodySmall, color = colors.t3)
                    m.text!!.isBlank() -> Text(stringResource(Res.string.thread_no_text), style = BrainType.bodySmall, color = colors.t3)
                    else -> SelectionContainer { Text(m.text!!, style = BrainType.body, color = colors.t1) }
                }
            }
            if (invites != null && m.hasCalendarPart()) InviteCard(invites, mailbox, m.id, canAnswerInvite, env.utcOffsetMinutes())
            if (unsub != null && m.unsubscribe) UnsubscribePanel(unsub, mailbox, m.id, canSend)
            if (m.attachments.isNotEmpty()) {
                Text(stringResource(Res.string.thread_attachments), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.md))
                m.attachments.forEach { a -> AttachmentRow(a, env, c, mailbox, m.id) }
            }
        }
    }
}

@Composable
private fun AttachmentRow(a: io.github.enricof64.eri.mail.AttachmentInfo, env: MailAppEnv, c: MailController, mailbox: String, messageId: String) {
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
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(a.name.ifBlank { stringResource(Res.string.attachment_label) }, style = BrainType.bodySmall, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (a.size > 0) Text(sizeText(a.size), style = BrainType.meta, color = colors.t3)
            }
            if (files != null) {
                if (busy) CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                else {
                    OutlinedButton(onClick = { go(false) }, modifier = Modifier.height(44.dp)) { Text(stringResource(Res.string.attachment_open)) }
                    TextButton(onClick = { go(true) }, modifier = Modifier.height(44.dp)) { Text(stringResource(Res.string.attachment_share), color = colors.t2) }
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
