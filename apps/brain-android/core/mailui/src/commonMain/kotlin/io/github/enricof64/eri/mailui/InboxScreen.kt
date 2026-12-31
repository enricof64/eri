// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.components.BrainAction
import io.github.enricof64.eri.ui.components.BrainEmptyState
import io.github.enricof64.eri.ui.components.BrainLoading
import io.github.enricof64.eri.ui.components.BrainLoadingKind
import io.github.enricof64.eri.ui.components.brainAnimateItem
import io.github.enricof64.eri.ui.components.BrainMotion
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.runtime.derivedStateOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.text.style.TextAlign
import io.github.enricof64.eri.ui.theme.Dur
import androidx.compose.material.icons.rounded.Inbox
import io.github.enricof64.eri.ui.components.AccountMenuItem
import io.github.enricof64.eri.ui.components.BrainAccountMenu
import io.github.enricof64.eri.ui.components.BrainTopBar
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.MarkEmailRead
import androidx.compose.material.icons.rounded.MarkEmailUnread
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.SelectAll
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Snooze
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.foundation.layout.heightIn
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ComposeMode
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.mail.FilterLabels
import io.github.enricof64.eri.mail.MailSelection
import io.github.enricof64.eri.mail.SwipeAction
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.selected
import io.github.enricof64.eri.mail.InboxFilter
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailExtrasController
import io.github.enricof64.eri.mail.MailLabels
import androidx.compose.material.icons.automirrored.rounded.Label
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.SnoozePreset
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The list of what the drawer selected: newest conversation first. Swipes are set in Settings; long-press ticks rows for bulk actions. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun InboxScreen(
    env: MailAppEnv, session: MailSession, state: InboxState, c: MailController, wide: Boolean, onMenu: () -> Unit, onSearch: () -> Unit, onSettings: () -> Unit,
    onCompose: (String, ComposeMode, String?) -> Unit, extras: MailExtrasController? = null,
) {
    val colors = BrainTheme.colors
    var snoozeFor by remember { mutableStateOf<ConversationItem?>(null) }
    val spamLabel = stringResource(Res.string.folder_spam)
    var showSnoozed by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()
    val haptics = rememberBrainHaptics()
    val collapsed by remember { derivedStateOf { listState.firstVisibleItemIndex > 0 || listState.firstVisibleItemScrollOffset > 8 } }
    // a new selection is a new list: start at the top, not where the old list was scrolled to
    LaunchedEffect(state.filter) { listState.scrollToItem(0) }
    // newer mail (or an undone archive) lands above the first row: when the person is at the top, show it
    LaunchedEffect(state.items.firstOrNull()?.key) { if (listState.firstVisibleItemIndex <= 1) listState.scrollToItem(0) }
    val sendFrom = remember(state.selection, state.accounts) {
        val sel = state.selection
        (if (sel is MailSelection.Folder) state.accounts.firstOrNull { it.id == sel.mailbox } else null)?.takeIf { it.canSend } ?: state.persons.firstOrNull { it.canSend }
    }
    Box(Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        if (state.selecting) SelectionBar(state, c, extras) else BrainTopBar(
            selectionTitle(state),
            collapsed = collapsed,
            leading = if (wide) null else ({ IconButton(onClick = onMenu) { Icon(Icons.Rounded.Menu, stringResource(Res.string.drawer_open), tint = colors.t1) } }),
            actions = {
                IconButton(onClick = onSearch) { Icon(Icons.Rounded.Search, stringResource(Res.string.action_search), tint = colors.t1) }
                IconButton(onClick = c::refresh) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.action_refresh), tint = colors.t1) }
                // the same account avatar as the other apps; the drawer keeps its Settings button too
                val me = state.persons.firstOrNull()
                BrainAccountMenu(
                    me?.label?.ifBlank { me.address }.orEmpty(), me?.address.orEmpty(), stringResource(Res.string.profile_menu),
                    listOf(AccountMenuItem(stringResource(Res.string.action_settings), onSettings)),
                )
            },
        )
        StateBanners(state.offline, state.error, state.pending, state.failures, c::dismissFailures)
        if (state.filter.isFolder && state.offline) Banner(stringResource(Res.string.folder_online_only), colors.amber)
        if (state.snoozed > 0) Banner(stringResource(Res.string.snoozed_here, state.snoozed), colors.lilac, actionLabel = stringResource(Res.string.snoozed_show), onAction = { showSnoozed = true })
        // pull down anywhere in the list to refresh; an empty list scrolls too, or the pull would never start
        PullToRefreshBox(isRefreshing = state.refreshing, onRefresh = c::refresh, modifier = Modifier.fillMaxSize()) {
        when {
            state.loading && state.items.isEmpty() -> BrainLoading(stringResource(Res.string.inbox_loading), Modifier.fillMaxSize(), BrainLoadingKind.List)
            // one clear next action in every empty state: try again after an error, otherwise look for new mail
            state.items.isEmpty() -> BrainEmptyState(
                icon = Icons.Rounded.Inbox,
                title = stringResource(if (state.filter.isFolder) Res.string.folder_empty else Res.string.inbox_empty_title),
                modifier = Modifier.verticalScroll(rememberScrollState()),
                body = if (state.filter.isFolder) null else stringResource(Res.string.inbox_empty_body),
                secondary = BrainAction(stringResource(if (state.error != null && !state.offline) Res.string.thread_retry else Res.string.action_refresh), c::refresh),
            )
            else -> LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = androidx.compose.foundation.layout.PaddingValues(bottom = 88.dp)) {
                items(state.items, key = { it.key }) { item ->
                    val writable = state.canWrite(item.mailbox.id)
                    val picked = item.key in state.selected
                    fun swipeRun(a: SwipeAction) { if (a == SwipeAction.SNOOZE) snoozeFor = item else c.swipe(item, a) }
                    // TalkBack equivalents of the swipe trays: the same actions, as named custom actions on the row
                    val a11yActions = MailPolish.a11yActions(state.selecting, state.swipeRight, state.swipeLeft, writable)
                        .mapNotNull { a -> swipeLabel(a)?.let { label -> label to ({ swipeRun(a) }) } } +
                        (if (MailPolish.offersSpam(state.selecting, writable)) listOf(spamLabel to ({ c.act(item, MailOp.SPAM) })) else emptyList())
                    val row: @Composable () -> Unit = {
                        ConversationRow(item, env, showAccount = state.persons.size > 1 && state.selection !is MailSelection.Folder, writable = writable, onOpen = { if (state.selecting) c.toggleSelected(item) else c.open(item) },
                            onStar = { c.act(item, if (item.starred) MailOp.UNSTAR else MailOp.STAR) }, selected = picked, selecting = state.selecting, onLong = { if (!state.selecting) haptics.longPress(); c.toggleSelected(item) }, rowActions = a11yActions,
                            showFilter = state.features.mailFilter, labelNames = MailLabels.on(item, MailLabels.userLabels(state.folders[item.mailbox.id].orEmpty())).map { it.name.ifBlank { it.id } })
                    }
                    Box(brainAnimateItem()) {
                        if (state.selecting) row() else SwipeRow(
                            state.swipeRight, state.swipeLeft, item, writable,
                            run = { a -> haptics.confirm(); swipeRun(a) }, content = row,
                            onThreshold = haptics::tick,
                        )
                    }
                }
                if (state.nextCursor != null) item {
                    TextButton(onClick = c::loadMore, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.action_load_more), color = colors.t2) }
                }
            }
        }
        }
    }
    if (sendFrom != null && !state.selecting) ExtendedFloatingActionButton(
        onClick = { onCompose(sendFrom.id, ComposeMode.NEW, null) }, modifier = Modifier.align(Alignment.BottomEnd).padding(Space.lg),
        icon = { Icon(Icons.Rounded.Edit, null) }, text = { Text(stringResource(Res.string.compose_action)) },
    )
    }
    snoozeFor?.let { item -> SnoozeDialog(onPick = { c.snooze(item, it); snoozeFor = null }, onDismiss = { snoozeFor = null }) }
    if (showSnoozed) SnoozedDialog(c, env, onClose = { showSnoozed = false })
}

