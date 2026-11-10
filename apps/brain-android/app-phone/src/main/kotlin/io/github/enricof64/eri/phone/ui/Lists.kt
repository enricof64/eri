package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallMade
import androidx.compose.material.icons.automirrored.rounded.CallMissed
import androidx.compose.material.icons.automirrored.rounded.CallReceived
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.AccessTime
import androidx.compose.material.icons.rounded.Dialpad
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.PersonOutline
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.outlined.AccessTime
import androidx.compose.material.icons.outlined.Dialpad
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.foundation.layout.width
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainDashedEmpty
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.text.DateFormat
import java.util.Date

fun initials(name: String): String =
    name.split(' ').filter { it.isNotBlank() && it[0].isLetter() }.take(2).joinToString("") { it.first().uppercase() }.ifBlank { "#" }

/** A small mark of how the contact is called when it is not the cellular network. */
@Composable
fun ChannelBadge(channel: CallChannel) {
    if (channel == CallChannel.CELLULAR) return
    val c = BrainTheme.colors
    Row(
        Modifier.clip(CircleShape).background(c.s2).padding(horizontal = 8.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Icon(Icons.AutoMirrored.Rounded.Chat, null, tint = c.aqua, modifier = Modifier.size(12.dp))
        Text(stringResource(channelShort(channel)), style = BrainType.navLabel, color = c.t2)
    }
}

fun channelShort(ch: CallChannel): Int = when (ch) {
    CallChannel.CELLULAR -> R.string.channel_cell
    CallChannel.WHATSAPP -> R.string.channel_wa
    CallChannel.WHATSAPP_BUSINESS -> R.string.channel_wa_business
    CallChannel.WHATSAPP_ASK -> R.string.channel_wa_ask
    CallChannel.WHATSAPP_CLONE -> R.string.channel_wa_clone
}

@Composable
fun PermissionEmpty(text: String, onGrant: () -> Unit) {
    Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
        BrainDashedEmpty {
            Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t2, textAlign = TextAlign.Center)
            Spacer(Modifier.height(12.dp))
            BrainButton(stringResource(R.string.grant), onGrant)
        }
    }
}

