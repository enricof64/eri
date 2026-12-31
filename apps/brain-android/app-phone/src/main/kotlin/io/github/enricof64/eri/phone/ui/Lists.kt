// SPDX-License-Identifier: MPL-2.0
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
import androidx.compose.foundation.layout.displayCutoutPadding
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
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
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AccessTime
import androidx.compose.material.icons.rounded.Dialpad
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.PersonOutline
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Tune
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
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.foundation.layout.wrapContentHeight
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentGroup
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainDashedEmpty
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.dashedOutline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import java.text.DateFormat
import java.util.Date
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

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
            BrainButton(stringResource(Res.string.grant), onGrant)
        }
    }
}

/** One calendar day's worth of [RecentGroup]s, with the header already resolved to a display label. */
private data class RecentBucket(val dateKey: String, val day: Recents.Day, val sampleMillis: Long, val groups: List<RecentGroup>)

@Composable
fun RecentsScreen(
    calls: List<RecentCall>,
    granted: Boolean,
    onGrant: () -> Unit,
    onCall: (RecentCall) -> Unit,
    onOpen: (RecentCall) -> Unit,
    onDelete: (List<Long>) -> Unit = {},
    onAddContact: (String) -> Unit = {},
    onAddToExisting: ((String) -> Unit)? = null,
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
    /**
     * Fold open (DESIGN.md §4): a row only selects (highlighted on s2) instead of calling — the
     * real "Chiama" lives in the restyled «Scheda contatto» (`ContactScheda.kt`, stage 4) that
     * [onOpen] opens: on a wide screen this both selects the row (`PhoneApp.kt` renders the
     * Scheda in the right-hand pane for the selected id) and, on a narrow one, opens it full
     * screen.
     */
    wide: Boolean = false,
    selectedId: Long? = null,
    onSelect: (Long) -> Unit = {},
    /** Optional «Calling…» chip with a 2 s undo before a tap places the call. Off by default: a tap calls at once. */
    confirmCall: Boolean = false,
) {
    if (!granted) return PermissionEmpty(stringResource(Res.string.perm_call_log), onGrant)
    val c = BrainTheme.colors
    var missedOnly by remember { mutableStateOf(false) }
    // the missed-call notification opens Recenti already on «Perse»
    val askMissed by RecentsFilterRequest.missedOnly.collectAsState()
    LaunchedEffect(askMissed) { if (askMissed) { missedOnly = true; RecentsFilterRequest.missedOnly.value = false } }
    val groups = remember(calls, missedOnly, hidden) {
        Recents.group((if (missedOnly) calls.filter { it.kind == RecentKind.MISSED } else calls).filter { it.id !in hidden })
    }
    val timeFmt = remember { DateFormat.getTimeInstance(DateFormat.SHORT) }
    val dateFmt = remember { DateFormat.getDateInstance(DateFormat.MEDIUM) }
    val buckets = remember(groups, now) {
        val out = ArrayList<RecentBucket>()
        groups.forEach { g ->
            val day = Recents.day(g.first.atMillis, now)
            val dateKey = dateFmt.format(Date(g.first.atMillis)) // unique per calendar day, locale-stable enough for a grouping key
            val last = out.lastOrNull()
            if (last != null && last.dateKey == dateKey) out[out.lastIndex] = last.copy(groups = last.groups + g)
            else out += RecentBucket(dateKey, day, g.first.atMillis, listOf(g))
        }
        out
    }
    // DESIGN.md §4: the Fold's `wide` list pane has no floating pill under it any more (it moved
    // into PhoneNavRail, PhoneApp.kt), so the pill's 140dp clearance would just be dead space —
    // trimmed to the plain breathing room Impostazioni's own list already uses (40dp).
    var pending by remember { mutableStateOf<RecentCall?>(null) }
    LaunchedEffect(pending) {
        val p = pending ?: return@LaunchedEffect
        kotlinx.coroutines.delay(io.github.enricof64.eri.phone.domain.CallConfirm.UNDO_MS)
        pending = null
        onCall(p)
    }
    Box(Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, top = 0.dp, end = 16.dp, bottom = if (wide) 40.dp else 140.dp)) {
        item(key = "filters") {
            Row(Modifier.padding(horizontal = 4.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                io.github.enricof64.eri.ui.components.BrainChip(stringResource(Res.string.filter_all), !missedOnly, { missedOnly = false })
                io.github.enricof64.eri.ui.components.BrainChip(stringResource(Res.string.filter_missed), missedOnly, { missedOnly = true }, dot = c.rose)
            }
        }
        buckets.forEach { bucket ->
            item(key = "h-${bucket.dateKey}") {
                val label = when (bucket.day) {
                    Recents.Day.TODAY -> stringResource(Res.string.today)
                    Recents.Day.YESTERDAY -> stringResource(Res.string.yesterday)
                    Recents.Day.THIS_WEEK -> Recents.weekdayName(bucket.sampleMillis)
                    Recents.Day.OLDER -> bucket.dateKey
                }
                Overline(label, Modifier.padding(start = 4.dp, top = 14.dp, bottom = 6.dp))
            }
            item(key = "c-${bucket.dateKey}") {
                // Card: s1, 1dp `line` border, radius `Radii.tile` (20dp per DESIGN.md §1)
                val shape = RoundedCornerShape(io.github.enricof64.eri.ui.theme.Radii.tile)
                Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)) {
                    bucket.groups.forEachIndexed { i, g ->
                        key(g.first.id) {
                            RecentRow(
                                g = g, verdict = if (g.first.name == null) verdictOf(g.first.number) else null,
                                timeFmt = timeFmt, simLabel = simLabel,
                                wide = wide, selected = wide && selectedId == g.first.id,
                                onCall = { if (io.github.enricof64.eri.phone.domain.CallConfirm.deferred(confirmCall)) pending = g.first else onCall(g.first) },
                                onSelect = { onSelect(g.first.id); onOpen(g.first) },
                                onOpen = { onOpen(g.first) }, onDelete = { onDelete(g.ids) },
                                onAddContact = { onAddContact(g.first.number) },
                                onAddToExisting = onAddToExisting?.let { f -> { f(g.first.number) } },
                                onSwipeDelete = { onSwipeDelete(g.ids) },
                                blocked = blocked, onBlock = onBlock,
                            )
                        }
                        if (i < bucket.groups.lastIndex) HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
                    }
                }
            }
        }
        if (groups.isEmpty()) item { Text(stringResource(Res.string.no_recents), style = BrainType.bodySmall, color = c.t3,
            modifier = Modifier.fillMaxWidth().padding(40.dp), textAlign = TextAlign.Center) }
    }
    pending?.let { p ->
        val label = stringResource(R.string.calling_chip, p.name ?: p.number)
        Row(
            Modifier.align(Alignment.BottomCenter).padding(bottom = if (wide) 16.dp else 120.dp, start = 16.dp, end = 16.dp)
                .clip(CircleShape).background(c.t1).padding(start = 18.dp).semantics { liveRegion = androidx.compose.ui.semantics.LiveRegionMode.Polite },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(label, style = BrainType.label, color = c.bg, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
            Text(stringResource(R.string.calling_undo), style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = c.bg,
                modifier = Modifier.heightIn(min = 48.dp).clickable(role = Role.Button) { pending = null }.wrapContentHeight(Alignment.CenterVertically).padding(horizontal = 16.dp))
        }
    }
    }
}