@Composable
private fun selectionTitle(state: InboxState): String {
    val sel = state.selection
    return when (sel) {
        MailSelection.AllAccounts -> stringResource(Res.string.drawer_all_accounts)
        is MailSelection.SmartView -> stringResource(when (sel.view) { MailSelection.Smart.STARRED -> Res.string.filter_starred; MailSelection.Smart.TO_READ -> Res.string.filter_unread; MailSelection.Smart.TO_REPLY -> Res.string.filter_needs_reply })
        is MailSelection.Folder -> {
            val box = state.accounts.firstOrNull { it.id == sel.mailbox }
            val role = state.folders[sel.mailbox]?.firstOrNull { it.id == sel.folder }?.role
            if (sel.folder == ConversationItem.INBOX) box?.label?.ifBlank { box.address } ?: stringResource(Res.string.inbox_title)
            else when (role) {
                "drafts" -> stringResource(Res.string.folder_drafts); "sent" -> stringResource(Res.string.folder_sent); "archive" -> stringResource(Res.string.folder_archive)
                "spam" -> stringResource(Res.string.folder_spam); "trash" -> stringResource(Res.string.folder_trash)
                else -> (state.folders[sel.mailbox]?.firstOrNull { it.id == sel.folder }?.name?.ifBlank { null } ?: sel.folder).substringAfterLast('/')
            }
        }
    }
}

