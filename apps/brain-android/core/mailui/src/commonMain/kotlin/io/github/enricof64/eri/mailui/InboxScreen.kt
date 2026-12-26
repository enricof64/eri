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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Snooze
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.mail.InboxFilter
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.SnoozePreset
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The unified inbox: every mailbox in one list, newest conversation first. Swipe right to archive, left to snooze; the star is on the row. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun InboxScreen(env: MailAppEnv, state: InboxState, c: MailController, onSearch: () -> Unit, onSettings: () -> Unit) {
    val colors = BrainTheme.colors
    var snoozeFor by remember { mutableStateOf<ConversationItem?>(null) }
    var showSnoozed by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()
    // a new filter is a new list: start at the top, not where the old list was scrolled to
    LaunchedEffect(state.filter) { listState.scrollToItem(0) }
    // newer mail (or an undone archive) lands above the first row: when the person is at the top, show it
    LaunchedEffect(state.items.firstOrNull()?.key) { if (listState.firstVisibleItemIndex <= 1) listState.scrollToItem(0) }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = Space.margin, end = Space.xs, top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.inbox_title), style = BrainType.screenTitle, color = colors.t1, modifier = Modifier.weight(1f))
            IconButton(onClick = onSearch) { Icon(Icons.Rounded.Search, stringResource(Res.string.action_search), tint = colors.t1) }
            IconButton(onClick = c::refresh) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.action_refresh), tint = colors.t1) }
            IconButton(onClick = onSettings) { Icon(Icons.Rounded.Settings, stringResource(Res.string.action_settings), tint = colors.t1) }
        }
        FilterRow(state, c)
        StateBanners(state.offline, state.error, state.pending, state.failures, c::dismissFailures)
        if (state.snoozed > 0) Banner(stringResource(Res.string.snoozed_here, state.snoozed), colors.lilac, actionLabel = stringResource(Res.string.snoozed_show), onAction = { showSnoozed = true })
        // pull down anywhere in the list to refresh (the button above stays); an empty inbox scrolls too, or the pull would never start
        PullToRefreshBox(isRefreshing = state.refreshing, onRefresh = c::refresh, modifier = Modifier.fillMaxSize()) {
        when {
            state.loading && state.items.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp)) }
            state.items.isEmpty() -> Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = Space.xl, vertical = 96.dp), verticalArrangement = Arrangement.Top, horizontalAlignment = Alignment.CenterHorizontally) {
                Text(stringResource(Res.string.inbox_empty_title), style = BrainType.cardTitle, color = colors.t1)
                Text(stringResource(Res.string.inbox_empty_body), style = BrainType.bodySmall, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
            }
            else -> LazyColumn(Modifier.fillMaxSize(), state = listState) {
                items(state.items, key = { it.key }) { item ->
                    val writable = state.canWrite(item.mailbox.id)
                    SwipeRow(writable, onArchive = { c.act(item, MailOp.ARCHIVE) }, onSnooze = { snoozeFor = item }) {
                        ConversationRow(item, env, showAccount = state.accounts.size > 1, writable = writable, onOpen = { c.open(item) },
                            onStar = { c.act(item, if (item.starred) MailOp.UNSTAR else MailOp.STAR) })
                    }
                }
                if (state.nextCursor != null) item {
                    TextButton(onClick = c::loadMore, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.action_load_more), color = colors.t2) }
                }
            }
        }
        }
    }
    snoozeFor?.let { item -> SnoozeDialog(onPick = { c.snooze(item, it); snoozeFor = null }, onDismiss = { snoozeFor = null }) }
    if (showSnoozed) SnoozedDialog(c, env, onClose = { showSnoozed = false })
}