/** One row of a day's card (DESIGN.md §3): avatar, name + "×N", direction icon + mono metadata, ⓘ. */
@Composable
private fun RecentRow(
    g: RecentGroup,
    verdict: String?,
    timeFmt: DateFormat,
    simLabel: (String?) -> String?,
    wide: Boolean,
    selected: Boolean,
    onCall: () -> Unit,
    onSelect: () -> Unit,
    onOpen: () -> Unit,
    onDelete: () -> Unit,
    onAddContact: () -> Unit,
    onAddToExisting: (() -> Unit)?,
    onSwipeDelete: () -> Unit,
    blocked: ((String) -> Boolean)?,
    onBlock: (String, Boolean) -> Unit,
) {
    val c = BrainTheme.colors
    val waLabel = stringResource(Res.string.wa_missed_label)
    val waVideoLabel = stringResource(Res.string.wa_video_label)
    val missed = g.first.kind == RecentKind.MISSED || g.first.kind == RecentKind.REJECTED
    // DESIGN.md §3 "unknown numbers": driven by the existing lookup verdict, only for numbers with no cached name
    val spam = g.first.name == null && (verdict == "spam" || verdict == "likely_spam")
    var menu by remember { mutableStateOf(false) }
    // TalkBack: a tap dials at once and the long-press menu is invisible, so both are announced
    val callLabel = if (wide) null else stringResource(Res.string.recents_call_action, g.title)
    val moreLabel = stringResource(Res.string.recents_more_actions)
    val deleteText = stringResource(Res.string.delete_call)
    val detailsText = stringResource(Res.string.details)
    val swipe = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        if (v == SwipeToDismissBoxValue.EndToStart) { onSwipeDelete(); true } else false
    })
    SwipeToDismissBox(swipe, enableDismissFromStartToEnd = false, backgroundContent = {
        // iPhone-style: red behind the row, «Elimina» on the right
        Row(Modifier.fillMaxSize().background(c.rose).padding(horizontal = 24.dp),
            horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.DeleteOutline, null, tint = c.bg)
            Spacer(Modifier.width(8.dp))
            Text(stringResource(Res.string.delete_call), style = BrainType.label, color = c.bg)
        }
    }) {
        Box(Modifier.background(if (selected) c.s2 else c.s1)) {
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem(text = { Text(stringResource(Res.string.delete_call)) }, onClick = { menu = false; onDelete() })
                if (g.first.name == null) DropdownMenuItem(text = { Text(stringResource(Res.string.add_contact)) },
                    onClick = { menu = false; onAddContact() })
                if (g.first.name == null && onAddToExisting != null) DropdownMenuItem(text = { Text(stringResource(Res.string.add_to_existing)) },
                    onClick = { menu = false; onAddToExisting() })
                DropdownMenuItem(text = { Text(stringResource(Res.string.details)) }, onClick = { menu = false; onOpen() })
                blocked?.let { isB ->
                    val b = isB(g.first.number)
                    DropdownMenuItem(text = { Text(stringResource(if (b) R.string.unblock else R.string.block)) },
                        onClick = { menu = false; onBlock(g.first.number, !b) })
                }
            }
            Row(
                Modifier.fillMaxWidth()
                    .semantics {
                        customActions = listOf(
                            CustomAccessibilityAction(detailsText) { onOpen(); true },
                            CustomAccessibilityAction(deleteText) { onDelete(); true },
                        )
                    }
                    .combinedClickable(onClickLabel = callLabel, onLongClickLabel = moreLabel, onClick = { if (wide) onSelect() else onCall() }, onLongClick = { menu = true })
                    .heightIn(min = 56.dp).padding(horizontal = 20.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                if (spam) SpamAvatar(40.dp) else ContactAvatar(g.title, 40.dp, originKey = g.title, flat = true)
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(g.title, style = BrainType.body.copy(fontWeight = FontWeight.Medium, fontSize = 15.sp),
                            color = if (missed) c.rose else c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                        // mono "×2", not "(2)" — DESIGN.md §3
                        if (g.count > 1) Text("×${g.count}", style = BrainType.caption, color = c.t3)
                    }
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Icon(kindIcon(g.first.kind), null, tint = kindColor(g.first.kind, c), modifier = Modifier.size(14.dp))
                        // the channel as a second icon (the metadata text also says «WhatsApp»): never colour alone
                        if (g.first.source != null) Icon(Icons.AutoMirrored.Rounded.Chat, null, tint = c.t3, modifier = Modifier.size(14.dp))
                        val meta = buildString {
                            append(timeFmt.format(Date(g.first.atMillis)))
                            if (g.first.durationSeconds > 0) append(" · ").append(Recents.duration(g.first.durationSeconds))
                            if (g.first.name != null && g.first.number.isNotBlank()) append(" · ").append(g.first.number)
                            simLabel(g.first.account)?.let { append(" · ").append(it) }
                            if (g.first.source != null) append(" · ").append(if (g.first.video) waVideoLabel else waLabel)
                            // NOTE: the design spec's example metadata also shows the call's channel
                            // ("WhatsApp") and the number's country ("FR"). Neither is in RecentCall
                            // today — WhatsApp calls don't reach CallLog and there is no country/region
                            // helper (PhoneNumbers.kt deliberately skips libphonenumber). Not wired; see PR.
                        }
                        Text(meta, style = BrainType.listMeta, color = c.t3, maxLines = if (g.first.source != null) 2 else 1, overflow = TextOverflow.Ellipsis)
                    }
                    if (spam) Text(stringResource(Res.string.screen_likely_spam), style = BrainType.caption, color = c.rose)
                }
                Box(Modifier.size(44.dp).clip(CircleShape).clickable { onOpen() }, contentAlignment = Alignment.Center) {
                    Icon(Icons.Outlined.Info, stringResource(Res.string.details), tint = c.t2, modifier = Modifier.size(20.dp))
                }
            }
        }
    }
}

