// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxDay
import io.github.enricof64.eri.shared.model.InboxLogic
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.nav_notifications

// Notifiche: the archive of what ERI sent, as Android's screen drew it (SPEC 603): the filter chips, the requests waiting for an answer,
// the offline banner, the day groups, swipe to delete, «load older».

private fun InboxCategory.labelRes(): StringResource = when (this) {
    InboxCategory.BRIEFING -> Res.string.notif_cat_briefing
    InboxCategory.REMINDER -> Res.string.notif_cat_reminder
    InboxCategory.ALERT -> Res.string.notif_cat_alert
    InboxCategory.MESSAGE -> Res.string.notif_cat_message
    InboxCategory.JOB -> Res.string.notif_cat_system
    InboxCategory.APPROVAL -> Res.string.notif_cat_approval
}

internal fun InboxCategory.icon(): ImageVector = when (this) {
    InboxCategory.BRIEFING -> Icons.Rounded.WbSunny
    InboxCategory.REMINDER -> Icons.Rounded.Alarm
    InboxCategory.ALERT -> Icons.Rounded.Warning
    InboxCategory.MESSAGE -> Icons.Rounded.Forum
    InboxCategory.JOB -> Icons.Rounded.Build
    InboxCategory.APPROVAL -> Icons.Rounded.Dns
}

@Composable
private fun InboxCategory.color(): Color = when (this) {
    InboxCategory.BRIEFING -> BrainTheme.colors.amber
    InboxCategory.REMINDER -> BrainTheme.colors.rose
    InboxCategory.ALERT -> BrainTheme.colors.rose
    InboxCategory.MESSAGE -> BrainTheme.colors.aqua
    InboxCategory.JOB -> BrainTheme.colors.lilac
    InboxCategory.APPROVAL -> BrainTheme.colors.amber
}

private fun nowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

/** The phone's day of an instant in epoch milliseconds, as `YYYY-MM-DD`. */
private fun dayKey(millis: Long): String = SectionDates.fromEpochDay(SectionDates.localMoment(millis / 1000).day)

/** «Today», «Yesterday», then the long date (with the year when it is not this one). */
@Composable
private fun inboxDay(key: String, today: Long, n: Names): String {
    val day = SectionDates.epochDay(key) ?: return key
    return when {
        day == today -> stringResource(Res.string.sec_today)
        day == today - 1 -> stringResource(Res.string.notif_yesterday)
        else -> {
            val year = AgendaMath.ymd(day).first
            dayLabel(day, n).let { if (year == AgendaMath.ymd(today).first) it else "$it $year" }
        }
    }
}

@Composable
private fun PendingApprovals(list: List<ApprovalRequest>, onRefresh: () -> Unit, onOpen: (ApprovalRequest) -> Unit) {
    var now by remember { mutableStateOf(nowMillis()) }
    // Countdown; when a request expires (or every 15 s) the list is read again.
    LaunchedEffect(list) {
        var ticks = 0
        var expiredSeen = false
        while (true) {
            delay(1000)
            now = nowMillis()
            ticks++
            val expired = list.any { !ApprovalLogic.canDecide(it.status, it.expiresMillis, now) }
            if (ticks % 15 == 0 || (expired && !expiredSeen)) onRefresh()
            expiredSeen = expired
        }
    }
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)) {
        Text(stringResource(Res.string.notif_permission_title, assistantLabel()), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(bottom = Space.xs))
        list.forEach { r ->
            Surface(
                shape = MaterialTheme.shapes.large,
                color = MaterialTheme.colorScheme.secondaryContainer,
                modifier = Modifier.fillMaxWidth().padding(vertical = Space.xs).clickable { onOpen(r) },
            ) {
                Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Dns, null, tint = InboxCategory.APPROVAL.color(), modifier = Modifier.size(24.dp))
                    Spacer(Modifier.width(Space.md))
                    Column(Modifier.weight(1f)) {
                        Text(r.text.replaceFirstChar { it.uppercase() } + "?", style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.SemiBold)
                        Text(stringResource(Res.string.notif_expires_in, r.requester, ApprovalLogic.countdown(r.expiresMillis, now)),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    TextButton(onClick = { onOpen(r) }) { Text(stringResource(Res.string.notif_reply)) }
                }
            }
        }
    }
}