/** The bar that replaces the title while rows are ticked: the count and the bulk actions (the same outbox as a single change). */
@Composable
private fun SelectionBar(state: InboxState, c: MailController, extras: MailExtrasController?) {
    val colors = BrainTheme.colors
    // labels: only for conversations of ONE account that takes writes and has labels of its own (Gmail); the server does the change and keeps the undo
    val picked = state.items.filter { it.key in state.selected }
    val box = picked.map { it.mailbox.id }.distinct().singleOrNull()
    val labels = box?.let { MailLabels.userLabels(state.folders[it].orEmpty()) }.orEmpty()
    var labelling by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(start = Space.xs, end = Space.xs, top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = c::clearSelected) { Icon(Icons.Rounded.Close, stringResource(Res.string.action_close), tint = colors.t1) }
        Text(stringResource(Res.string.select_count, state.selected.size), style = BrainType.cardTitle, color = colors.t1, modifier = Modifier.weight(1f))
        IconButton(onClick = { c.bulk(MailOp.ARCHIVE) }) { Icon(Icons.Rounded.Archive, stringResource(Res.string.action_archive), tint = colors.t1) }
        IconButton(onClick = { c.bulk(MailOp.TRASH) }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.action_trash), tint = colors.t1) }
        // The less frequent actions sit in a labelled menu so the row fits narrow screens and large fonts.
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Rounded.MoreVert, stringResource(Res.string.action_more), tint = colors.t1) }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text(stringResource(Res.string.select_all)) }, onClick = { menu = false; c.selectAllShown() }, leadingIcon = { Icon(Icons.Rounded.SelectAll, null) })
                DropdownMenuItem({ Text(stringResource(Res.string.action_mark_read)) }, onClick = { menu = false; c.bulk(MailOp.READ) }, leadingIcon = { Icon(Icons.Rounded.MarkEmailRead, null) })
                DropdownMenuItem({ Text(stringResource(Res.string.action_star)) }, onClick = { menu = false; c.bulk(MailOp.STAR) }, leadingIcon = { Icon(Icons.Rounded.Star, null) })
                if (extras != null && box != null && labels.isNotEmpty() && state.canWrite(box)) DropdownMenuItem({ Text(stringResource(Res.string.lbl_apply)) }, onClick = { menu = false; labelling = true }, leadingIcon = { Icon(Icons.AutoMirrored.Rounded.Label, null) })
            }
        }
    }
    if (labelling && extras != null) LabelDialog(picked, labels, onToggle = { l, add -> extras.setLabel(picked, l, add) }, onDismiss = { labelling = false })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SwipeRow(right: SwipeAction, left: SwipeAction, item: ConversationItem, writable: Boolean, run: (SwipeAction) -> Unit, onThreshold: () -> Unit, content: @Composable () -> Unit) {
    val colors = BrainTheme.colors
    val reduce = rememberReduceMotion()
    fun ok(a: SwipeAction) = a != SwipeAction.NONE && (writable || a == SwipeAction.SNOOZE)
    val st = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        when (v) {
            SwipeToDismissBoxValue.StartToEnd -> if (ok(right)) run(right)
            SwipeToDismissBoxValue.EndToStart -> if (ok(left)) run(left)
            else -> Unit
        }
        false
    })
    // one tick when the drag crosses the point of no return (and not again on the way back)
    LaunchedEffect(st.targetValue) { if (st.targetValue != SwipeToDismissBoxValue.Settled) onThreshold() }
    SwipeToDismissBox(
        st, enableDismissFromStartToEnd = ok(right), enableDismissFromEndToStart = ok(left),
        backgroundContent = {
            val toEnd = st.dismissDirection == SwipeToDismissBoxValue.StartToEnd
            val a = if (toEnd) right else left
            val tone = MailPolish.toneOf(a)
            val past = st.targetValue != SwipeToDismissBoxValue.Settled
            val tint = tone?.let { colors.tone(it) } ?: colors.s3
            // the tone at 20 % on the page colour; it deepens to 32 % once the swipe would go through
            val fill by animateColorAsState(tint.copy(alpha = if (past) 0.32f else 0.2f).compositeOver(colors.bg), tween(BrainMotion.ms(Dur.FAST, reduce)), label = "trayFill")
            Box(Modifier.fillMaxSize().background(fill).padding(horizontal = Space.lg), contentAlignment = if (toEnd) Alignment.CenterStart else Alignment.CenterEnd) {
                val icon = when (a) {
                    SwipeAction.ARCHIVE -> Icons.Rounded.Archive; SwipeAction.TRASH -> Icons.Rounded.Delete; SwipeAction.READ -> if (item.isUnread) Icons.Rounded.MarkEmailRead else Icons.Rounded.MarkEmailUnread
                    SwipeAction.STAR -> Icons.Rounded.Star; SwipeAction.SNOOZE -> Icons.Rounded.Snooze; SwipeAction.NONE -> null
                }
                if (icon != null) Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(icon, null, tint = colors.t1)
                    Text(swipeLabel(a, item.isUnread).orEmpty(), style = BrainType.caption, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
                }
            }
        },
        content = { Box(Modifier.background(colors.bg)) { content() } },
    )
}

