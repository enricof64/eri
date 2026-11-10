package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Create
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.NotificationsOff
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.ui.components.BrainBadge
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.ktor.client.HttpClient
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * The unified chat list (redesign-handoff DESIGN.md §3 "Phone (closed) -> Lista", PR stage 2/5):
 * every bridged WhatsApp/SMS-RCS room on the homeserver, grouped FISSATE (pinned) / CHAT / CANALI
 * (see [isChannelRoom]'s own doc for why that last group is always empty today), newest message
 * first within each group — narrowed by [selectedCategory] (a per-account Matrix space, or `null`
 * for every room) and by the free-text search box. [rooms] itself is already sorted by
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.rooms]; this screen only filters and
 * groups it.
 *
 * [showCategoryChips] is false on the wide/open-Fold layout, where the category picker is instead
 * the permanent [CategoryList] rail next to this screen (see MessaggiApp) — on narrow/cover
 * screens (and on the Fold list pane, same as the phone per DESIGN.md §4) it renders as the
 * account-filter chip row here instead.
 *
 * The "Non lette" unread-only toggle (feature request: "un filtro per i messaggi non letti") is a
 * SEPARATE control from the account chips, always rendered here regardless of [showCategoryChips]
 * — never folded into that chip row. The account chips are single-select (one active at a time,
 * inverted fill — see [AccountChip]): account and read-state are two independent filter
 * dimensions, not one more mutually-exclusive option, so "WA IT" + "Non lette" must be
 * combinable (unread WA IT chats only). A 6th chip in the same row would make that impossible
 * (only one chip can be the active/inverted one), and on the wide/Fold layout there is no account
 * chip row here at all ([showCategoryChips] false, account filtering lives in the rail) — the
 * toggle still needs a home, and the rail is a different, account-only surface (DESIGN.md §4) that
 * must not grow a read-state control. Rendered as a leading pill before the (optional) account
 * chip row, same visual language ([AccountChip] itself, reused as-is).
 *
 * [isFoldWidth] only changes presentation (title size, search field height, extended-FAB vs. an
 * inline pill button) — the groups/rows themselves are identical, see DESIGN.md §4.
 */