@Composable
fun RecentsScreen(
    calls: List<RecentCall>,
    granted: Boolean,
    onGrant: () -> Unit,
    onCall: (RecentCall) -> Unit,
    onOpen: (RecentCall) -> Unit,
    onDelete: (List<Long>) -> Unit = {},
    onAddContact: (String) -> Unit = {},
    verdictOf: (String) -> String? = { null },
    /** Rows swiped away and waiting for the undo snackbar to go. */
    hidden: Set<Long> = emptySet(),
    onSwipeDelete: (List<Long>) -> Unit = {},
    /** Blocking (default dialer only, BlockedNumberContract): null = not available. */
    blocked: ((String) -> Boolean)? = null,
    onBlock: (String, Boolean) -> Unit = { _, _ -> },
    /** G22: the SIM of each call, when the phone has two. */
    simLabel: (String?) -> String? = { null },
    now: Long = System.currentTimeMillis(),
) {
    if (!granted) return PermissionEmpty(stringResource(R.string.perm_call_log), onGrant)
    val c = BrainTheme.colors
    var missedOnly by remember { mutableStateOf(false) }
    val groups = remember(calls, missedOnly, hidden) {
        Recents.group((if (missedOnly) calls.filter { it.kind == RecentKind.MISSED } else calls).filter { it.id !in hidden })
    }
    val timeFmt = remember { DateFormat.getTimeInstance(DateFormat.SHORT) }
    val dateFmt = remember { DateFormat.getDateInstance(DateFormat.MEDIUM) }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 140.dp)) {
        item {
            Row(Modifier.padding(horizontal = 20.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                io.github.enricof64.eri.ui.components.BrainChip(stringResource(R.string.filter_all), !missedOnly, { missedOnly = false })
                io.github.enricof64.eri.ui.components.BrainChip(stringResource(R.string.filter_missed), missedOnly, { missedOnly = true }, dot = c.rose)
            }
        }
        var lastDay: Recents.Day? = null
        var lastDate: String? = null
        groups.forEach { g ->
            val day = Recents.day(g.first.atMillis, now)
            val date = dateFmt.format(Date(g.first.atMillis))
            if (day != lastDay || (day == Recents.Day.OLDER && date != lastDate)) {
                val label = when (day) { Recents.Day.TODAY -> "today"; Recents.Day.YESTERDAY -> "yesterday"; else -> date }
                item(key = "h-${g.first.id}") {
                    Overline(when (label) {
                        "today" -> stringResource(R.string.today)
                        "yesterday" -> stringResource(R.string.yesterday)
                        else -> label
                    }, Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp))
                }
                lastDay = day; lastDate = date
            }
            item(key = g.first.id) {
                val missed = g.first.kind == RecentKind.MISSED || g.first.kind == RecentKind.REJECTED
                var menu by remember { mutableStateOf(false) }
                val verdict = if (g.first.name == null) verdictOf(g.first.number) else null
                val swipe = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
                    if (v == SwipeToDismissBoxValue.EndToStart) { onSwipeDelete(g.ids); true } else false
                })
                SwipeToDismissBox(swipe, enableDismissFromStartToEnd = false, backgroundContent = {
                    // iPhone-style: red behind the row, «Elimina» on the right
                    Row(Modifier.fillMaxSize().background(c.rose).padding(horizontal = 24.dp),
                        horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.DeleteOutline, null, tint = c.bg)
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.delete_call), style = BrainType.label, color = c.bg)
                    }
                }) {
                Box(Modifier.background(c.bg)) {
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem(text = { Text(stringResource(R.string.delete_call)) }, onClick = { menu = false; onDelete(g.ids) })
                    if (g.first.name == null) DropdownMenuItem(text = { Text(stringResource(R.string.add_contact)) },
                        onClick = { menu = false; onAddContact(g.first.number) })
                    DropdownMenuItem(text = { Text(stringResource(R.string.details)) }, onClick = { menu = false; onOpen(g.first) })
                    blocked?.let { isB ->
                        val b = isB(g.first.number)
                        DropdownMenuItem(text = { Text(stringResource(if (b) R.string.unblock else R.string.block)) },
                            onClick = { menu = false; onBlock(g.first.number, !b) })
                    }
                }
                Row(
                    Modifier.fillMaxWidth().combinedClickable(onClick = { onCall(g.first) }, onLongClick = { menu = true })
                        .padding(horizontal = 20.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    ContactAvatar(g.title, 42.dp, originKey = g.title)
                    Column(Modifier.weight(1f)) {
                        Text(g.title + if (g.count > 1) "  (${g.count})" else "", style = BrainType.body, color = if (missed) c.rose else c.t1,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Icon(kindIcon(g.first.kind), null, tint = if (missed) c.rose else c.t3, modifier = Modifier.size(14.dp))
                            val meta = buildString {
                                append(timeFmt.format(Date(g.first.atMillis)))
                                if (g.first.durationSeconds > 0) append(" · ").append(Recents.duration(g.first.durationSeconds))
                                if (g.first.name != null) append(" · ").append(g.first.number)
                                simLabel(g.first.account)?.let { append(" · ").append(it) }
                            }
                            Text(meta, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        if (verdict == "spam" || verdict == "likely_spam") Text(stringResource(R.string.screen_likely_spam),
                            style = BrainType.meta, color = c.rose)
                    }
                    Box(Modifier.size(40.dp).clip(CircleShape).clickable { onOpen(g.first) }, contentAlignment = Alignment.Center) {
                        Icon(Icons.Outlined.Info, stringResource(R.string.details), tint = c.t2, modifier = Modifier.size(22.dp))
                    }
                }
                }
                }
            }
        }
        if (groups.isEmpty()) item { Text(stringResource(R.string.no_recents), style = BrainType.bodySmall, color = c.t3,
            modifier = Modifier.fillMaxWidth().padding(40.dp), textAlign = TextAlign.Center) }
    }
}

private fun kindIcon(k: RecentKind) = when (k) {
    RecentKind.INCOMING -> Icons.AutoMirrored.Rounded.CallReceived
    RecentKind.OUTGOING -> Icons.AutoMirrored.Rounded.CallMade
    RecentKind.MISSED -> Icons.AutoMirrored.Rounded.CallMissed
    RecentKind.REJECTED -> Icons.Rounded.CallEnd
    RecentKind.BLOCKED -> Icons.Rounded.Block
}