/** DESIGN.md §3 "unknown numbers": the "!" avatar in rose, replacing initials when a number with no cached name is flagged by the existing lookup. */
@Composable
private fun SpamAvatar(size: Dp) {
    val c = BrainTheme.colors
    Box(Modifier.size(size).clip(CircleShape).background(c.rose.copy(alpha = 0.22f).compositeOver(c.s1)), contentAlignment = Alignment.Center) {
        Text("!", style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = c.rose)
    }
}

/** Not `private`: the Scheda's own «Ultime chiamate» (ContactScheda.kt) reuses it, same package. */
internal fun kindIcon(k: RecentKind) = when (k) {
    RecentKind.INCOMING -> Icons.AutoMirrored.Rounded.CallReceived
    RecentKind.OUTGOING -> Icons.AutoMirrored.Rounded.CallMade
    RecentKind.MISSED -> Icons.AutoMirrored.Rounded.CallMissed
    RecentKind.REJECTED -> Icons.Rounded.CallEnd
    RecentKind.BLOCKED -> Icons.Rounded.Block
}

/** DESIGN.md §3: received = aqua, outgoing = t3, missed = rose. Rejected follows missed; blocked (unspecified) stays neutral t3. */
internal fun kindColor(k: RecentKind, c: io.github.enricof64.eri.ui.theme.BrainPalette) = when (k) {
    RecentKind.INCOMING -> c.aqua
    RecentKind.MISSED, RecentKind.REJECTED -> c.rose
    RecentKind.OUTGOING, RecentKind.BLOCKED -> c.t3
}