/** One conversation: sender(s), subject, snippet, time, the star. Unread ones are bold. */
@Composable
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
internal fun ConversationRow(
    item: ConversationItem, env: MailAppEnv, showAccount: Boolean, writable: Boolean, onOpen: () -> Unit, onStar: (() -> Unit)?,
    selected: Boolean = false, selecting: Boolean = false, onLong: (() -> Unit)? = null, showFilter: Boolean = false, labelNames: List<String> = emptyList(),
    rowActions: List<Pair<String, () -> Unit>> = emptyList(),
) {
    val colors = BrainTheme.colors
    val unknown = stringResource(Res.string.unknown_sender)
    val noSubject = stringResource(Res.string.no_subject)
    val unreadWord = stringResource(Res.string.filter_unread)
    val selectLabel = stringResource(Res.string.select_row)
    val who = MailFormat.senders(item.participants, item.from.display.ifBlank { unknown })
    val tints = listOf(colors.aqua, colors.rose, colors.lilac, colors.amber)
    val tint = tints[MailPolish.tintIndex(item.from.addr.ifBlank { item.from.display }, tints.size)]
    val titleStyle = if (item.isUnread) BrainType.listTitleUnread else BrainType.listTitle
    val bodyStyle = if (item.isUnread) BrainType.bodySmall.copy(fontWeight = FontWeight.SemiBold) else BrainType.bodySmall
    val time = whenText(item.date, env.nowMs(), env.utcOffsetMinutes())
    Row(
        Modifier.fillMaxWidth().background(if (selected) colors.s2 else colors.bg).combinedClickable(onClick = onOpen, onLongClick = onLong, onLongClickLabel = if (onLong != null) selectLabel else null)
            .semantics {
                if (item.isUnread) stateDescription = unreadWord
                this.selected = selected
                if (rowActions.isNotEmpty()) customActions = rowActions.map { (label, run) -> CustomAccessibilityAction(label) { run(); true } }
            }.padding(horizontal = Space.margin, vertical = Space.sm),
        horizontalArrangement = Arrangement.spacedBy(Space.md), verticalAlignment = Alignment.Top,
    ) {
        Box(Modifier.size(40.dp).clip(CircleShape).background(if (selected) colors.t1 else tint.copy(alpha = 0.2f).compositeOver(colors.bg)), contentAlignment = Alignment.Center) {
            if (selected) Icon(Icons.Rounded.Check, null, tint = colors.bg)
            else Text(MailFormat.initial(item.from.display), style = BrainType.cardTitle, color = colors.t1)
        }
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(who + if (item.count > 1) "  ${item.count}" else "", style = titleStyle, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                if (item.hasAtt) Icon(Icons.Rounded.AttachFile, stringResource(Res.string.attachment_label), tint = colors.t3, modifier = Modifier.size(18.dp))
                Text(time, style = BrainType.caption, color = if (item.isUnread) colors.t1 else colors.t3, modifier = Modifier.padding(start = Space.xs))
            }
            Text(MailText.clean(item.subject).ifBlank { noSubject }, style = bodyStyle, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(item.snippet, style = BrainType.listMeta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (showFilter) FilterChips(FilterLabels.of(item))
            LabelChips(labelNames)
            if (showAccount) Text(item.mailbox.label.ifBlank { item.mailbox.address }, style = BrainType.meta, color = colors.t3, maxLines = 1)
        }
        if (onStar != null && writable && !selecting) IconButton(onClick = onStar, modifier = Modifier.size(48.dp)) {
            Icon(if (item.starred) Icons.Rounded.Star else Icons.Rounded.StarBorder, stringResource(if (item.starred) Res.string.action_unstar else Res.string.action_star), tint = if (item.starred) colors.amber else colors.t3)
        } else if (item.starred) Icon(Icons.Rounded.Star, null, tint = colors.amber, modifier = Modifier.size(20.dp))
    }
}

@Composable
internal fun SnoozeDialog(onPick: (SnoozePreset) -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.action_snooze)) },
        text = {
            Column {
                for ((p, label) in listOf(SnoozePreset.HOURS_3 to Res.string.snooze_3h, SnoozePreset.TOMORROW to Res.string.snooze_tomorrow, SnoozePreset.DAYS_3 to Res.string.snooze_3d, SnoozePreset.WEEK to Res.string.snooze_week)) {
                    TextButton(onClick = { onPick(p) }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(label), modifier = Modifier.fillMaxWidth()) }
                }
                Text(stringResource(Res.string.snooze_note), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.sm))
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.action_dismiss)) } },
    )
}