/**
 * Notifiche. What is the platform's comes in as a slot:
 * - [onOpenLink] opens the deep link of a card outside this screen; false = it could not (the app it names is not there), so the full
 *   text opens in place instead. A card with no link, or one that leads back here, opens in place without asking.
 * - [onOpenApproval] answers a request waiting for approval; null = this app has no screen for it, and the requests are not listed.
 * - [refreshOnOpen]: load again each time the screen opens, not only the first (iOS has no view model that outlives the section).
 *
 * «Open notification X» from outside comes through [SectionNav].
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NotificationsScreen(
    controller: NotificationsController,
    onOpenLink: (InboxNotification, String) -> Boolean,
    onOpenApproval: ((ApprovalRequest) -> Unit)? = null,
    refreshOnOpen: Boolean = false,
) {
    val ui by controller.state.collectAsStateWithLifecycle()
    val unread by controller.unread.collectAsStateWithLifecycle()
    LaunchedEffect(controller) { if (!controller.start() && refreshOnOpen) controller.reload() }
    val sAllMarked = stringResource(Res.string.notif_all_marked)
    val sNoChat = stringResource(Res.string.notif_resume_no_app)
    val failed = (ui.notice as? InboxNotice.Failed)?.let { errorMessage(it.kind) }
    SnackMessage(
        when (ui.notice) { null -> null; InboxNotice.AllMarked -> sAllMarked; InboxNotice.NoChatApp -> sNoChat; is InboxNotice.Failed -> failed.orEmpty() },
        controller::noticeShown,
    )

    // brain://notifications/<id> (a tap on a notification without a deep link)
    val navArg by SectionNav.arg.collectAsStateWithLifecycle()
    LaunchedEffect(navArg) {
        val r = navArg ?: return@LaunchedEffect
        if (r.section == AppSection.NOTIFICHE) {
            r.notificationId?.let { controller.focus(it) }
            SectionNav.consumeArg(r)
        }
    }

    fun open(n: InboxNotification) {
        controller.markRead(n.id)
        val link = n.deepLink
        // A link that leads back here (or no link) opens the full text in place; so does a link whose app is not there.
        if (link.isNullOrBlank() || BrainRoute.parse(link) is BrainRoute.Notifications || !onOpenLink(n, link)) controller.toggleExpand(n.id)
    }

    val names = rememberNames()
    Column(Modifier.fillMaxSize()) {
        SectionHeader(
            stringResource(TodayRes.string.nav_notifications),
            if (unread > 0) pluralStringResource(Res.plurals.notif_unread_count, unread, unread) else stringResource(Res.string.notif_all_read),
        ) {
            BrainButton(stringResource(Res.string.notif_mark_read), controller::markAllRead, filled = false, icon = Icons.Rounded.DoneAll, height = 36.dp, enabled = unread > 0)
        }
        val unreadLabel = stringResource(Res.string.notif_unread)
        val catLabels = InboxCategory.entries.associate { it.key to stringResource(it.labelRes()) } + (INBOX_UNREAD to unreadLabel)
        ChipRow(
            items = listOf(INBOX_UNREAD) + InboxCategory.entries.map { it.key },
            selected = ui.filter,
            label = { catLabels[it] ?: it },
            onSelect = controller::setFilter,
            allLabel = stringResource(Res.string.notif_all),
        )
        if (onOpenApproval != null && ui.approvals.isNotEmpty()) {
            PendingApprovals(ui.approvals, onRefresh = controller::refreshApprovals, onOpen = onOpenApproval)
        }
        if (ui.offline) OfflineBanner()
        KnowledgeBox(ui.list, onRetry = controller::reload) { list, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = controller::reload, modifier = Modifier.fillMaxSize()) {
                if (list.isEmpty()) {
                    EmptyHint(
                        Icons.Rounded.Notifications,
                        if (ui.filter == null) stringResource(Res.string.notif_empty, assistantLabel())
                        else stringResource(Res.string.notif_empty_filter),
                    )
                } else {
                    val days = remember(list) { InboxLogic.groupByDay(list, ::dayKey) }
                    val today = remember(list) { SectionDates.localMoment(kotlin.time.Clock.System.now().epochSeconds).day }
                    val listState = rememberLazyListState()
                    LaunchedEffect(ui.focus, days) {
                        val id = ui.focus ?: return@LaunchedEffect
                        indexOf(days, id)?.let { listState.animateScrollToItem(it); controller.clearFocus() }
                    }
                    LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = ListBottomPadding) {
                        days.forEach { day ->
                            item(key = "h-${day.key}") { InboxDayHeader(inboxDay(day.key, today, names)) }
                            items(day.items, key = { it.id }) { n ->
                                SwipeToDelete(onDelete = { controller.delete(n.id) }) {
                                    InboxCard(
                                        n,
                                        expanded = n.id in ui.expanded,
                                        onOpen = { open(n) },
                                        onToggle = { controller.markRead(n.id); controller.toggleExpand(n.id) },
                                        onResume = if (n.resumeEvent != null) ({ controller.resume(n) { link -> onOpenLink(n, link) } }) else null,
                                        resuming = ui.resuming == n.id,
                                    )
                                }
                            }
                        }
                        if (ui.nextBefore != null) item(key = "more") {
                            Box(Modifier.fillMaxWidth().padding(Space.lg), contentAlignment = Alignment.Center) {
                                if (ui.loadingMore) CircularProgressIndicator(Modifier.size(28.dp))
                                else OutlinedButton(onClick = controller::loadMore) { Text(stringResource(Res.string.notif_load_older)) }
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Position in the flat list (the day headers count). */
private fun indexOf(days: List<InboxDay>, id: String): Int? {
    var i = 0
    for (d in days) {
        i++ // header
        val j = d.items.indexOfFirst { it.id == id }
        if (j >= 0) return i + j
        i += d.items.size
    }
    return null
}