@Composable
fun ChatListScreen(
    rooms: List<ChatRoom>,
    categories: List<ChatCategory>,
    selectedCategory: String?,
    onSelectCategory: (String?) -> Unit,
    syncError: String?,
    hasSyncedOnce: Boolean,
    showCategoryChips: Boolean,
    onOpen: (ChatRoom) -> Unit,
    /** DESIGN.md says sign-out moves into Impostazioni, but that screen itself is a later PR —
     * dropping this entirely would leave no way to sign out at all, which no spec line asked for.
     * Interim home: a small menu under the header's `tune` icon (see [MessaggiListHeader]),
     * alongside a still-no-op "Impostazioni" entry for [onOpenSettings], until the real screen
     * exists. */
    onSignOut: () -> Unit,
    onNewChat: () -> Unit,
    avatars: AvatarLoader,
    /** Long-press a row to pin/unpin it (P3 feedback point 2) — toggles [ChatRoom.pinned]. */
    onTogglePin: (ChatRoom) -> Unit,
    modifier: Modifier = Modifier,
    /** The Fold list pane (DESIGN.md §4, >=840 dp): smaller title, denser search field, a pill
     * "Nuovo" button instead of the floating extended FAB. Defaults to the phone presentation. */
    isFoldWidth: Boolean = false,
    /** Tap on the header orb: ERI summarising the unread messages (DESIGN.md §3) — out of scope
     * for this UI-only stage, a no-op by default. */
    onEriSummaryTap: () -> Unit = {},
    /** Tap on the header's `tune` icon: Impostazioni — out of scope for this PR, a no-op by
     * default. */
    onOpenSettings: () -> Unit = {},
    /** The Fold list pane's own selected row (DESIGN.md §4, restyle stage 5): whichever room the
     * chat pane next to it is currently showing — explicitly tapped, or [MessaggiApp]'s own
     * "never empty" default pick — gets an `s2` background instead of the usual `s1` card.
     * `null` everywhere else (phone, the plain 600-840dp wide layout): there is no second pane to
     * stay in sync with there. */
    selectedRoomId: String? = null,
    /** Bug fix (post-v1.0.50): "leaving a chat resets the list scroll to the top". Hoisted up to
     * [MessaggiApp] so this screen's `LazyColumn` keeps the SAME [LazyListState] across every
     * entry/exit of composition (`openRoomId` toggling null<->non-null unmounts/remounts this
     * whole composable — see [MessaggiApp]'s own doc) — an internally-`remember`'d one here would
     * be a brand new instance every time, which is exactly the bug. Defaults to a fresh state so
     * every preview below (and any future caller that genuinely has no shared scroll position to
     * restore) keeps working unchanged. */
    listState: LazyListState = rememberLazyListState(),
    /** The "Non lette" toggle below [AccountFilterChipsRow] — hoisted to the SAME level as
     * [selectedCategory] (the caller, [MessaggiApp]), for the exact reason [listState] right above
     * this is: this whole screen unmounts every time a chat opens on the narrow layout
     * (`openRoomId` toggling null<->non-null — see [MessaggiApp]'s own doc), so a plain
     * `remember`/`rememberSaveable` kept INSIDE this composable would reset the first time Enrico
     * opened then closed a chat with the filter on — the same class of bug #216 fixed for the list
     * scroll position. Defaults to `false`/no-op so every preview below keeps working unchanged. */
    unreadOnly: Boolean = false,
    onToggleUnreadOnly: () -> Unit = {},
) {
    val c = BrainTheme.colors
    var query by remember { mutableStateOf("") }
    val filtered = remember(rooms, selectedCategory, unreadOnly, query) {
        filterRooms(rooms, selectedCategory, unreadOnly, query)
    }
    val pinnedRooms = remember(filtered) { filtered.filter { it.pinned } }
    val channelRooms = remember(filtered) { filtered.filter { isChannelRoom(it) } }
    val chatRooms = remember(filtered) { filtered.filterNot { it.pinned || isChannelRoom(it) } }
    // ERI card (DESIGN.md §3): only on "Tutte" with an empty search box, otherwise it would be
    // summarising a narrower slice of chats than the one line it shows actually describes.
    val showEriCard = selectedCategory == null && query.isBlank()
    val unreadRoomCount = remember(rooms) { rooms.count { it.unreadCount > 0 } }
    // The "Non lette" chip's own count: narrowed to [selectedCategory] (so "WA IT" + the chip
    // together never show a number that belongs to a different account than the one on screen),
    // but NOT to [query] — same "independent of the free-text search" rule [AccountFilterChipsRow]
    // already documents for its own badges, so this one stays in sync with that sibling
    // convention rather than following its own rule.
    val categoryRooms = remember(rooms, selectedCategory) {
        if (selectedCategory == null) rooms else rooms.filter { room -> room.categories.any { it.id == selectedCategory } }
    }
    val toggleUnreadCount = remember(categoryRooms) { categoryRooms.count { it.unreadCount > 0 } }
    // Resolved here, not inline at the LazyColumn call site below: [chatGroup] is a plain
    // (non-@Composable) LazyListScope extension, and the Compose compiler refuses a @Composable
    // call (stringResource) as an argument expression to one.
    val pinnedTitle = stringResource(R.string.group_pinned)
    val chatTitle = stringResource(R.string.group_chat)
    val channelsTitle = stringResource(R.string.group_channels)

    Scaffold(
        modifier = modifier.fillMaxSize(),
        containerColor = c.bg,
        // This screen already places its own status/navigation-bar padding where it wants it
        // (statusBarsPadding() on the header row, navigationBarsPadding() on the FAB below) —
        // Scaffold's own default insets would otherwise double that top/bottom gap.
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        floatingActionButton = {
            // Fold (DESIGN.md §4): the "Nuovo" entry point moves into the header as a pill
            // button instead — a second one floating here too would be redundant.
            if (!isFoldWidth) {
                ExtendedFloatingActionButton(
                    onClick = onNewChat,
                    containerColor = c.t1, contentColor = c.bg,
                    icon = { Icon(Icons.Rounded.Create, contentDescription = null) },
                    text = { Text(stringResource(R.string.fab_new_label)) },
                    modifier = Modifier.navigationBarsPadding(),
                )
            }
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().background(c.bg).padding(padding)) {
            MessaggiListHeader(isFoldWidth, onNewChat, onEriSummaryTap, onOpenSettings, onSignOut)
            BrainSearchField(
                value = query, onValueChange = { query = it },
                placeholder = stringResource(R.string.search_placeholder),
                height = if (isFoldWidth) 42.dp else 46.dp,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
            )
            FilterChipsRow(
                categories = categories, rooms = rooms, selected = selectedCategory, onSelectCategory = onSelectCategory,
                showCategoryChips = showCategoryChips, unreadOnly = unreadOnly, unreadRoomCount = toggleUnreadCount,
                onToggleUnreadOnly = onToggleUnreadOnly,
                modifier = Modifier.padding(top = 8.dp, bottom = 4.dp),
            )
            if (syncError != null) {
                Text(
                    stringResource(R.string.sync_error, syncError), color = c.rose, style = BrainType.meta,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
                )
            }
            when {
                !hasSyncedOnce -> SyncingState()
                filtered.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    // The most common way to land here with the toggle on: every chat (in the
                    // selected account, if any) is already read — [R.string.no_chats] alone would
                    // read as "the sync is broken / there is nothing here at all", which is wrong
                    // and worrying when the real reason is just "nothing unread right now".
                    val message = if (unreadOnly) stringResource(R.string.no_unread_chats) else stringResource(R.string.no_chats)
                    Text(message, color = c.t3, style = MaterialTheme.typography.bodyMedium)
                }
                // Every group is laid out through [chatGroup]'s own `item`/`itemsIndexed` calls,
                // not composed eagerly inside one big item: a live homeserver can carry several
                // hundred portals (see RoomAccumulator's own doc), and each row's [ChatAvatar]
                // fires a real avatar fetch — only the rows actually on screen should ever do that.
                else -> LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(bottom = 96.dp)) {
                    if (showEriCard) item(key = "eri-card") {
                        EriSummaryCard(
                            text = pluralStringResource(R.plurals.eri_card_summary, unreadRoomCount, unreadRoomCount),
                            onClick = onEriSummaryTap,
                            modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                        )
                    }
                    chatGroup(pinnedTitle, pinnedRooms, categories, avatars, onOpen, onTogglePin, selectedRoomId)
                    chatGroup(chatTitle, chatRooms, categories, avatars, onOpen, onTogglePin, selectedRoomId)
                    chatGroup(channelsTitle, channelRooms, categories, avatars, onOpen, onTogglePin, selectedRoomId)
                }
            }
        }
    }
}