/** One letter's worth of contacts, in display order. "#" groups names with no leading letter. */
private data class ContactBucket(val letter: String, val contacts: List<PhoneContact>)

@Composable
fun ContactsScreen(
    contacts: List<PhoneContact>,
    granted: Boolean,
    onGrant: () -> Unit,
    channelOf: (PhoneContact) -> CallChannel,
    onOpen: (PhoneContact) -> Unit,
    /**
     * Fold open (DESIGN.md §4, same pattern as Recenti in stage 2): a row only selects
     * (highlighted on s2) — the restyled «Scheda contatto» (`ContactScheda.kt`, stage 4) that
     * [onOpen] opens shows in the right-hand pane (`PhoneApp.kt`) when the row's id is selected.
     */
    wide: Boolean = false,
    selectedId: Long? = null,
    onSelect: (Long) -> Unit = {},
) {
    if (!granted) return PermissionEmpty(stringResource(Res.string.perm_contacts), onGrant)
    val c = BrainTheme.colors
    var q by remember { mutableStateOf("") }
    // T9.textSearch already matches a query against both the name and the numbers (digits-only
    // query parts are checked against c.numbers) — DESIGN.md §3's "name and number" filter needed
    // no change here, only reuse; see T9Test.textSearchByWordPrefixAndDigits.
    val shown = remember(contacts, q) { T9.textSearch(q, contacts) }
    // Letter cards only while browsing: while searching the handful of matches are shown as one
    // card, unlabelled, same as the old flat list did (`last != letter && q.isBlank()`).
    val grouped = q.isBlank()
    val buckets = remember(shown, grouped) {
        if (!grouped) {
            // No empty card on a search with zero matches — just the "no match" line below.
            if (shown.isEmpty()) emptyList() else listOf(ContactBucket("", shown))
        } else {
            val out = LinkedHashMap<String, MutableList<PhoneContact>>()
            shown.forEach { ct ->
                val letter = (T9.fold(ct.name).firstOrNull()?.uppercaseChar()?.takeIf { it.isLetter() } ?: '#').toString()
                out.getOrPut(letter) { mutableListOf() } += ct
            }
            out.map { (letter, list) -> ContactBucket(letter, list) }
        }
    }
    Column(Modifier.fillMaxSize()) {
        BrainSearchField(q, { q = it }, stringResource(Res.string.search_contacts), Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
        // Same trim as RecentsScreen above: no floating pill under the Fold's list pane any more.
        val listState = androidx.compose.foundation.lazy.rememberLazyListState()
        val scrubScope = rememberCoroutineScope()
        val showScrub = grouped && ContactScrub.worthShowing(buckets.size)
        Box(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = if (wide) 40.dp else 140.dp)) {
            buckets.forEach { bucket ->
                if (grouped) item(key = "l-${bucket.letter}") {
                    Overline(bucket.letter, Modifier.padding(start = 4.dp, top = 14.dp, bottom = 6.dp))
                }
                item(key = "c-${bucket.letter.ifEmpty { "search" }}") {
                    // Card: s1, 1dp `line` border, radius `Radii.tile` (20dp per DESIGN.md §1) — same card styling as Recenti's day-groups.
                    // Note: unlike the old per-row LazyColumn items, every contact of one letter composes
                    // together as a single item (needed for the shared card background/border). Fine at
                    // phone-address-book size; would want per-row items again if a letter ever got huge.
                    val shape = RoundedCornerShape(io.github.enricof64.eri.ui.theme.Radii.tile)
                    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)) {
                        bucket.contacts.forEachIndexed { i, ct ->
                            key(ct.id) {
                                ContactRow(ct, channelOf(ct), wide = wide, selected = wide && selectedId == ct.id,
                                    onClick = { if (wide) onSelect(ct.id); onOpen(ct) })
                            }
                            if (i < bucket.contacts.lastIndex) HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
                        }
                    }
                }
            }
            // Only a search can empty this list today (an address book with zero contacts was
            // already blank before this PR, with no message — keep that, don't invent one).
            if (shown.isEmpty() && q.isNotBlank()) item { Text(stringResource(Res.string.no_contacts_found), style = BrainType.bodySmall, color = c.t3,
                modifier = Modifier.fillMaxWidth().padding(40.dp), textAlign = TextAlign.Center) }
        }
        // each letter group is two list items (header + card): jump to the header
        if (showScrub) ContactScrubber(buckets.map { it.letter }, { i -> scrubScope.launch { listState.scrollToItem(i * 2) } },
            Modifier.fillMaxSize().padding(vertical = 24.dp))
        }
    }
}