@Composable
private fun OfflineBanner() {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)
            .clip(RoundedCornerShape(Radii.iconTile)).background(MaterialTheme.colorScheme.surfaceContainerHigh)
            .padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.CloudOff, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(Space.sm))
        Text(stringResource(Res.string.notif_offline), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun InboxDayHeader(label: String) {
    Text(
        label.uppercase(),
        style = BrainType.overline,
        color = BrainTheme.colors.t3,
        modifier = Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 6.dp),
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SwipeToDelete(onDelete: () -> Unit, content: @Composable () -> Unit) {
    val state = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        if (v == SwipeToDismissBoxValue.EndToStart) { onDelete(); true } else false
    })
    SwipeToDismissBox(
        state = state,
        enableDismissFromStartToEnd = false,
        backgroundContent = {
            Box(
                Modifier.fillMaxSize().padding(horizontal = Space.gutter, vertical = Space.xs)
                    .clip(MaterialTheme.shapes.large).background(MaterialTheme.colorScheme.errorContainer)
                    .padding(horizontal = Space.lg),
                contentAlignment = Alignment.CenterEnd,
            ) { Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.action_delete), tint = MaterialTheme.colorScheme.onErrorContainer) }
        },
    ) { content() }
}

@Composable
private fun InboxCard(
    n: InboxNotification, expanded: Boolean, onOpen: () -> Unit, onToggle: () -> Unit,
    onResume: (() -> Unit)? = null, resuming: Boolean = false,
) {
    val cat = n.kind
    val accent = cat.color()
    var overflows by remember(n.id) { mutableStateOf(false) }
    // redesign v1: s1 card (radius 22, `line`); read = like the screen (bg) with t2 text; 36 dp s2 icon tile
    val c = BrainTheme.colors
    val time = SectionDates.hm(SectionDates.localMoment(n.createdAt.toLong()).minute)
    Surface(
        shape = RoundedCornerShape(Radii.card),
        // opaque bg (not transparent): the swipe-to-delete background must not show through
        color = if (n.read) c.bg else c.s1,
        contentColor = if (n.read) c.t2 else c.t1,
        border = BorderStroke(1.dp, c.line),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 5.dp).widthIn(max = 900.dp).clickable(onClick = onOpen),
    ) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 14.dp)) {
            Box(
                Modifier.size(36.dp).clip(RoundedCornerShape(Radii.iconTile)).background(c.s2),
                contentAlignment = Alignment.Center,
            ) { Icon(cat.icon(), contentDescription = stringResource(cat.labelRes()), tint = c.t2, modifier = Modifier.size(20.dp)) }
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        n.title,
                        style = MaterialTheme.typography.titleSmall,
                        color = if (n.read) c.t2 else c.t1,
                        fontWeight = if (n.read) FontWeight.Normal else FontWeight.SemiBold,
                        maxLines = if (expanded) Int.MAX_VALUE else 2,
                        modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(Space.sm))
                    Text(time, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (!n.read) {
                        Spacer(Modifier.width(6.dp))
                        Box(Modifier.size(8.dp).clip(CircleShape).background(c.t1))
                    }
                }
                if (n.body.isNotBlank()) {
                    Spacer(Modifier.height(2.dp))
                    Text(
                        n.body,
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = if (expanded) Int.MAX_VALUE else 3,
                        onTextLayout = { r -> if (!expanded) overflows = r.hasVisualOverflow },
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.xs)) {
                    Tag(stringResource(cat.labelRes()), accent)
                    if (n.undelivered) Tag(stringResource(Res.string.notif_undelivered), MaterialTheme.colorScheme.error)
                    Spacer(Modifier.weight(1f))
                    // SPEC 705: an infra alert the owner can carry on in a chat (the server decides who and whether, by sending `resume_event`)
                    if (onResume != null) TextButton(onClick = onResume, enabled = !resuming) { Text(stringResource(Res.string.notif_resume_chat)) }
                    if (overflows || expanded) {
                        TextButton(onClick = onToggle) { Text(stringResource(if (expanded) Res.string.action_collapse else Res.string.action_show_all)) }
                    }
                }
            }
        }
    }
}