/** DESIGN.md §3: "Messaggi" 32sp/600 (-1.1 tracking) + a 40dp orb (tap -> ERI summarises the
 * unread messages, wired as a no-op/TODO for this stage) + a `tune` icon. On the Fold list pane
 * (DESIGN.md §4) the title shrinks to 28sp and a "Nuovo" pill button appears next to it — the orb
 * and `tune` icon stay (DESIGN.md's one-line Fold description only calls out what changes, not a
 * full header rewrite; removing either entry point without an explicit call to do so felt like a
 * bigger deviation than keeping them at a smaller size).
 *
 * `tune` opens a small menu rather than jumping straight to a no-op: Impostazioni itself is a
 * later PR, but [onSignOut] still needs a real door somewhere on this screen (see
 * [ChatListScreen]'s own doc on that parameter) — so the menu has that one working item, plus a
 * still-no-op "Impostazioni" placeholder for [onOpenSettings].
 */
@Composable
private fun MessaggiListHeader(
    isFoldWidth: Boolean,
    onNewChat: () -> Unit,
    onEriSummaryTap: () -> Unit,
    onOpenSettings: () -> Unit,
    onSignOut: () -> Unit,
) {
    val c = BrainTheme.colors
    val eriSummaryCd = stringResource(R.string.eri_summary_cd)
    var settingsMenuOpen by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 20.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(
            stringResource(R.string.messaggi_list_title),
            style = BrainType.display.copy(
                fontSize = if (isFoldWidth) 28.sp else 32.sp,
                lineHeight = if (isFoldWidth) 30.sp else 34.sp,
            ),
            color = c.t1,
            modifier = Modifier.weight(1f),
        )
        if (isFoldWidth) {
            BrainButton(stringResource(R.string.fab_new_label), onNewChat, icon = Icons.Rounded.Create, height = 36.dp)
        }
        Box(
            Modifier.size(40.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onEriSummaryTap)
                .semantics { contentDescription = eriSummaryCd },
            contentAlignment = Alignment.Center,
        ) { EriOrb(size = 40.dp, style = OrbStyle.TopBar) }
        Box {
            BrainOutlineIconButton(Icons.Rounded.Tune, stringResource(R.string.open_settings), { settingsMenuOpen = true }, size = 40.dp)
            DropdownMenu(expanded = settingsMenuOpen, onDismissRequest = { settingsMenuOpen = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.open_settings)) },
                    onClick = { settingsMenuOpen = false; onOpenSettings() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.sign_out)) },
                    onClick = { settingsMenuOpen = false; onSignOut() },
                )
            }
        }
    }
}