@Composable
private fun SnoozedDialog(c: MailController, env: MailAppEnv, onClose: () -> Unit) {
    val rows = remember { c.snoozedItems() }
    var left by remember { mutableStateOf(rows) }
    val unknown = stringResource(Res.string.no_subject)
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(Res.string.snoozed_title)) },
        text = {
            Column {
                left.forEach { (item, s) ->
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(MailText.clean(item.subject).ifBlank { unknown }, style = BrainType.bodySmall, color = BrainTheme.colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(stringResource(Res.string.snoozed_until, whenText(io.github.enricof64.eri.mail.MailDates.iso(s.untilMs), env.nowMs(), env.utcOffsetMinutes())), style = BrainType.meta, color = BrainTheme.colors.t3)
                        }
                        TextButton(onClick = { c.unsnooze(item); left = left.filter { it.first.key != item.key } }) { Text(stringResource(Res.string.snoozed_bring_back)) }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(Res.string.action_dismiss)) } },
    )
}

@Composable
private fun swipeLabel(a: SwipeAction, unread: Boolean = false): String? = when (a) {
    SwipeAction.ARCHIVE -> stringResource(Res.string.action_archive); SwipeAction.TRASH -> stringResource(Res.string.action_trash)
    SwipeAction.READ -> stringResource(if (unread) Res.string.action_mark_read else Res.string.action_mark_unread); SwipeAction.STAR -> stringResource(Res.string.action_star)
    SwipeAction.SNOOZE -> stringResource(Res.string.action_snooze); SwipeAction.NONE -> null
}
