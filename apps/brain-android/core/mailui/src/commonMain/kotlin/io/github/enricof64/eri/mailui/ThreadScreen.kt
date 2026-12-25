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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.MarkEmailUnread
import androidx.compose.material.icons.rounded.Snooze
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.ThreadMessage
import io.github.enricof64.eri.mail.ThreadState
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** One conversation: its messages, the newest open, older ones collapsed to a line; archive, star, unread and snooze on top. */
@Composable
internal fun ThreadScreen(env: MailAppEnv, t: ThreadState, inbox: InboxState, c: MailController) {
    val colors = BrainTheme.colors
    val item = inbox.items.firstOrNull { it.key == t.item.key } ?: t.item
    val writable = inbox.canWrite(item.mailbox.id)
    var snooze by remember { mutableStateOf(false) }
    val noSubject = stringResource(Res.string.no_subject)
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = Space.xs, end = Space.xs, top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = c::close) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.action_back), tint = colors.t1) }
            Column(Modifier.weight(1f)) {
                Text(MailText.clean(item.subject).ifBlank { noSubject }, style = BrainType.cardTitle, color = colors.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(item.mailbox.label.ifBlank { item.mailbox.address }, style = BrainType.meta, color = colors.t3)
            }
            if (writable) {
                IconButton(onClick = { c.act(item, MailOp.ARCHIVE); c.close() }) { Icon(Icons.Rounded.Archive, stringResource(Res.string.action_archive), tint = colors.t1) }
                IconButton(onClick = { c.act(item, if (item.starred) MailOp.UNSTAR else MailOp.STAR) }) {
                    Icon(if (item.starred) Icons.Rounded.Star else Icons.Rounded.StarBorder, stringResource(if (item.starred) Res.string.action_unstar else Res.string.action_star), tint = if (item.starred) colors.amber else colors.t1)
                }
                IconButton(onClick = { c.act(item, MailOp.UNREAD); c.close() }) { Icon(Icons.Rounded.MarkEmailUnread, stringResource(Res.string.action_mark_unread), tint = colors.t1) }
            }
            IconButton(onClick = { snooze = true }) { Icon(Icons.Rounded.Snooze, stringResource(Res.string.action_snooze), tint = colors.t1) }
        }
        if (!writable) Banner(stringResource(Res.string.no_write_hint), colors.amber)
        if (t.offline) Banner(stringResource(Res.string.thread_offline), colors.amber)
        when {
            t.messages.isEmpty() && t.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
            }
            else -> LazyColumn(Modifier.fillMaxSize()) {
                itemsIndexed(t.messages, key = { _, m -> m.id }) { i, m ->
                    MessageCard(m, env, newest = i == t.messages.lastIndex, onNeedBody = { c.loadBody(m.id) })
                    HorizontalDivider(color = colors.line)
                }
            }
        }
    }
    if (snooze) SnoozeDialog(onPick = { c.snooze(item, it); snooze = false; c.close() }, onDismiss = { snooze = false })
}

@Composable
private fun MessageCard(m: ThreadMessage, env: MailAppEnv, newest: Boolean, onNeedBody: () -> Unit) {
    val colors = BrainTheme.colors
    var open by rememberSaveable(m.id) { mutableStateOf(newest) }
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
            if (m.to.isNotEmpty()) Text(stringResource(Res.string.thread_to, m.to.joinToString(", ")), style = BrainType.meta, color = colors.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Box(Modifier.padding(top = Space.sm)) {
                when {
                    m.text == null -> Text(stringResource(Res.string.thread_body_missing), style = BrainType.bodySmall, color = colors.t3)
                    m.text!!.isBlank() -> Text(stringResource(Res.string.thread_no_text), style = BrainType.bodySmall, color = colors.t3)
                    else -> SelectionContainer { Text(m.text!!, style = BrainType.body, color = colors.t1) }
                }
            }
            if (m.attachments.isNotEmpty()) {
                Text(stringResource(Res.string.thread_attachments), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.md))
                m.attachments.forEach { a -> Text(a.name + if (a.size > 0) "  ·  " + sizeText(a.size) else "", style = BrainType.meta, color = colors.t1) }
                Text(stringResource(Res.string.thread_attachment_note), style = BrainType.meta, color = colors.t3)
            }
        }
    }
}

internal fun sizeText(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> "${bytes / 1024} KB"
    else -> "${bytes * 10 / (1024 * 1024) / 10}.${bytes * 10 / (1024 * 1024) % 10} MB"
}