/** DESIGN.md §3 "ERI card": lilac 8% over `s1`, lilac 22% border, a 28dp orb, one line of text.
 * [text] is a placeholder/locally-derived string for this UI-only stage (see [ChatListScreen]'s
 * call site) — the real AI-generated summary is a brain-assist feature, out of scope here; no
 * LLM/API call happens on this screen. */
@Composable
private fun EriSummaryCard(text: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = false)
        Text(text, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
    }
}

/** The whole filter-chip header area: the "Non lette" unread-only toggle (always present, own
 * independent on/off state — see [ChatListScreen]'s own doc on why this is a separate control,
 * never a 6th account chip) followed by the optional account chip row ([showCategoryChips]). Both
 * live in the SAME horizontal strip so they read as one filter bar, but they are two independent
 * composables with two independent selection models underneath: [AccountFilterChipsRow] is
 * single-select, this toggle is a plain boolean, and nothing here stops both being active at
 * once. */
@Composable
private fun FilterChipsRow(
    categories: List<ChatCategory>,
    rooms: List<ChatRoom>,
    selected: String?,
    onSelectCategory: (String?) -> Unit,
    showCategoryChips: Boolean,
    unreadOnly: Boolean,
    unreadRoomCount: Int,
    onToggleUnreadOnly: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier.fillMaxWidth().padding(start = 20.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // Reuses [AccountChip] as-is (app = null drops its leading badge) rather than inventing a
        // second chip look for this toggle — same inverted-fill selection styling, same inline
        // mono count convention the sibling account chips already use right next to it. The count
        // is the number of CHATS this toggle will bring into view (unreadRoomCount, a room count),
        // not [totalUnreadCount]'s summed message count the account chips show — a deliberately
        // different number for a deliberately different question ("how many chats will I see" vs.
        // "how many unread messages does this account have").
        AccountChip(stringResource(R.string.filter_unread_only), selected = unreadOnly, unread = unreadRoomCount, app = null, onClick = onToggleUnreadOnly)
        if (showCategoryChips && categories.isNotEmpty()) {
            AccountFilterChipsRow(
                categories = categories, rooms = rooms, selected = selected, onSelect = onSelectCategory,
                modifier = Modifier.weight(1f),
            )
        }
    }
}

/** DESIGN.md §3 account-filter chips: "Tutte" (no app badge, total unread) then one chip per
 * known [ChatCategory] (app badge + its own label + its own unread count). Unread counts come
 * from the full, unfiltered [rooms] — independent of the free-text search, like a chat app's tab
 * badges normally are. [contentPadding] has no leading inset: this row is only ever placed right
 * after the "Non lette" toggle in [FilterChipsRow], which already supplies the screen's own 20dp
 * leading edge — doubling it here would open a visible gap between the toggle and "Tutte". */