/**
 * One row of a letter card (DESIGN.md §3): flat avatar, name, and the channel badge that was
 * already here (kept — it's existing behaviour, not something §3 asked to add or remove). Two
 * things in the spec's row are not rendered, not invented:
 * - relation/role: [PhoneContact] (what this list is built from) carries no such field — only the
 *   per-contact [io.github.enricof64.eri.phone.domain.ContactView] loaded for the detail sheet has
 *   `relations`, and loading the full address-book row set for every contact just to show this list
 *   would be a data-sourcing change, out of scope for a UI-only restyle.
 * - the lilac "ERI knows about them" dot: a Brain caller card (with its own `relation`) DOES exist
 *   — `PhoneViewModel.brainFor`/`brainOf`, already used on the keypad — but by design (PhoneProvider's
 *   own §189.5 comment: "the Brain is asked about ONE number, the one on screen") it is a one-shot
 *   network call per number, not a bulk flag. Firing it for every row of the whole address book the
 *   moment this tab opens would be a data-sourcing change (new network calls, numbers leaving the
 *   phone for ones that are not on screen) that a UI-only restyle has no business making, and reading
 *   only whatever happens to already be cached from past lookups would give an inconsistent, partial
 *   dot — the fake heuristic the brief explicitly rules out. Not wired; a real fix needs a bulk
 *   "does the Brain know about this contact" signal from brain-assist, which does not exist today.
 */
@Composable
private fun ContactRow(
    ct: PhoneContact,
    channel: CallChannel,
    wide: Boolean,
    selected: Boolean,
    onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().background(if (selected) c.s2 else c.s1).clickable { onClick() }
            .heightIn(min = 56.dp).padding(horizontal = 20.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        ContactAvatar(ct.name, 40.dp, photoUri = ct.photoUri, originKey = ct.name, flat = true)
        // Same name style as Recenti's row (15/500), not the plain default body text.
        Text(ct.name, style = BrainType.body.copy(fontWeight = FontWeight.Medium, fontSize = 15.sp), color = c.t1,
            modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        ChannelBadge(channel)
    }
}

/**
 * Preferiti, phone layout (DESIGN.md §3): a fixed 3-column grid of cards, a 64dp avatar and the
 * channel (WhatsApp/Rete) in mono 11sp with an icon, tap-to-call (reusing stage 4/5's channel
 * preference — [onCall] passes a null [CallChannel], same as the old screen did, so
 * `PhoneViewModel.call` resolves the stored "Via" choice itself). Long-press still opens the
 * Scheda (pre-existing secondary gesture, kept — not something §3 asked to add or remove, and
 * the only way to reach it from this grid without leaving the tab). The trailing cell is the
 * dashed "Aggiungi" tile (§3): no in-app contact picker exists today (`no_favourites`'s own hint
 * is "star a contact in the Contacts app"), so it hands off to the Contatti tab, consistent with
 * that existing flow — see `onAdd` at the `PhoneApp.kt` call site.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun FavouritesScreen(
    contacts: List<PhoneContact>,
    granted: Boolean,
    onGrant: () -> Unit,
    channelOf: (PhoneContact) -> CallChannel,
    onCall: (PhoneContact) -> Unit,
    onOpen: (PhoneContact) -> Unit,
    onAdd: () -> Unit,
    /** Long-press menu «Togli dai preferiti»; null = long-press just opens the Scheda, as before. */
    onRemove: ((PhoneContact) -> Unit)? = null,
    /** The pinned assistant row: its name (the cached `/v1/me` one, null = default) and the tap that starts the voice call. */
    assistantName: String? = null,
    onAssistant: () -> Unit = {},
) {
    // The assistant row needs no contacts permission: it is pinned even before the address book is allowed.
    if (!granted) return Column(Modifier.fillMaxSize()) {
        AssistantRow(AssistantFavourite.displayName(assistantName), onAssistant, Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
        PermissionEmpty(stringResource(Res.string.perm_contacts), onGrant)
    }
    val c = BrainTheme.colors
    val favs = remember(contacts) { contacts.filter { it.starred } }
    val aName = AssistantFavourite.displayName(assistantName)
    LazyVerticalGrid(GridCells.Fixed(3), Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 140.dp)) {
        // The hint spans the row above the Aggiungi tile instead of replacing the grid outright
        // (the old screen's early-return did that) — an empty Preferiti must still show the one
        // way to fill it, not just a sentence with no grid underneath.
        // Pinned, not removable, always the first cell (AssistantFavourite.items): never part of `favs`.
        item(key = AssistantFavourite.ROW_KEY) { AssistantTile(aName, onAssistant) }
        if (favs.isEmpty()) item(key = "hint", span = { GridItemSpan(maxLineSpan) }) {
            Text(stringResource(Res.string.no_favourites), style = BrainType.bodySmall, color = c.t3, textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 24.dp))
        }
        items(favs, key = { it.id }) { ct -> FavouriteCard(ct, channelOf(ct), onClick = { onCall(ct) }, onLongClick = { onOpen(ct) }, onRemove = onRemove?.let { r -> { r(ct) } }) }
        item(key = "add") { FavouriteAddTile(onAdd) }
    }
}