@Composable
fun ContactsScreen(
    contacts: List<PhoneContact>,
    granted: Boolean,
    onGrant: () -> Unit,
    channelOf: (PhoneContact) -> CallChannel,
    onOpen: (PhoneContact) -> Unit,
) {
    if (!granted) return PermissionEmpty(stringResource(R.string.perm_contacts), onGrant)
    val c = BrainTheme.colors
    var q by remember { mutableStateOf("") }
    val shown = remember(contacts, q) { T9.textSearch(q, contacts) }
    Column(Modifier.fillMaxSize()) {
        BrainSearchField(q, { q = it }, stringResource(R.string.search_contacts), Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 140.dp)) {
            var last: Char? = null
            shown.forEach { ct ->
                val letter = T9.fold(ct.name).firstOrNull()?.uppercaseChar()?.takeIf { it.isLetter() } ?: '#'
                if (letter != last && q.isBlank()) {
                    item(key = "l-$letter-${ct.id}") { Overline(letter.toString(), Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp)) }
                    last = letter
                }
                item(key = ct.id) {
                    Row(
                        Modifier.fillMaxWidth().clickable { onOpen(ct) }.padding(horizontal = 20.dp, vertical = 9.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        ContactAvatar(ct.name, 42.dp, photoUri = ct.photoUri, originKey = ct.name)
                        Text(ct.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        ChannelBadge(channelOf(ct))
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun FavouritesScreen(
    contacts: List<PhoneContact>,
    granted: Boolean,
    onGrant: () -> Unit,
    channelOf: (PhoneContact) -> CallChannel,
    onCall: (PhoneContact) -> Unit,
    onOpen: (PhoneContact) -> Unit,
) {
    if (!granted) return PermissionEmpty(stringResource(R.string.perm_contacts), onGrant)
    val c = BrainTheme.colors
    val favs = remember(contacts) { contacts.filter { it.starred } }
    if (favs.isEmpty()) {
        Text(stringResource(R.string.no_favourites), style = BrainType.bodySmall, color = c.t3, textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().padding(40.dp))
        return
    }
    LazyVerticalGrid(GridCells.Adaptive(104.dp), Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 140.dp)) {
        items(favs, key = { it.id }) { ct ->
            val ch = channelOf(ct)
            Column(
                Modifier.padding(6.dp).clip(RoundedCornerShape(22.dp)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(22.dp))
                    .combinedClickable(onClick = { onCall(ct) }, onLongClick = { onOpen(ct) }).padding(vertical = 14.dp, horizontal = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                ContactAvatar(ct.name, 60.dp, photoUri = ct.photoUri, originKey = ct.name)
                Text(ct.name.substringBefore(' '), style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    Icon(if (ch.isWhatsApp) Icons.AutoMirrored.Rounded.Chat else Icons.Rounded.Call, null,
                        tint = if (ch.isWhatsApp) c.aqua else c.t3, modifier = Modifier.size(12.dp))
                    Text(stringResource(channelShort(ch)), style = BrainType.navLabel, color = c.t3)
                }
            }
        }
    }
}


/**
 * The floating bottom pill (DESIGN.md §2): Preferiti · Recenti · **ERI orb, raised** ·
 * Tastiera · Contatti — the orb is the way to ERI (tap or long-press), not a tab. [selected]
 * and [onSelect] use [Tab]'s ordinal directly (FAVOURITES=0, RECENTS=1, KEYPAD=2, CONTACTS=3);
 * the orb sits visually between RECENTS and KEYPAD but is never one of them.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PhoneNavBar(
    selected: Int,
    missed: Int,
    onSelect: (Int) -> Unit,
    bottomInset: Dp,
    onOrbTap: () -> Unit,
    onOrbLongPress: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val tod = remember { io.github.enricof64.eri.ui.theme.TimeOfDay.now() }
    val left = listOf(
        Triple(R.string.tab_favourites, Icons.Rounded.StarBorder, Icons.Rounded.Star),
        Triple(R.string.tab_recents, Icons.Outlined.AccessTime, Icons.Rounded.AccessTime),
    )
    val right = listOf(
        Triple(R.string.tab_keypad, Icons.Outlined.Dialpad, Icons.Rounded.Dialpad),
        Triple(R.string.tab_contacts, Icons.Rounded.PersonOutline, Icons.Rounded.Person),
    )
    val eri = stringResource(R.string.talk_to_eri)
    Box(modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, bottom = 18.dp + bottomInset)) {
        Row(
            Modifier.fillMaxWidth().height(66.dp).clip(RoundedCornerShape(33.dp)).background(c.glass)
                .border(1.dp, c.line2, RoundedCornerShape(33.dp)).padding(horizontal = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            left.forEachIndexed { i, (label, icon, on) -> PhoneNavItem(label, icon, on, i == selected, if (i == 1) missed else 0, Modifier.weight(1f)) { onSelect(i) } }
            Spacer(Modifier.width(62.dp))
            right.forEachIndexed { i, (label, icon, on) ->
                val idx = left.size + i
                PhoneNavItem(label, icon, on, idx == selected, 0, Modifier.weight(1f)) { onSelect(idx) }
            }
        }
        Box(
            Modifier.align(Alignment.TopCenter).offset(y = (-24).dp).size(62.dp).clip(CircleShape)
                .combinedClickable(onClick = onOrbTap, onLongClick = onOrbLongPress)
                .semantics { contentDescription = eri },
            contentAlignment = Alignment.Center,
        ) {
            io.github.enricof64.eri.ui.components.EriOrb(
                size = 62.dp,
                style = io.github.enricof64.eri.ui.components.OrbStyle(core = 0.6f, halo = true, bias = tod.bias),
            )
        }
    }
}

@Composable
private fun PhoneNavItem(
    label: Int, icon: androidx.compose.ui.graphics.vector.ImageVector, selectedIcon: androidx.compose.ui.graphics.vector.ImageVector,
    selected: Boolean, badge: Int, modifier: Modifier, onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    Column(
        modifier.clip(RoundedCornerShape(16.dp)).clickable { onClick() }.padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Box {
            Icon(if (selected) selectedIcon else icon, null, tint = if (selected) c.t1 else c.t3, modifier = Modifier.size(23.dp))
            if (badge > 0) io.github.enricof64.eri.ui.components.BrainBadge(badge,
                Modifier.align(Alignment.TopEnd).padding(start = 14.dp), height = 16.dp, color = c.rose)
        }
        Text(stringResource(label), style = BrainType.navLabel, color = if (selected) c.t1 else c.t3, maxLines = 1)
    }
}