@Composable
private fun AccountFilterChipsRow(
    categories: List<ChatCategory>,
    rooms: List<ChatRoom>,
    selected: String?,
    onSelect: (String?) -> Unit,
    modifier: Modifier = Modifier,
) {
    val totalUnread = remember(rooms) { totalUnreadCount(rooms) }
    LazyRow(
        modifier.fillMaxWidth(),
        contentPadding = PaddingValues(end = 20.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item {
            AccountChip(stringResource(R.string.category_all), selected = selected == null, unread = totalUnread, app = null) { onSelect(null) }
        }
        items(categories, key = { it.id }) { category ->
            val unread = remember(rooms, category.id) { unreadCountFor(category, rooms) }
            val app = messagingAppFor(category.source, messagingAppIndexForCategory(category, categories))
            AccountChip(shortChipLabel(category), selected == category.id, unread, app) { onSelect(category.id) }
        }
    }
}

/** One chip of [AccountFilterChipsRow] — same inverted-selection pattern as `BrainChip`
 * (core/designsystem Kit.kt: inactive = outline `line2` + `t2`, active = filled `t1` with `bg`
 * text), extended with a leading 22dp app badge and a trailing mono unread count — neither of
 * which the shared `BrainChip` supports, so this is the "simplified version" DESIGN.md §3 allows
 * instead of overlaying the avatar-oriented [io.github.enricof64.eri.ui.components.MessagingAppBadge]
 * on a bare chip. */
@Composable
private fun AccountChip(label: String, selected: Boolean, unread: Int, app: MessagingApp?, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val bg = if (selected) c.t1 else Color.Transparent
    val fg = if (selected) c.bg else c.t2
    Row(
        Modifier.height(32.dp).clip(CircleShape).background(bg)
            .border(1.dp, if (selected) c.t1 else c.line2, CircleShape)
            .clickable(role = Role.Checkbox, onClick = onClick)
            .semantics { this.selected = selected }
            .padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (app != null) {
            Box(Modifier.size(22.dp).clip(CircleShape).background(app.color), contentAlignment = Alignment.Center) {
                Icon(app.icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(13.dp))
            }
        }
        Text(label, style = BrainType.label, color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (unread > 0) Text(if (unread > 99) "99+" else unread.toString(), style = BrainType.mono.copy(fontSize = 11.sp), color = fg)
    }
}

@Composable
private fun SyncingState() {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            CircularProgressIndicator(color = c.aqua)
            Text(
                stringResource(R.string.syncing), color = c.t3, style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(top = 12.dp),
            )
        }
    }
}

private fun ChatRoom.matchesSearch(query: String): Boolean {
    val q = query.trim()
    return displayName.contains(q, ignoreCase = true) || (lastMessage?.body?.contains(q, ignoreCase = true) == true)
}

/** [ChatListScreen]'s own `filtered` computation, pulled out as a plain function so it is
 * unit-testable without Compose (same shape as [pickDefaultRoomId] in MessaggiApp.kt). The three
 * conditions are independent and all apply together — a room must pass EVERY one of them
 * (category, unread-only, search), never just one: this is what lets "WA IT" + "Non lette"
 * narrow down to unread WA IT chats specifically, the whole point of keeping the unread toggle a
 * separate control from the account chips (see [ChatListScreen]'s own doc). */
internal fun filterRooms(rooms: List<ChatRoom>, selectedCategory: String?, unreadOnly: Boolean, query: String): List<ChatRoom> =
    rooms.filter { room ->
        (selectedCategory == null || room.categories.any { it.id == selectedCategory }) &&
            (!unreadOnly || room.unreadCount > 0) &&
            (query.isBlank() || room.matchesSearch(query))
    }

/** DESIGN.md §3 "CANALI": WhatsApp channels/newsletters, grouped apart from 1:1/group chats so
 * they do not bury a person's messages. [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]
 * does not capture any signal today that would tell a channel/newsletter portal apart from an
 * ordinary one — no field it reads off `/sync` carries that distinction, the same honest gap that
 * class already documents for WhatsApp communities — so this always returns `false`, and the
 * CANALI card never renders in practice. It is kept as its own named predicate (README: "trivial
 * read-only helper functions... if the domain model doesn't already expose them cleanly") rather
 * than hard-coded away, so a future PR that adds the real signal only has to change this one
 * function, not the grouping logic around it. */
private fun isChannelRoom(room: ChatRoom): Boolean = false

/** DESIGN.md §3 "Muted indicator": same honest-limit situation as [isChannelRoom] — Matrix mutes
 * a room via a push-rule override, which this app's sync loop does not read today, so there is no
 * signal here either. Kept separate, named, and always `false` for the same reason. */
private fun isMutedRoom(room: ChatRoom): Boolean = false

/** DESIGN.md §3: the preview's leading kind-icon. `null` (no icon) for anything else — including
 * every media type other than a photo or a voice note, which DESIGN.md does not call out one for. */
private fun previewKindIcon(last: ChatMessage?): ImageVector? = when {
    last == null -> null
    last.mediaIsVoice -> Icons.Rounded.Mic
    last.msgtype == "m.image" -> Icons.Rounded.Image
    last.msgtype == "m.text" && looksLikeOtp(last.body) -> Icons.Rounded.Lock
    else -> null
}