/** Every Preferiti tile (cards and the Aggiungi tile) has this height and the full grid-cell width. */
private val FAV_TILE_HEIGHT = 172.dp

/** One Preferiti card (DESIGN.md §3): avatar 64dp, first name, channel in mono 11sp + icon. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FavouriteCard(ct: PhoneContact, channel: CallChannel, onClick: () -> Unit, onLongClick: () -> Unit, onRemove: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    var menu by remember { mutableStateOf(false) }
    Box(Modifier.fillMaxWidth()) {
    Column(
        Modifier.fillMaxWidth().height(FAV_TILE_HEIGHT).padding(6.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .combinedClickable(onClick = onClick, onLongClick = { if (onRemove != null) menu = true else onLongClick() }).padding(vertical = 14.dp, horizontal = 4.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterVertically),
    ) {
        ContactAvatar(ct.name, 64.dp, photoUri = ct.photoUri, originKey = ct.name, flat = true)
        Text(ct.name.substringBefore(' '), style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            // Monochrome (DESIGN.md §1): colour only from the orb, so the WhatsApp icon no longer
            // tints aqua here the way `ChannelBadge` still does elsewhere — a deliberate, scoped
            // deviation from the pre-restyle look, not an oversight.
            Icon(if (channel.isWhatsApp) Icons.AutoMirrored.Rounded.Chat else Icons.Rounded.Call, null,
                tint = c.t3, modifier = Modifier.size(12.dp))
            Text(stringResource(channelShort(channel)), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1)
        }
        // WHICH number the card calls (the favourite number of the contact, mobile unless the person chose another)
        // Single line, smaller for long international numbers so the card never grows to fit it.
        ct.numbers.firstOrNull()?.let { Text(it, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis) }
    }
    if (onRemove != null) androidx.compose.material3.DropdownMenu(menu, { menu = false }) {
        androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.open)) }, onClick = { menu = false; onLongClick() })
        androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(R.string.unstar)) }, onClick = { menu = false; onRemove() })
    }
    }
}

/** The pinned assistant cell of the phone grid: same card geometry as [FavouriteCard], the ERI orb instead of a photo. */
@Composable
private fun AssistantTile(name: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val label = AssistantNames.isolate(name)
    val cd = androidx.compose.ui.res.stringResource(R.string.assistant_call_cd, label)
    Column(
        Modifier.fillMaxWidth().height(FAV_TILE_HEIGHT).padding(6.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(onClickLabel = cd, role = Role.Button, onClick = onClick).semantics { contentDescription = cd }
            .padding(vertical = 14.dp, horizontal = 4.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterVertically),
    ) {
        EriOrb(size = 64.dp, animate = false)
        Text(label, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Icon(Icons.Rounded.Call, null, tint = c.t3, modifier = Modifier.size(12.dp))
            Text(stringResource(R.string.assistant_call_label), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1)
        }
    }
}

/** The pinned assistant row (Fold list pane, keypad search, no-permission state): orb, name, «voice call». */
@Composable
internal fun AssistantRow(name: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val label = AssistantNames.isolate(name)
    val cd = androidx.compose.ui.res.stringResource(R.string.assistant_call_cd, label)
    Row(
        modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(onClickLabel = cd, role = Role.Button, onClick = onClick).semantics { contentDescription = cd }
            .heightIn(min = 56.dp).padding(horizontal = 20.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        EriOrb(size = 40.dp, animate = false)
        Text(label, style = BrainType.body.copy(fontWeight = FontWeight.Medium, fontSize = 15.sp), color = c.t1,
            modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        Icon(Icons.Rounded.Call, null, tint = c.t3, modifier = Modifier.size(18.dp))
    }
}

/** The trailing "Aggiungi" cell (DESIGN.md §3): same card geometry as [FavouriteCard], dashed. */
@Composable
private fun FavouriteAddTile(onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().height(FAV_TILE_HEIGHT).padding(6.dp).clip(RoundedCornerShape(Radii.tile)).dashedOutline(c.line2, Radii.tile)
            .clickable(onClick = onClick, role = Role.Button).padding(vertical = 14.dp, horizontal = 4.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterVertically),
    ) {
        Box(Modifier.size(64.dp).clip(CircleShape).border(1.5.dp, c.line2, CircleShape), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Add, null, tint = c.t2, modifier = Modifier.size(26.dp))
        }
        Text(stringResource(Res.string.add_favourite), style = BrainType.label, color = c.t2, maxLines = 1)
    }
}

/**
 * Preferiti, Fold list pane (DESIGN.md §4: "Preferiti: shows only favourites"). On the Fold this
 * tab is NOT the phone's 3-column grid — the same single-column row list as Recenti/Contatti,
 * filtered to favourites, where a tap selects (the Scheda opens in the detail pane next to it)
 * rather than calling directly. A deliberate, spec-driven split between phone and Fold, not an
 * inconsistency: see `PhoneApp.kt`'s `wideDetailTab`.
 */
@Composable
fun FavouritesListScreen(
    contacts: List<PhoneContact>,
    granted: Boolean,
    onGrant: () -> Unit,
    channelOf: (PhoneContact) -> CallChannel,
    onOpen: (PhoneContact) -> Unit,
    wide: Boolean = false,
    selectedId: Long? = null,
    onSelect: (Long) -> Unit = {},
    /** The pinned assistant row (see [FavouritesScreen]). */
    assistantName: String? = null,
    onAssistant: () -> Unit = {},
) {
    val c = BrainTheme.colors
    val aName = AssistantFavourite.displayName(assistantName)
    if (!granted) return Column(Modifier.fillMaxSize()) {
        AssistantRow(aName, onAssistant, Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
        PermissionEmpty(stringResource(Res.string.perm_contacts), onGrant)
    }
    val favs = remember(contacts) { contacts.filter { it.starred } }
    if (favs.isEmpty()) {
        Column(Modifier.fillMaxSize()) {
            AssistantRow(aName, onAssistant, Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
            Text(stringResource(Res.string.no_favourites), style = BrainType.bodySmall, color = c.t3, textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(40.dp))
        }
        return
    }
    // FavouritesListScreen is the Fold-only list pane (always `wide`): same trim as Recenti/Contatti.
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = if (wide) 40.dp else 140.dp)) {
        item(key = AssistantFavourite.ROW_KEY) { AssistantRow(aName, onAssistant, Modifier.padding(bottom = 8.dp)) }
        item(key = "favs") {
            val shape = RoundedCornerShape(Radii.tile)
            Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)) {
                favs.forEachIndexed { i, ct ->
                    key(ct.id) {
                        ContactRow(ct, channelOf(ct), wide = wide, selected = wide && selectedId == ct.id,
                            onClick = { if (wide) onSelect(ct.id); onOpen(ct) })
                    }
                    if (i < favs.lastIndex) HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
                }
            }
        }
    }
}