@Composable
private fun FilterRow(state: InboxState, c: MailController) {
    val f = state.filter
    LazyRow(Modifier.fillMaxWidth(), contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = Space.margin), horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
        item { BrainChip(stringResource(Res.string.filter_all), selected = f.accounts.isEmpty(), onClick = { c.setFilter(f.copy(accounts = emptyList())) }) }
        if (state.accounts.size > 1) items(state.accounts, key = { it.id }) { a ->
            BrainChip(a.label.ifBlank { a.address }, selected = f.accounts == listOf(a.id), onClick = { c.setFilter(f.copy(accounts = listOf(a.id))) })
        }
        item { BrainChip(stringResource(Res.string.filter_unread), selected = f.unreadOnly, onClick = { c.setFilter(f.copy(unreadOnly = !f.unreadOnly)) }) }
        item { BrainChip(stringResource(Res.string.filter_starred), selected = f.starredOnly, onClick = { c.setFilter(f.copy(starredOnly = !f.starredOnly)) }) }
        item { BrainChip(stringResource(Res.string.filter_needs_reply), selected = f.view == "needs_reply", onClick = { c.setFilter(f.copy(view = if (f.view == "needs_reply") null else "needs_reply")) }) }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SwipeRow(canArchive: Boolean, onArchive: () -> Unit, onSnooze: () -> Unit, content: @Composable () -> Unit) {
    val colors = BrainTheme.colors
    val st = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        when (v) {
            SwipeToDismissBoxValue.StartToEnd -> { if (canArchive) onArchive(); false }
            SwipeToDismissBoxValue.EndToStart -> { onSnooze(); false }
            else -> false
        }
    })
    SwipeToDismissBox(
        st, enableDismissFromStartToEnd = canArchive,
        backgroundContent = {
            val toEnd = st.dismissDirection == SwipeToDismissBoxValue.StartToEnd
            Box(Modifier.fillMaxSize().background(colors.s3).padding(horizontal = Space.lg), contentAlignment = if (toEnd) Alignment.CenterStart else Alignment.CenterEnd) {
                Icon(if (toEnd) Icons.Rounded.Archive else Icons.Rounded.Snooze, null, tint = colors.t1)
            }
        },
        content = { Box(Modifier.background(colors.bg)) { content() } },
    )
}

/** One conversation: sender(s), subject, snippet, time, the star. Unread ones are bold. */
@Composable
internal fun ConversationRow(item: ConversationItem, env: MailAppEnv, showAccount: Boolean, writable: Boolean, onOpen: () -> Unit, onStar: (() -> Unit)?) {
    val colors = BrainTheme.colors
    val unknown = stringResource(Res.string.unknown_sender)
    val noSubject = stringResource(Res.string.no_subject)
    val who = MailFormat.senders(item.participants, item.from.display.ifBlank { unknown })
    val weight = if (item.isUnread) FontWeight.SemiBold else FontWeight.Normal
    val time = whenText(item.date, env.nowMs(), env.utcOffsetMinutes())
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(horizontal = Space.margin, vertical = Space.sm),
        horizontalArrangement = Arrangement.spacedBy(Space.md), verticalAlignment = Alignment.Top,
    ) {
        Box(Modifier.size(40.dp).clip(CircleShape).background(if (item.isUnread) colors.t1 else colors.s3), contentAlignment = Alignment.Center) {
            Text(MailFormat.initial(item.from.display), style = BrainType.cardTitle, color = if (item.isUnread) colors.bg else colors.t1)
        }
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(who + if (item.count > 1) "  ${item.count}" else "", style = BrainType.cardTitle.copy(fontWeight = weight), color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                if (item.hasAtt) Icon(Icons.Rounded.AttachFile, stringResource(Res.string.attachment_label), tint = colors.t3, modifier = Modifier.size(14.dp))
                Text(time, style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(start = Space.xs))
            }
            Text(MailText.clean(item.subject).ifBlank { noSubject }, style = BrainType.bodySmall.copy(fontWeight = weight), color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(item.snippet, style = BrainType.meta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (showAccount) Text(item.mailbox.label.ifBlank { item.mailbox.address }, style = BrainType.meta, color = colors.t3, maxLines = 1)
        }
        if (onStar != null && writable) IconButton(onClick = onStar, modifier = Modifier.size(40.dp)) {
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