// Hoisted to top level, not built fresh inside [looksLikeOtp]: that function runs once per row on
// every recomposition of the visible list, and compiling a Regex is not cheap enough to redo that
// often.
private val otpCodePattern = Regex("""\b\d{4,8}\b""")
private val otpKeywordPattern = Regex("""(?i)\b(code|codice|otp|verif\w*|password|login|connexion)\b""")

/** A deliberately narrow heuristic for "an OTP-looking message" (DESIGN.md §3): a short text with
 * both a 4-8 digit run (the code itself) AND a keyword a one-time-code SMS/WhatsApp message
 * typically carries (IT/EN/FR, this being Enrico's own three languages across his bridged
 * accounts). Digits alone would also flag an ordinary message that happens to contain a date or a
 * price; the keyword cuts that down a lot. False negatives (a code with neither keyword) just show
 * no icon — never a wrong one. */
private fun looksLikeOtp(body: String): Boolean {
    if (body.length > 160) return false
    return otpCodePattern.containsMatchIn(body) && otpKeywordPattern.containsMatchIn(body)
}

/** The preview line's text only — DESIGN.md §3's fix: the account's own phone number must not
 * repeat on every row, the app badge already identifies it (unlike the pre-redesign
 * `roomSubtitle`, which prefixed "WhatsApp (+33...) · ..."). */
@Composable
private fun previewTextFor(room: ChatRoom): String {
    val last = room.lastMessage ?: return ""
    return if (last.msgtype == "m.text" || last.msgtype == "m.notice") last.body else mediaPreviewText(last)
}

/** DESIGN.md §3 "Groups": [title]'s [Overline] label as its own lazy item, then one row per room
 * — each ITS OWN `item` (via [itemsIndexed]), never one big item holding the whole group in a
 * plain `Column`. A live homeserver can carry several hundred portals (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own doc), and every row's
 * [ChatAvatar] starts a real avatar fetch when it enters composition — eagerly composing an
 * entire group (the CHAT group especially) would fire all of those at once on first frame instead
 * of only for the rows actually on screen, exactly what `LazyColumn` exists to avoid. A no-op for
 * an empty [rooms] (nothing to show, so not even the header).
 *
 * Each row renders as its own rounded card (`s1`, radius 20, 1px `line` border — same look the
 * group used to share as one border) rather than a single border spanning every row: a seamless
 * border across several independent lazy items needs per-row corner/edge bookkeeping for little
 * visual gain, so this keeps the simpler, safer version. */
private fun LazyListScope.chatGroup(
    title: String,
    rooms: List<ChatRoom>,
    categories: List<ChatCategory>,
    avatars: AvatarLoader,
    onOpen: (ChatRoom) -> Unit,
    onTogglePin: (ChatRoom) -> Unit,
    selectedRoomId: String? = null,
) {
    if (rooms.isEmpty()) return
    item(key = "header-$title") {
        Overline(title, Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp))
    }
    itemsIndexed(rooms, key = { _, room -> "row-${room.roomId}" }) { _, room ->
        ListaRow(
            room, categories, avatars,
            onClick = { onOpen(room) }, onLongPress = { onTogglePin(room) },
            selected = room.roomId == selectedRoomId,
            modifier = Modifier.padding(horizontal = 20.dp, vertical = 3.dp),
        )
    }
}

