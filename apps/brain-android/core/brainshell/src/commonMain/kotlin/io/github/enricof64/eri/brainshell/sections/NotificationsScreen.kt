package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** The filters of the list: all, unread, or one category: the same set as Android's chip row. */
enum class InboxFilter(val category: InboxCategory?) {
    ALL(null), UNREAD(null), BRIEFING(InboxCategory.BRIEFING), REMINDER(InboxCategory.REMINDER), ALERT(InboxCategory.ALERT),
    MESSAGE(InboxCategory.MESSAGE), JOB(InboxCategory.JOB), APPROVAL(InboxCategory.APPROVAL);

    fun keeps(n: InboxNotification): Boolean = when (this) {
        ALL -> true
        UNREAD -> !n.read
        else -> n.kind == category
    }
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
private fun InboxCategory.accent(): Color = when (this) {
    InboxCategory.BRIEFING, InboxCategory.APPROVAL -> BrainTheme.colors.amber
    InboxCategory.REMINDER, InboxCategory.ALERT -> BrainTheme.colors.rose
    InboxCategory.MESSAGE -> BrainTheme.colors.aqua
    InboxCategory.JOB -> BrainTheme.colors.lilac
}

private fun InboxCategory.labelRes(): StringResource = when (this) {
    InboxCategory.BRIEFING -> Res.string.nt_cat_briefing
    InboxCategory.REMINDER -> Res.string.nt_cat_reminder
    InboxCategory.ALERT -> Res.string.nt_cat_alert
    InboxCategory.MESSAGE -> Res.string.nt_cat_message
    InboxCategory.JOB -> Res.string.nt_cat_job
    InboxCategory.APPROVAL -> Res.string.nt_cat_approval
}

private fun InboxFilter.labelRes(): StringResource = when (this) {
    InboxFilter.ALL -> Res.string.nt_filter_all
    InboxFilter.UNREAD -> Res.string.nt_filter_unread
    else -> category!!.labelRes()
}

/** Day header: «Today», «Yesterday», then the long date. */
@Composable
private fun inboxDay(day: Long, today: Long, n: Names): String = when (day) {
    today -> stringResource(Res.string.sec_today)
    today - 1 -> stringResource(Res.string.nt_yesterday)
    else -> dayLabel(day, n)
}

/** Notifications as on Android: title + unread line + «Mark all read», the filter chips, day groups, cards with an icon tile. */
@Composable
fun NotificationsSection(
    loader: Loader<List<InboxNotification>>,
    onOpen: (InboxNotification) -> Unit,
    onMarkAll: () -> Unit,
    unread: Int,
    onRead: (String) -> Unit = {},
    today: Long = 0,
) {
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    var filter by remember { mutableStateOf(InboxFilter.ALL) }
    var expanded by remember { mutableStateOf(setOf<String>()) }
    val names = rememberNames()
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 16.dp, top = 4.dp, bottom = 10.dp), verticalAlignment = Alignment.Bottom) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.sec_notifications_title), style = BrainType.screenTitle, color = c.t1)
                Text(
                    when (unread) { 0 -> stringResource(Res.string.nt_all_read); 1 -> stringResource(Res.string.nt_one_unread); else -> stringResource(Res.string.nt_n_unread, unread) },
                    style = BrainType.bodySmall, color = c.t2,
                )
            }
            BrainButton(stringResource(Res.string.sec_mark_all_read), onMarkAll, filled = false, icon = Icons.Rounded.DoneAll, height = 36.dp, enabled = unread > 0)
        }
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            InboxFilter.entries.forEach { f -> BrainChip(stringResource(f.labelRes()), filter == f, { filter = f }) }
        }
        Box(Modifier.weight(1f)) {
            LoadBox(load, loader::refresh) { all ->
                val items = all.filter(filter::keeps)
                if (items.isEmpty()) {
                    Column(Modifier.fillMaxSize().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
                        Icon(Icons.Rounded.Notifications, null, tint = c.t3, modifier = Modifier.size(36.dp))
                        Spacer(Modifier.height(10.dp))
                        Text(
                            stringResource(if (filter == InboxFilter.ALL) Res.string.sec_notifications_empty else Res.string.nt_empty_filter),
                            style = BrainType.bodySmall, color = c.t2,
                        )
                    }
                } else {
                    val days = items.groupBy { SectionDates.localMoment(it.createdAt.toLong()).day }
                    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                        days.forEach { (day, list) ->
                            item(key = "h-$day") {
                                Text(
                                    inboxDay(day, today, names).uppercase(), style = BrainType.overline, color = c.t3,
                                    modifier = Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 6.dp),
                                )
                            }
                            items(list, key = { it.id }) { n ->
                                val link = n.deepLink
                                val inPlace = link.isNullOrBlank() || link.startsWith("brain://notifications")
                                InboxCard(
                                    n, expanded = n.id in expanded,
                                    onOpen = {
                                        onRead(n.id)
                                        if (inPlace) expanded = if (n.id in expanded) expanded - n.id else expanded + n.id else onOpen(n)
                                    },
                                    onToggle = { onRead(n.id); expanded = if (n.id in expanded) expanded - n.id else expanded + n.id },
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun InboxCard(n: InboxNotification, expanded: Boolean, onOpen: () -> Unit, onToggle: () -> Unit) {
    val cat = n.kind
    val c = BrainTheme.colors
    var overflows by remember(n.id) { mutableStateOf(false) }
    val time = SectionDates.hm(SectionDates.localMoment(n.createdAt.toLong()).minute)
    Surface(
        shape = RoundedCornerShape(22.dp),
        color = if (n.read) c.bg else c.s1,
        contentColor = if (n.read) c.t2 else c.t1,
        border = BorderStroke(1.dp, c.line),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 5.dp).clickable(onClick = onOpen),
    ) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 14.dp)) {
            Box(Modifier.size(36.dp).clip(RoundedCornerShape(12.dp)).background(c.s2), contentAlignment = Alignment.Center) {
                Icon(cat.icon(), contentDescription = stringResource(cat.labelRes()), tint = c.t2, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        n.title.ifBlank { n.body.take(60) }, style = BrainType.cardTitle.copy(fontSize = BrainType.body.fontSize),
                        color = if (n.read) c.t2 else c.t1, fontWeight = if (n.read) FontWeight.Normal else FontWeight.SemiBold,
                        maxLines = if (expanded) Int.MAX_VALUE else 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(Space.sm))
                    Text(time, style = BrainType.meta, color = c.t3)
                    if (!n.read) {
                        Spacer(Modifier.width(6.dp))
                        Box(Modifier.size(8.dp).clip(CircleShape).background(c.t1))
                    }
                }
                if (n.body.isNotBlank() && n.title.isNotBlank()) {
                    Spacer(Modifier.height(2.dp))
                    Text(
                        n.body, style = BrainType.bodySmall, color = c.t2,
                        maxLines = if (expanded) Int.MAX_VALUE else 3, overflow = TextOverflow.Ellipsis,
                        onTextLayout = { r -> if (!expanded) overflows = r.hasVisualOverflow },
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.xs)) {
                    Pill(stringResource(cat.labelRes()), cat.accent())
                    if (n.undelivered) Pill(stringResource(Res.string.nt_undelivered), c.rose)
                    Spacer(Modifier.weight(1f))
                    if (overflows || expanded) {
                        TextButton(onClick = onToggle) { Text(stringResource(if (expanded) Res.string.nt_less else Res.string.nt_more)) }
                    }
                }
            }
        }
    }
}

/** Category tag: a tinted pill (the accent at 14 % behind its own text), as Android's `Tag`. */
@Composable
private fun Pill(text: String, accent: Color) {
    Text(
        text, style = BrainType.label.copy(fontSize = BrainType.meta.fontSize), color = accent, maxLines = 1,
        modifier = Modifier.clip(CircleShape).background(accent.copy(alpha = 0.14f)).padding(horizontal = 10.dp, vertical = 3.dp),
    )
}