/**
 * Fold open (DESIGN.md §4): the left-hand NavigationRail — 84dp wide, the ERI orb at 52dp
 * (talk to ERI, same tap/long-press as [PhoneNavBar]'s raised orb), the 4 destinations as
 * 68×60dp items with the selected one on `s2`, and `tune` at the bottom. Stage 1 (shell/nav,
 * #202) explicitly deferred "the Fold ≥840dp layout" and no stage since built it — every tab
 * kept rendering [PhoneNavBar]'s floating pill underneath its own wide list+detail split. This
 * is that missing shell piece: `PhoneApp.kt` now renders this instead of the pill whenever
 * `wide`, never both.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PhoneNavRail(
    selected: Int,
    missed: Int,
    settingsOpen: Boolean,
    onSelect: (Int) -> Unit,
    onOrbTap: () -> Unit,
    onOrbLongPress: () -> Unit,
    onTune: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val tod = remember { io.github.enricof64.eri.ui.theme.TimeOfDay.now() }
    val items = listOf(
        Triple(R.string.tab_favourites, Icons.Rounded.StarBorder, Icons.Rounded.Star),
        Triple(R.string.tab_recents, Icons.Outlined.AccessTime, Icons.Rounded.AccessTime),
        Triple(R.string.tab_keypad, Icons.Outlined.Dialpad, Icons.Rounded.Dialpad),
        Triple(R.string.tab_contacts, Icons.Rounded.PersonOutline, Icons.Rounded.Person),
    )
    val eri = stringResource(Res.string.talk_to_eri, assistantLabel())
    Column(
        modifier.width(84.dp).fillMaxHeight().background(c.bg)
            .displayCutoutPadding().statusBarsPadding().navigationBarsPadding()
            .padding(top = 16.dp, bottom = 16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            Modifier.size(52.dp).clip(CircleShape)
                .combinedClickable(onClick = onOrbTap, onLongClick = onOrbLongPress)
                .semantics { contentDescription = eri },
            contentAlignment = Alignment.Center,
        ) {
            io.github.enricof64.eri.ui.components.EriOrb(
                size = 52.dp,
                style = io.github.enricof64.eri.ui.components.OrbStyle(core = 0.6f, halo = true, bias = tod.bias),
            )
        }
        Spacer(Modifier.height(20.dp))
        items.forEachIndexed { i, (label, icon, on) ->
            PhoneNavRailItem(label, icon, on, !settingsOpen && i == selected, if (i == 1) missed else 0) { onSelect(i) }
        }
        Spacer(Modifier.weight(1f))
        // Tune highlighted on `s2` while Impostazioni is open — the rail's own way back out is
        // tapping a destination, so its "current page" indicator needs to move here too.
        Box(
            Modifier.size(44.dp).clip(CircleShape).then(if (settingsOpen) Modifier.background(c.s2) else Modifier),
            contentAlignment = Alignment.Center,
        ) { io.github.enricof64.eri.ui.components.BrainOutlineIconButton(Icons.Rounded.Tune, stringResource(Res.string.open_settings), onTune, size = 40.dp) }
    }
}

@Composable
private fun PhoneNavRailItem(
    label: Int, icon: androidx.compose.ui.graphics.vector.ImageVector, selectedIcon: androidx.compose.ui.graphics.vector.ImageVector,
    selected: Boolean, badge: Int, onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    Column(
        Modifier.width(68.dp).heightIn(min = 60.dp).clip(RoundedCornerShape(16.dp))
            .then(if (selected) Modifier.background(c.s2) else Modifier)
            .clickable(role = Role.Tab, onClick = onClick).semantics { this.selected = selected }.padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Box {
            Icon(if (selected) selectedIcon else icon, null, tint = if (selected) c.t1 else c.t3, modifier = Modifier.size(22.dp))
            if (badge > 0) io.github.enricof64.eri.ui.components.BrainBadge(badge,
                Modifier.align(Alignment.TopEnd).padding(start = 14.dp), height = 16.dp, color = c.rose)
        }
        NavLabel(stringResource(label), if (selected) c.t1 else c.t3)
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
    val eri = stringResource(Res.string.talk_to_eri, assistantLabel())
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
        modifier.clip(RoundedCornerShape(16.dp)).heightIn(min = 48.dp)
            .clickable(role = Role.Tab, onClick = onClick).semantics { this.selected = selected }.padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Box {
            Icon(if (selected) selectedIcon else icon, null, tint = if (selected) c.t1 else c.t3, modifier = Modifier.size(23.dp))
            if (badge > 0) io.github.enricof64.eri.ui.components.BrainBadge(badge,
                Modifier.align(Alignment.TopEnd).padding(start = 14.dp), height = 16.dp, color = c.rose)
        }
        NavLabel(stringResource(label), if (selected) c.t1 else c.t3)
    }
}

/**
 * Bottom-bar label: the bar has a fixed height and four equal slots, so at the largest system font sizes the labels
 * ran into each other. The text scale is capped here (the rest of the screen still follows the system setting) and a
 * label that still does not fit ends in an ellipsis instead of touching its neighbour.
 */
@Composable
private fun NavLabel(text: String, color: androidx.compose.ui.graphics.Color) {
    val d = androidx.compose.ui.platform.LocalDensity.current
    androidx.compose.runtime.CompositionLocalProvider(
        androidx.compose.ui.platform.LocalDensity provides androidx.compose.ui.unit.Density(d.density, d.fontScale.coerceAtMost(1.15f)),
    ) {
        Text(text, style = BrainType.navLabel, color = color, maxLines = 1, softWrap = false,
            overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
            modifier = Modifier.padding(horizontal = 2.dp))
    }
}

/** A one-shot request, from outside the composition, to show Recenti on the «Perse» filter. */
object RecentsFilterRequest {
    val missedOnly = kotlinx.coroutines.flow.MutableStateFlow(false)
}