/** DESIGN.md §3 "Row": min height 70dp, 48dp avatar + app badge, name (600 weight if unread, 500
 * otherwise), mono time (`t1` if unread), a preview line with a leading kind-icon, an unread pill,
 * and a muted indicator next to the name — never the account's own phone number (see
 * [previewTextFor]'s doc). */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ListaRow(
    room: ChatRoom,
    categories: List<ChatCategory>,
    avatars: AvatarLoader,
    onClick: () -> Unit,
    onLongPress: () -> Unit,
    /** The Fold list pane's own selected state (DESIGN.md §4, restyle stage 5) — `s2` background
     * instead of the usual `s1` card. Always `false` outside the Fold list pane (see
     * [ChatListScreen]'s own doc on [ChatListScreen]'s `selectedRoomId` parameter). */
    selected: Boolean = false,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val unread = room.unreadCount > 0
    val shape = RoundedCornerShape(Radii.tile)
    val cardColor = if (selected) c.s2 else c.s1
    Row(
        modifier.fillMaxWidth().heightIn(min = 70.dp)
            .clip(shape).background(cardColor).border(1.dp, c.line, shape)
            .combinedClickable(onClick = onClick, onLongClick = onLongPress)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        val app = messagingAppFor(room.source, messagingAppIndexFor(room, categories))
        // The row is its own `s1`/`s2` card now (see this function's doc) — the badge's own ring
        // must take that colour too (stage 1's own rule: "callers on a card/chip/sheet pass
        // their own s1/s2"), not the screen `bg` default, or it would show a visible bg-coloured
        // halo around the badge on top of the card.
        ChatAvatar(room.displayName, room.avatarMxc, room.contactPhoneCandidate, avatars, size = 48.dp, app = app, badgeBorderColor = cardColor)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    room.displayName, style = BrainType.body.copy(fontSize = 15.sp, fontWeight = if (unread) FontWeight.SemiBold else FontWeight.Medium),
                    color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false),
                )
                if (isMutedRoom(room)) {
                    Icon(Icons.Rounded.NotificationsOff, contentDescription = null, tint = c.t3, modifier = Modifier.size(14.dp))
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                previewKindIcon(room.lastMessage)?.let { icon ->
                    Icon(icon, contentDescription = null, tint = c.t3, modifier = Modifier.size(14.dp))
                }
                Text(
                    previewTextFor(room), style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t3,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        Column(horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(4.dp)) {
            if (room.lastMessage != null) {
                Text(formatTime(room.lastMessage.timestampMillis), style = BrainType.mono.copy(fontSize = 11.sp), color = if (unread) c.t1 else c.t3)
            }
            if (room.unreadCount > 0) BrainBadge(room.unreadCount, height = 20.dp)
        }
    }
}

/** Restyle stage 4 fix: a word that starts with a digit or a symbol (a business name like
 * "24/7 Artisan", or a disambiguating suffix like "Giulia (Palestra)") is skipped when picking
 * initials — it never contributed a genuine letter in the first place, so counting it as a
 * "name part" produced a wrong-looking avatar ("2A" / "G(" territory) instead of just the one
 * genuine letter ("A" / "G").
 * A name left with only ONE genuine letter-led word after that filter gets a single-letter
 * initial ("A"), not [firstTwoGraphemes]'s two — that two-letter fallback is for a name that was
 * genuinely one word all along (e.g. "Alice" -> "AL"), a different case from "every other word
 * in this name was junk". */
internal fun initialsOf(name: String): String {
    val allParts = name.trim().split(" ").filter { it.isNotBlank() }
    val letterParts = allParts.filter { startsWithLetter(it) }
    return when {
        letterParts.size >= 2 -> firstGrapheme(letterParts[0]) + firstGrapheme(letterParts[1])
        letterParts.size == 1 && allParts.size == 1 -> firstTwoGraphemes(letterParts[0])
        letterParts.size == 1 -> firstGrapheme(letterParts[0])
        else -> "?"
    }.uppercase()
}

private fun startsWithLetter(s: String): Boolean {
    if (s.isEmpty()) return false
    return Character.isLetter(s.codePointAt(0))
}

/** The first Unicode code point of [s] as a String — plain `.first()`/`.take()` on a Kotlin
 * `Char` can split a surrogate pair (most emoji) in half, producing a broken glyph (seen in the
 * field as a garbled "A..." initial). [Character.toChars] re-assembles the code point whole. */
private fun firstGrapheme(s: String): String {
    if (s.isEmpty()) return ""
    return String(Character.toChars(s.codePointAt(0)))
}

private fun firstTwoGraphemes(s: String): String {
    if (s.isEmpty()) return ""
    val first = s.codePointAt(0)
    val firstLen = Character.charCount(first)
    if (firstLen >= s.length) return String(Character.toChars(first))
    val second = s.codePointAt(firstLen)
    return String(Character.toChars(first)) + String(Character.toChars(second))
}

private val timeFormatter = DateTimeFormatter.ofPattern("HH:mm")
private val dateFormatter = DateTimeFormatter.ofPattern("dd/MM")

