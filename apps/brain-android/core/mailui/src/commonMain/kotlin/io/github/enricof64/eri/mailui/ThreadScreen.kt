// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.components.asHeading
import io.github.enricof64.eri.ui.components.BrainTopBarFrame
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Forward
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.material.icons.automirrored.rounded.ReplyAll
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.MarkEmailRead
import androidx.compose.material.icons.rounded.MarkEmailUnread
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ComposeMode
import io.github.enricof64.eri.mail.FilterAction
import io.github.enricof64.eri.mail.FilterLabels
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.InviteController
import io.github.enricof64.eri.mail.hasCalendarPart
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.MailboxFlag
import io.github.enricof64.eri.mail.AssistController
import io.github.enricof64.eri.mail.AgentAuditCards
import io.github.enricof64.eri.mail.ThreadDraftController
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.SenderCards
import io.github.enricof64.eri.mail.SignalCards
import io.github.enricof64.eri.mail.ThreadMessage
import io.github.enricof64.eri.mail.ThreadAiController
import io.github.enricof64.eri.mail.ExtractController
import io.github.enricof64.eri.mail.codesOf
import io.github.enricof64.eri.mail.ThreadState
import io.github.enricof64.eri.mail.UnsubscribeController
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.EriOrb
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
    val askLabel = stringResource(Res.string.thread_ai_open)
    val last = t.messages.lastOrNull()
    val filterDone = stringResource(Res.string.fb_done)
    var filterNote by remember(item.key) { mutableStateOf<String?>(null) }
    val threadAi = remember(item.key) { ThreadAiController(c.backend, scope, item.mailbox.id, item.threadId.ifBlank { item.cid }) }
    val tid = item.threadId.ifBlank { item.cid }
    val ask = remember(item.key) { AssistController(c.backend, scope) }
    val dialogue = remember(item.key, inbox.features.aiAsk) { if (inbox.features.aiAsk) io.github.enricof64.eri.mail.ThreadAskController(c.backend, scope, item.mailbox.id, tid) else null }
    val draft = remember(item.key) { ThreadDraftController(c.backend, scope, item.mailbox.id, tid) }
    var askOpen by remember(item.key) { mutableStateOf(false) }
    var draftOpen by remember(item.key) { mutableStateOf(false) }
    val aiOn = inbox.features.assistDraft && box?.isAgent != true && last != null
    val invites = remember(item.key) { InviteController(c.backend, scope) }
    val unsub = remember(item.key) { UnsubscribeController(c.backend, scope) }
    val senders = remember(item.key) { SenderCards(c.backend, scope) { inbox.features.contacts } }
    val signals = remember(item.key) { SignalCards(c.backend, scope) { inbox.features.signals } }
    val extract = remember(item.key, inbox.features.aiExtract) { if (inbox.features.aiExtract && box?.isAgent != true) ExtractController(c.backend, scope, item.mailbox.id, tid) else null }
    val extractUi = extract?.state?.collectAsState()?.value
    val serverCodes = extractUi?.let { codesOf(it) }
    val audit = remember(item.key) { AgentAuditCards(c.backend, scope, item.mailbox.id, tid, box?.isAgent == true) }
    val auditFound = audit.found.collectAsState().value
    LaunchedEffect(item.key, t.messages.size) { audit.ensure() }
    var expandAll by remember(item.key) { mutableStateOf(false) }
    var expandTick by remember(item.key) { mutableStateOf(0) }
    val clipboard = LocalClipboardManager.current
    var msgNote by remember(item.key) { mutableStateOf<String?>(null) }
    val doneUnread = stringResource(Res.string.msg_done_unread)
    val savedOffline = stringResource(Res.string.msg_queued)
    val translator = remember(item.key, inbox.features.aiTranslate) { if (inbox.features.aiTranslate && box?.isAgent != true) io.github.enricof64.eri.mail.MessageTranslator(c.backend, scope, item.mailbox.id) { env.phoneLanguage() } else null }
    val finance = remember(item.key, inbox.features.aiFinanceOrder) { if (inbox.features.aiFinanceOrder && box?.isAgent != true) io.github.enricof64.eri.mail.FinanceOrderSender(c.backend, scope, item.mailbox.id) else null }
    val queued = c.queued.collectAsState().value.filter { it.mailbox == item.mailbox.id && it.cid == item.cid }
    val spamSent = stringResource(Res.string.msg_spam_sent)
    // the filter learns only from the person's own mailboxes; an assistant-owned one answers mail.unsupported, so it offers none of this
    val teachFilter = box?.canTeachFilter != false
    val managedByServer = stringResource(Res.string.fb_server_managed)
    val acts = MessageActions(
        reply = if (canSend) { mode, m -> startCompose(item.mailbox.id, mode, m.id) } else null,
        setStar = if (writable) { m, on -> c.actOnMessages(if (on) MailOp.STAR else MailOp.UNSTAR, listOf(m.id), onQueued = { msgNote = savedOffline }) { e -> msgNote = e?.let { "!" + it.code } } } else null,
        unreadFromHere = if (writable) { m ->
            val from = t.messages.indexOfFirst { it.id == m.id }
            c.actOnMessages(MailOp.UNREAD, t.messages.drop(maxOf(from, 0)).map { it.id }, onQueued = { msgNote = savedOffline }) { e -> msgNote = if (e == null) doneUnread else "!" + e.code }
        } else null,
        reportSpam = if (inbox.features.mailFilter && writable && teachFilter) { m ->
            scope.launch { msgNote = try { c.backend.filterFeedback(item.mailbox.id, m.id, FilterAction.SPAM); spamSent } catch (e: MailError) { if (e.code == MailPolish.UNSUPPORTED) managedByServer else "!" + e.code } }
        } else null,
        copy = { text -> clipboard.setText(AnnotatedString(text)) },
        translator = translator, phoneLang = env.phoneLanguage(), finance = finance,
    )
    var barHeight by remember { mutableStateOf(0) }
    val density = LocalDensity.current
    val showOrb = aiOn && last != null
    Box(Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        // Two rows on purpose: the buttons on top, the subject on its own full-width line below. With five icons beside it the subject was cut
        // to a few letters at font scale 1.6 and 2.0; now it keeps the whole width and wraps (up to 4 lines) instead.
        BrainTopBarFrame(onBack = c::close, backLabel = stringResource(Res.string.action_back), actions = {
            if (writable) {
                IconButton(onClick = { c.act(item, MailOp.ARCHIVE); c.close() }) { Icon(Icons.Rounded.Archive, stringResource(Res.string.action_archive), tint = colors.t1) }
                IconButton(onClick = { c.act(item, MailOp.TRASH); c.close() }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.action_trash), tint = colors.t1) }
                IconButton(onClick = { if (item.isUnread) c.act(item, MailOp.READ) else { c.act(item, MailOp.UNREAD); c.close() } }) {
                    Icon(if (item.isUnread) Icons.Rounded.MarkEmailRead else Icons.Rounded.MarkEmailUnread, stringResource(if (item.isUnread) Res.string.action_mark_read else Res.string.action_mark_unread), tint = colors.t1)
                }
            }
            Box {
                IconButton(onClick = { menu = true }) { Icon(Icons.Rounded.MoreVert, stringResource(Res.string.action_more), tint = colors.t1) }
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem({ Text(stringResource(Res.string.action_snooze)) }, onClick = { menu = false; snooze = true })
                    if (writable) DropdownMenuItem({ Text(stringResource(Res.string.folder_spam)) }, onClick = { menu = false; c.act(item, MailOp.SPAM); c.close() })
                    if (inbox.features.mailFilter && teachFilter && last != null) FilterAction.entries.forEach { a ->
                        DropdownMenuItem({ Text(stringResource(feedbackText(a))) }, onClick = {
                            menu = false
                            scope.launch { filterNote = try { c.backend.filterFeedback(item.mailbox.id, last.id, a); "" } catch (e: MailError) { e.code } }
                        })
                    }
                }
            }
        }) { Spacer(Modifier.weight(1f)) }
        // header: the subject (a heading), who is in the conversation and how many messages, the mailbox, and the star
        val people = remember(t.messages, item.key) { ThreadHeader.senders(t.messages) }
        val peopleLine = if (people.isEmpty()) MailFormat.senders(item.participants, item.from.display) else MailFormat.senders(people, "")
        val messageCount = maxOf(t.messages.size, item.count)
        Row(Modifier.fillMaxWidth().padding(start = Space.margin, end = Space.xs), verticalAlignment = Alignment.Top) {
            Column(Modifier.weight(1f).padding(vertical = Space.xs)) {
                Text(MailText.clean(item.subject).ifBlank { noSubject }, style = BrainType.topBarTitle, color = colors.t1, maxLines = 4, overflow = TextOverflow.Ellipsis, modifier = Modifier.asHeading())
                if (peopleLine.isNotBlank()) Text(peopleLine, style = BrainType.bodySmall, color = colors.t2, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = Space.xs))
                FlowRow(Modifier.padding(top = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    if (item.inInbox) HeaderChip(stringResource(Res.string.folder_inbox))
                    if (messageCount > 1) HeaderChip(stringResource(Res.string.thread_message_count, messageCount))
                    Text(item.mailbox.label.ifBlank { item.mailbox.address }, style = BrainType.meta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier)
                }
            }
            if (writable) IconButton(onClick = { c.act(item, if (item.starred) MailOp.UNSTAR else MailOp.STAR) }) {
                Icon(if (item.starred) Icons.Rounded.Star else Icons.Rounded.StarBorder, stringResource(if (item.starred) Res.string.action_unstar else Res.string.action_star), tint = if (item.starred) colors.amber else colors.t2)
            }
        }
        // an agent's mailbox is read only by design: no banner on every message (the list says it once). Another read-only box offers the switch.
        if (!writable && !embedded && box != null && box.isAgent != true) SwitchBanner(box, MailboxFlag.WRITE, c, stringResource(Res.string.no_write_hint))
        msgNote?.let { n -> Banner(if (n.startsWith("!")) stringResource(Res.string.msg_failed, n.drop(1)) else n, if (n.startsWith("!")) colors.rose else colors.aqua, actionLabel = stringResource(Res.string.action_dismiss), onAction = { msgNote = null }) }
        if (t.offline) Banner(stringResource(Res.string.thread_offline), colors.amber)
        MessageQueueBanner(queued, c::cancelQueued, c::retryQueued, c::dismissQueued)
        filterNote?.let { Banner(if (it.isEmpty()) filterDone else if (it == MailPolish.UNSUPPORTED) managedByServer else stringResource(Res.string.fb_failed, it), if (it.isEmpty()) colors.aqua else colors.rose, actionLabel = stringResource(Res.string.action_dismiss), onAction = { filterNote = null }) }
        if (inbox.features.mailFilter) Box(Modifier.padding(horizontal = Space.margin)) { FilterChips(FilterLabels.of(item)) }
        t.error?.let { e -> if (t.messages.isEmpty()) Banner(stringResource(Res.string.thread_error), colors.rose, actionLabel = stringResource(Res.string.thread_retry), onAction = { c.open(item) }) }
        when {
            t.messages.isEmpty() && t.loading -> Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
            }
            else -> LazyColumn(Modifier.weight(1f).fillMaxWidth(), contentPadding = androidx.compose.foundation.layout.PaddingValues(bottom = if (showOrb) 72.dp else 0.dp)) {
                if (inbox.features.assistDraft && box?.isAgent != true && t.messages.size >= 3 && last != null) item("summary") {
                    SummaryCard(threadAi)
                }
                if (extract != null) item("extract") { ExtractCard(extract, finance, last?.id) }
                if (t.messages.size > 1) item("expand") {
                    Row(Modifier.fillMaxWidth().padding(horizontal = Space.margin), horizontalArrangement = Arrangement.End) {
                        TextButton(onClick = { expandAll = !expandAll; expandTick++ }, modifier = Modifier.heightIn(min = 48.dp)) {
                            Text(stringResource(if (expandAll) Res.string.thread_collapse_older else Res.string.thread_expand_all), color = colors.t2)
                        }
                    }
                }
                itemsIndexed(t.messages, key = { _, m -> m.id }) { i, m ->
                    MessageCard(m, env, c, item.mailbox.id, newest = i == t.messages.lastIndex, onNeedBody = { c.loadBody(m.id) }, senders = senders, ownAddress = box?.address.orEmpty(), unsub = unsub.takeIf { inbox.features.unsubscribe && box?.isAgent != true }, canSend = canSend, invites = invites.takeIf { inbox.features.invites }, canAnswerInvite = inbox.features.inviteAnswers && canSend && box?.isAgent != true, signals = signals,
                        acts = acts, expandTick = expandTick, expandAll = expandAll, serverCodes = serverCodes)
                    auditFound[m.id]?.let { AgentAuditCard(it) }
                    HorizontalDivider(color = colors.line)
                }
            }
        }
        if (inbox.features.aiReplies && canSend && last != null && box?.isAgent != true) SmartRepliesRow(threadAi) { text -> session.compose.start(item.mailbox.id, ComposeMode.REPLY, last.id, body = text) }
        if (canSend && last != null) Row(
            Modifier.fillMaxWidth().background(colors.s2).onSizeChanged { barHeight = it.height }.padding(horizontal = Space.sm, vertical = Space.xs),
            horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalAlignment = Alignment.CenterVertically,
        ) {
            // Reply is the main action and takes the free width; the two others are icons (48 dp touch targets), so nothing ever wraps
            FilledTonalButton(onClick = { startCompose(item.mailbox.id, ComposeMode.REPLY, last.id) }, modifier = Modifier.weight(1f).heightIn(min = 48.dp)) {
                Icon(Icons.AutoMirrored.Rounded.Reply, null, modifier = Modifier.size(20.dp))
                Text(stringResource(Res.string.action_reply), style = BrainType.label, maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(start = Space.xs))
            }
            if (t.messages.any { it.to.size + it.cc.size > 1 }) IconButton(onClick = { startCompose(item.mailbox.id, ComposeMode.REPLY_ALL, last.id) }, modifier = Modifier.size(48.dp)) {
                Icon(Icons.AutoMirrored.Rounded.ReplyAll, stringResource(Res.string.action_reply_all), tint = colors.t1)
            }
            IconButton(onClick = { startCompose(item.mailbox.id, ComposeMode.FORWARD, last.id) }, modifier = Modifier.size(48.dp)) {
                Icon(Icons.AutoMirrored.Rounded.Forward, stringResource(Res.string.action_forward), tint = colors.t1)
            }
        } else if (!canSend && box != null && !box.isAgent && last != null && !embedded) SwitchBanner(box, MailboxFlag.SEND, c, stringResource(Res.string.cannot_send_hint))
    }
    // the assistant: ONE round orb at the bottom right above the bar (ask + draft a reply); no label, the description is for the screen reader
    if (showOrb) Box(
        Modifier.align(Alignment.BottomEnd).padding(end = Space.margin, bottom = with(density) { barHeight.toDp() } + Space.sm)
            .size(56.dp).shadow(6.dp, CircleShape).clip(CircleShape).background(colors.s2)
            .clickable(role = Role.Button, onClick = { askOpen = true })
            .semantics { contentDescription = askLabel },
        contentAlignment = Alignment.Center,
    ) { EriOrb(size = 44.dp) }
    }
    SwitchDialog(inbox, c)
    if (askOpen && last != null) ThreadAskSheet(ask, dialogue, item.mailbox.id, last.id, inbox.tone, onDraft = if (canSend) ({ askOpen = false; draftOpen = true }) else null) { askOpen = false }
    if (draftOpen && last != null) ThreadDraftSheet(draft, inbox.tone, canReplyAll = t.messages.any { it.to.size + it.cc.size > 1 }, onUse = { text, all ->
        draftOpen = false
        session.compose.start(item.mailbox.id, if (all) ComposeMode.REPLY_ALL else ComposeMode.REPLY, last.id, body = text, threadId = tid)
    }, onClose = { draftOpen = false })
    if (snooze) SnoozeDialog(onPick = { c.snooze(item, it); snooze = false; c.close() }, onDismiss = { snooze = false })
}

/** A small pill in the thread header (folder, message count). */
@Composable
private fun HeaderChip(text: String) {
    Text(text, style = BrainType.label, color = BrainTheme.colors.t2,
        modifier = Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(io.github.enricof64.eri.ui.theme.Radii.pill)).background(BrainTheme.colors.s2).padding(horizontal = Space.sm, vertical = 2.dp))
}

private fun feedbackText(a: FilterAction) = when (a) {
    FilterAction.NOT_SPAM -> Res.string.fb_not_spam; FilterAction.SPAM -> Res.string.fb_spam; FilterAction.ALWAYS_NOTIFY -> Res.string.fb_always_notify
    FilterAction.NEVER_NOTIFY -> Res.string.fb_never_notify; FilterAction.BLOCK_SENDER -> Res.string.fb_block
}