private fun formatTime(millis: Long): String {
    val then = Instant.ofEpochMilli(millis).atZone(ZoneId.systemDefault())
    val now = java.time.ZonedDateTime.now()
    return if (then.toLocalDate() == now.toLocalDate()) timeFormatter.format(then) else dateFormatter.format(then)
}

// ── Previews ─────────────────────────────────────────────────────────────────────────────────
// No Compose screenshot-test harness in this repo (see the module README): a Preview that
// compiles cleanly stands in for one. Names below are fictional placeholders, never real data
// (see the repo's privacy rules) — same convention as MessagingAppPresentationTest's "Alice".
// [InMemoryKeyValueStorage]/[InMemorySecretStorage] exist in :core:model specifically "e per le
// anteprime" (and for previews) — exactly what backs the otherwise-unused [AvatarLoader] here,
// since every preview room below has no [ChatRoom.avatarMxc]/[ChatRoom.contactPhoneCandidate] for
// it to actually fetch anything for.

private val previewCategories = listOf(
    ChatCategory("wa-1", "WhatsApp", RoomSource.WHATSAPP),
    ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS),
)

private fun previewRoom(
    id: String,
    name: String,
    source: RoomSource,
    category: ChatCategory,
    body: String,
    unread: Int = 0,
    pinned: Boolean = false,
    msgtype: String = "m.text",
    voice: Boolean = false,
    minutesAgo: Long = 5,
) = ChatRoom(
    roomId = id, displayName = name, source = source,
    lastMessage = ChatMessage(
        eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = name, body = body,
        timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = false, msgtype = msgtype, mediaIsVoice = voice,
    ),
    unreadCount = unread, categories = setOf(category), pinned = pinned,
)

private val previewRooms = listOf(
    previewRoom("!1", "Alice", RoomSource.WHATSAPP, previewCategories[0], "Ci vediamo stasera?", unread = 2, pinned = true, minutesAgo = 4),
    previewRoom("!2", "Bob", RoomSource.WHATSAPP, previewCategories[0], "Il codice è 48213, grazie!", unread = 1, minutesAgo = 20),
    previewRoom("!3", "Team Cantina", RoomSource.SMS_RCS, previewCategories[1], "Vocale ricevuto", msgtype = "m.audio", voice = true, minutesAgo = 60),
    previewRoom("!4", "Carla", RoomSource.WHATSAPP, previewCategories[0], "Foto inviata", msgtype = "m.image", minutesAgo = 180),
)

@Composable
private fun previewAvatars(): AvatarLoader = remember {
    AvatarLoader(MatrixApi(HttpClient()), MatrixSession(InMemoryKeyValueStorage(), InMemorySecretStorage()))
}

@Composable
private fun ChatListScreenPreviewContent(isFoldWidth: Boolean = false, unreadOnly: Boolean = false) {
    ChatListScreen(
        rooms = previewRooms, categories = previewCategories, selectedCategory = null, onSelectCategory = {},
        syncError = null, hasSyncedOnce = true, showCategoryChips = !isFoldWidth, onOpen = {}, onSignOut = {}, onNewChat = {},
        avatars = previewAvatars(), onTogglePin = {}, isFoldWidth = isFoldWidth,
        unreadOnly = unreadOnly, onToggleUnreadOnly = {},
    )
}

@Preview(name = "Lista — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun ChatListScreenDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ChatListScreenPreviewContent() }
}

@Preview(name = "Lista — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun ChatListScreenLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ChatListScreenPreviewContent() }
}

// "Non lette" ON (previewRooms: Alice/Bob unread, Team Cantina/Carla read — only the first two
// stay visible here, same [filterRooms] a real tap on the toggle would apply).

@Preview(name = "Lista — non lette, dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun ChatListScreenUnreadOnlyDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ChatListScreenPreviewContent(unreadOnly = true) }
}

@Preview(name = "Lista — non lette, light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun ChatListScreenUnreadOnlyLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ChatListScreenPreviewContent(unreadOnly = true) }
}

@Preview(name = "Lista — Fold, dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 400, heightDp = 700)
@Composable
private fun ChatListScreenFoldDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ChatListScreenPreviewContent(isFoldWidth = true) }
}

@Preview(name = "Lista — Fold, light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 400, heightDp = 700)
@Composable
private fun ChatListScreenFoldLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ChatListScreenPreviewContent(isFoldWidth = true) }
}
