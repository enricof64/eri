// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.ui.components.brainAnimateItem
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Campaign
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Create
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.MarkChatRead
import androidx.compose.material.icons.rounded.MarkChatUnread
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.NotificationsOff
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Unarchive
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FloatingActionButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.roundToInt
import kotlinx.coroutines.launch
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel
import io.github.enricof64.eri.messaggi.ui.sms.LocalSmsListNote
import io.github.enricof64.eri.messaggi.ui.sms.SmsListNote
import io.github.enricof64.eri.shared.model.PendingReply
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
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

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
    /** Tap on the header orb (DESIGN.md §3): opens [InboxAssistSheet] — [MessaggiApp]'s own job
     * (that sheet is rendered once at that level, not inside this screen, which unmounts on every
     * chat open/close on the narrow layout — same reasoning as [listState]/[unreadOnly] above).
     * Defaults to a no-op so every preview below keeps working unchanged. */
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
     * `remember`/`rememberSaveable` kept INSIDE this composable would reset the first time the owner
     * opened then closed a chat with the filter on — the same class of bug #216 fixed for the list
     * scroll position. Defaults to `false`/no-op so every preview below keeps working unchanged. */
    unreadOnly: Boolean = false,
    onToggleUnreadOnly: () -> Unit = {},
    /** Request B's manual "Sposta in Canali"/"Togli da Canali" override — see [isChannelRoom]'s
     * own doc. Hoisted the same way [unreadOnly] is (see that parameter's own doc): this screen
     * unmounts on every chat open/close on the narrow layout, so a `remember` kept inside it would
     * lose a just-applied override the first time the owner did exactly that. */
    channelOverrides: Map<String, Boolean> = emptyMap(),
    onSetChannelOverride: (ChatRoom, Boolean?) -> Unit = { _, _ -> },
    /** Request A's "Archivia"/"Dearchivia" swipe action. */
    onToggleArchive: (ChatRoom) -> Unit = {},
    /** Request A's "Silenzia" swipe action — [onMute] for one of the four [MuteDuration] options,
     * [onUnmute] for the toggle's off state (room already muted). */
    onMute: (ChatRoom, MuteDuration) -> Unit = { _, _ -> },
    onUnmute: (ChatRoom) -> Unit = {},
    /** Swipe-RIGHT action (feature request: "come su whatsapp... rimettere la chat come da
     * leggere") — see [SwipeableListaRow]'s own doc on the toggle: [onMarkUnread] fires for a room
     * currently showing read, [onMarkRead] for one already showing unread. */
    onMarkUnread: (ChatRoom) -> Unit = {},
    onMarkRead: (ChatRoom) -> Unit = {},
    /** The separate "Archivio" destination (request A: "non la vedo in tutte, ma va in una
     * sezione archivio") — `true` shows ONLY archived rooms (still narrowable by the search box),
     * with a dedicated back-style header instead of [MessaggiListHeader]. Hoisted to the SAME
     * level as [unreadOnly]/[channelOverrides] above, for the identical reason. */
    archiveMode: Boolean = false,
    onOpenArchive: () -> Unit = {},
    onCloseArchive: () -> Unit = {},
    /** Roadmap item 7 ("who you haven't replied to") — [pendingReplies] is already the WHOLE
     * answer from `GET /v1/messaging/pending-replies` (empty = legitimately nothing pending, see
     * [PendingRepliesUi]'s own doc), [pendingRepliesUnavailable] is specifically the 503
     * server-misconfigured case. Both fetched/held in [MessaggiViewModel], never here — see that
     * class's own doc on [MessaggiViewModel.pendingReplies] for why (this screen unmounts on
     * every chat open/close on the narrow layout). [pendingRepliesExpanded] is hoisted the same
     * way [unreadOnly] is, for the identical reason. */
    pendingReplies: List<PendingReply> = emptyList(),
    pendingRepliesUnavailable: Boolean = false,
    pendingRepliesDismissed: Boolean = false,
    onDismissPendingReplies: () -> Unit = {},
    pendingRepliesExpanded: Boolean = false,
    onTogglePendingRepliesExpanded: () -> Unit = {},
    /** Opens a room by ITS OWN `room_id`, not a [ChatRoom] (the pending-replies card never has a
     * full [ChatRoom] object for its own rows — only the id the server sent). Same convention
     * [MessaggiApp]'s own `onOpenRoom`/`onRoomFound` callbacks already use. Resolving a dangling
     * id (a room the server named that this phone has not synced, or no longer has) is this
     * screen's own job, never the caller's — see [resolvablePendingReplies]'s own doc. */
    onOpenRoomId: (String) -> Unit = {},
    /** Google Messages bridge unpaired: a non-dismissable [BridgeBanner] between the pinned and the normal chats. */
    bridgeDisconnected: Boolean = false,
    /** Bridges linkable from the app: an expired one shows its own banner (SPEC §721). */
    bridges: BridgesUi = BridgesUi(),
    onRelinkBridge: () -> Unit = {},
    /** «Riprova» on the sync-error banner: polls again now instead of waiting for the next automatic
     * attempt. Taken from [LocalRetrySync] (provided once by [MessaggiApp]) so it does not travel through
     * every layout in between. */
    onRetrySync: () -> Unit = LocalRetrySync.current,
) {
    val c = BrainTheme.colors
    var query by remember { mutableStateOf("") }
    val filtered = remember(rooms, selectedCategory, unreadOnly, query, archiveMode, channelOverrides) {
        filterRooms(rooms, selectedCategory, unreadOnly, query, showArchived = archiveMode, channelOverrides = channelOverrides)
    }
    val groups = remember(filtered, channelOverrides) { groupRooms(filtered, channelOverrides) }
    val pinnedRooms = groups.pinned
    val channelRooms = groups.channels
    val chatRooms = groups.chat
    // Roadmap item 7 ("who you haven't replied to") — the one ERI card in Lista (DESIGN.md §3):
    // only on "Tutte" with an empty search box, never in the separate Archivio destination
    // (otherwise it would be summarising a narrower slice of chats than the one line it shows
    // actually describes, or summarising the wrong section entirely). Used to coexist with a
    // second, local-placeholder-heuristic "N chat con messaggi nuovi" card ([EriSummaryCard],
    // "unread count > 0" with no real content) — merged into this single real one on explicit
    // request ("fosse unire tutto in una sola roba molto condensata?"), now that real server data
    // exists to show instead of a placeholder. No unread-count condition here: a room can be
    // awaiting a reply with its own unread count at zero (the owner read it, just never answered).
    val resolvedPendingReplies = remember(pendingReplies, rooms) { resolvablePendingReplies(pendingReplies, rooms) }
    val showPendingReplies = selectedCategory == null && query.isBlank() && !archiveMode && !pendingRepliesDismissed &&
        (resolvedPendingReplies.isNotEmpty() || pendingRepliesUnavailable)
    // The "Non lette" chip's own count: narrowed to [selectedCategory] (so "WA IT" + the chip
    // together never show a number that belongs to a different account than the one on screen),
    // but NOT to [query] — same "independent of the free-text search" rule [AccountFilterChipsRow]
    // already documents for its own badges, so this one stays in sync with that sibling
    // convention rather than following its own rule.
    val categoryRooms = remember(rooms, selectedCategory, channelOverrides) {
        rooms.filter { room -> matchesCategorySelection(room, selectedCategory, channelOverrides) }
    }
    // Bug fix: same muted exclusion as [unreadRoomCount] right above — this is the chip's own
    // AGGREGATE badge, not the filter's results ([filterRooms] itself is untouched and still
    // returns a muted-but-unread room when the toggle is on, per WhatsApp's own convention: muting
    // silences notifications, it does not hide a chat from an explicit "show me unread" request).
    // This number can therefore legitimately differ from the row count [filterRooms] returns.
    val toggleUnreadCount = remember(categoryRooms) { categoryRooms.count { it.showsAsUnread && !it.muted } }
    // Resolved here, not inline at the LazyColumn call site below: [chatGroup] is a plain
    // (non-@Composable) LazyListScope extension, and the Compose compiler refuses a @Composable
    // call (stringResource) as an argument expression to one.
    val pinnedTitle = stringResource(Res.string.group_pinned)
    val chatTitle = stringResource(Res.string.group_chat)
    val channelsTitle = stringResource(Res.string.group_channels)
    val archivedCount = remember(rooms) { rooms.count { it.archived } }

    Scaffold(
        modifier = modifier.fillMaxSize(),
        containerColor = c.bg,
        // This screen already places its own status/navigation-bar padding where it wants it
        // (statusBarsPadding() on the header row, navigationBarsPadding() on the FAB below) —
        // Scaffold's own default insets would otherwise double that top/bottom gap.
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        floatingActionButton = {
            // Fold (DESIGN.md §4): the "Nuovo" entry point moves into the header as a pill
            // button instead — a second one floating here too would be redundant. Also hidden in
            // the separate Archivio destination (request A): that destination is a place to find
            // and act on an already-archived chat, not to start a new one.
            if (!isFoldWidth && !archiveMode) {
                ExtendedFloatingActionButton(
                    onClick = onNewChat,
                    containerColor = c.t1, contentColor = c.bg,
                    // A calm pill (the design system's button shape) with a soft shadow, not the default rounded square.
                    shape = CircleShape,
                    elevation = FloatingActionButtonDefaults.elevation(defaultElevation = 2.dp, pressedElevation = 4.dp),
                    icon = { Icon(Icons.Rounded.Create, contentDescription = null) },
                    text = { Text(stringResource(Res.string.fab_new_label)) },
                    modifier = Modifier.navigationBarsPadding(),
                )
            }
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().background(c.bg).padding(padding)) {
            if (archiveMode) {
                ArchiveListHeader(onBack = onCloseArchive)
            } else {
                MessaggiListHeader(isFoldWidth, onNewChat, onEriSummaryTap, onOpenSettings, onSignOut, archivedCount, onOpenArchive)
            }
            BrainSearchField(
                value = query, onValueChange = { query = it },
                placeholder = stringResource(Res.string.search_placeholder),
                height = 48.dp,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
            )
            // Request A: the Archivio destination is a flat, filterable-by-search list — no
            // account chips (it already spans every account), no "Non lette" toggle (an archived
            // chat's own unread state is secondary to just finding/unarchiving it there).
            if (!archiveMode) {
                FilterChipsRow(
                    categories = categories, rooms = rooms, selected = selectedCategory, onSelectCategory = onSelectCategory,
                    showCategoryChips = showCategoryChips, unreadOnly = unreadOnly, unreadRoomCount = toggleUnreadCount,
                    onToggleUnreadOnly = onToggleUnreadOnly, channelOverrides = channelOverrides,
                    modifier = Modifier.padding(top = 8.dp, bottom = 4.dp),
                )
            }
            LocalSmsListNote.current?.let { SmsListNote(it) }
            if (syncError != null) {
                SyncErrorBanner(syncError, onRetrySync, Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
            }
            androidx.compose.runtime.CompositionLocalProvider(LocalListSearch provides query) {
            when {
                !hasSyncedOnce -> ChatListSkeleton()
                filtered.isEmpty() -> Column(Modifier.fillMaxSize()) {
                    // Recovery actions must not depend on the list having rows: a person with no chats still needs to relink.
                    if (bridgeDisconnected && !archiveMode) BridgeBanner(onRelink = onRelinkBridge, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
                    if (!archiveMode) bridges.expired.forEach { b ->
                        BridgeBanner(
                            onRelink = { bridges.onLogin(b.id) }, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                            text = stringResource(Res.string.bridge_banner_instagram),
                        )
                    }
                    val reason = when {
                        query.isNotBlank() -> EmptyChatsReason.SEARCH
                        archiveMode -> EmptyChatsReason.ARCHIVE
                        selectedCategory != null -> EmptyChatsReason.ACCOUNT
                        unreadOnly -> EmptyChatsReason.UNREAD
                        else -> EmptyChatsReason.NO_CHATS
                    }
                    EmptyChatsState(
                        unreadOnly, Modifier.fillMaxWidth().weight(1f), reason,
                        onAction = when (reason) { EmptyChatsReason.SEARCH -> ({ query = "" }); EmptyChatsReason.ACCOUNT -> ({ onSelectCategory(null) }); else -> null },
                    )
                }
                // Every group is laid out through [chatGroup]'s own `item`/`itemsIndexed` calls,
                // not composed eagerly inside one big item: a live homeserver can carry several
                // hundred portals (see RoomAccumulator's own doc), and each row's [ChatAvatar]
                // fires a real avatar fetch — only the rows actually on screen should ever do that.
                else -> LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(bottom = 96.dp)) {
                    if (showPendingReplies) item(key = "pending-replies-card") {
                        PendingRepliesCard(
                            entries = resolvedPendingReplies, unavailable = pendingRepliesUnavailable,
                            expanded = pendingRepliesExpanded, onToggleExpanded = onTogglePendingRepliesExpanded,
                            onDismiss = onDismissPendingReplies, onOpenRoom = onOpenRoomId,
                            modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                        )
                    }
                    val rowActions = RowSwipeActions(channelOverrides, onSetChannelOverride, onToggleArchive, onMute, onUnmute, onMarkUnread, onMarkRead)
                    chatGroup(pinnedTitle, pinnedRooms, categories, avatars, onOpen, onTogglePin, rowActions, selectedRoomId)
                    // Right under the pinned chats, at the top of the normal list: it scrolls away with it
                    // and is not a chat (no unread count, no swipe/long-press).
                    if (bridgeDisconnected && !archiveMode) item(key = "bridge-banner") {
                        BridgeBanner(onRelink = onRelinkBridge, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
                    }
                    if (!archiveMode) bridges.expired.forEach { b ->
                        item(key = "bridge-banner-${b.id}") {
                            BridgeBanner(
                                onRelink = { bridges.onLogin(b.id) }, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                                text = stringResource(Res.string.bridge_banner_instagram),
                            )
                        }
                    }
                    chatGroup(chatTitle, chatRooms, categories, avatars, onOpen, onTogglePin, rowActions, selectedRoomId)
                    chatGroup(channelsTitle, channelRooms, categories, avatars, onOpen, onTogglePin, rowActions, selectedRoomId)
                }
            }
            }
        }
    }
}

/** DESIGN.md §3: "Messaggi" 32sp/600 (-1.1 tracking) + a 40dp orb (tap -> opens [InboxAssistSheet],
 * [onEriSummaryTap]) + a `tune` icon. On the Fold list pane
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
    /** Request A's "Archivio" destination — a `tune`-menu entry, same reasoning as
     * [onOpenSettings]: a real door on this screen, not a 4th group buried in the main scroll
     * (see [ChatListScreen]'s own doc on [ChatListScreen.archiveMode]). */
    archivedCount: Int = 0,
    onOpenArchive: () -> Unit = {},
) {
    val c = BrainTheme.colors
    val eriSummaryCd = stringResource(Res.string.eri_summary_cd)
    var settingsMenuOpen by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 20.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(
            stringResource(Res.string.messaggi_list_title),
            style = BrainType.display.copy(
                fontSize = if (isFoldWidth) 28.sp else 32.sp,
                lineHeight = if (isFoldWidth) 30.sp else 34.sp,
            ),
            color = c.t1,
            modifier = Modifier.weight(1f),
        )
        if (isFoldWidth) {
            BrainButton(stringResource(Res.string.fab_new_label), onNewChat, icon = Icons.Rounded.Create, height = 36.dp)
        }
        Box(
            Modifier.minimumInteractiveComponentSize().clip(CircleShape).clickable(role = Role.Button, onClick = onEriSummaryTap)
                .semantics { contentDescription = eriSummaryCd },
            contentAlignment = Alignment.Center,
        ) { EriOrb(size = 40.dp, style = OrbStyle.TopBar) }
        Box {
            BrainOutlineIconButton(Icons.Rounded.Tune, stringResource(Res.string.open_settings), { settingsMenuOpen = true }, size = 40.dp)
            DropdownMenu(expanded = settingsMenuOpen, onDismissRequest = { settingsMenuOpen = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.archive_destination, archivedCount)) },
                    onClick = { settingsMenuOpen = false; onOpenArchive() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.open_settings)) },
                    onClick = { settingsMenuOpen = false; onOpenSettings() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.sign_out)) },
                    onClick = { settingsMenuOpen = false; onSignOut() },
                )
            }
        }
    }
}

/** The separate Archivio destination's own header (request A: "non la vedo in tutte, ma va in
 * una sezione archivio" — see [ChatListScreen]'s own doc on [ChatListScreen.archiveMode] for why
 * this is a distinct destination rather than a 4th group card). Deliberately plain: a back arrow
 * + title, no ERI orb (nothing here for it to summarise — archived chats are, by definition, the
 * ones the owner chose to stop seeing day to day), no `tune` menu (sign-out/settings already have a
 * door on the normal Lista header this one replaces). */
@Composable
private fun ArchiveListHeader(onBack: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        BrainOutlineIconButton(Icons.Rounded.ArrowBack, stringResource(Res.string.back), onBack, size = 40.dp)
        Text(stringResource(Res.string.archive_title), style = BrainType.display.copy(fontSize = 22.sp), color = c.t1)
    }
}

/** A room the server named in `GET /v1/messaging/pending-replies` that this phone has not (yet,
 * or ever) synced — a different homeserver account, a room left in the meantime, or simply not
 * synced yet — must never reach [ChatListScreen]'s own `onOpenRoomId`, which (same contract as
 * [MessaggiApp]'s `openRoomId`/`LaunchTarget.OpenRoom` handling) is never set to an id that is not
 * actually present among [rooms]: resolving it here, once, is simpler than teaching every single
 * caller of this screen the same dangling-id check. A pure function, unit-testable on its own. */
internal fun resolvablePendingReplies(entries: List<PendingReply>, rooms: List<ChatRoom>): List<PendingReply> {
    val knownIds = rooms.asSequence().map { it.roomId }.toSet()
    return entries.filter { it.roomId in knownIds }
}

/** At most this many rows shown directly before the "altri N" affordance — the server itself
 * already caps the WHOLE list at 5 (SPEC), so the collapsed/expanded difference here is only ever
 * 3 vs. up to 5, never a long scroll: a plain [Column], never a nested [LazyColumn] (which crashes
 * with an infinite-height measurement error inside this screen's own outer `LazyColumn` item). */
private const val PENDING_REPLIES_INLINE_ROWS = 3

/** Roadmap item 7 ("who you haven't replied to") — the one ERI card in Lista (DESIGN.md's
 * "one AI-card look" rule, lilac-tinted: no second visual treatment invented). Used to coexist
 * with a second, placeholder-only card ([ChatListScreen]'s own doc on why it was removed) — this
 * is now the only one, since it shows real server data instead of a local heuristic.
 * [unavailable] renders the 503
 * `messaging.matrix_not_configured`/`messaging.owner_not_configured` case as a short generic
 * line instead of the usual rows — still dismissible, per the explicit design requirement that
 * this card "never nags with something that can't be dismissed". */
@Composable
private fun PendingRepliesCard(
    entries: List<PendingReply>,
    unavailable: Boolean,
    expanded: Boolean,
    onToggleExpanded: () -> Unit,
    onDismiss: () -> Unit,
    onOpenRoom: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    EriCard(
        modifier,
        trailing = {
            IconButton(onClick = onDismiss, modifier = Modifier.size(24.dp)) {
                Icon(
                    Icons.Rounded.Close, contentDescription = stringResource(Res.string.pending_replies_dismiss_cd),
                    tint = c.t3, modifier = Modifier.size(16.dp),
                )
            }
        },
    ) {
        Text(
            stringResource(Res.string.pending_replies_title), style = BrainType.bodySmall.copy(fontWeight = FontWeight.SemiBold),
            color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
        )
        if (unavailable) {
            Text(stringResource(Res.string.pending_replies_unavailable), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 6.dp))
            return@EriCard
        }
        val visible = if (expanded) entries else entries.take(PENDING_REPLIES_INLINE_ROWS)
        Column(Modifier.padding(top = 6.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            visible.forEach { entry -> PendingReplyRow(entry, onClick = { onOpenRoom(entry.roomId) }) }
        }
        val hiddenCount = entries.size - PENDING_REPLIES_INLINE_ROWS
        if (hiddenCount > 0) {
            Text(
                if (expanded) stringResource(Res.string.pending_replies_collapse) else pluralStringResource(Res.plurals.pending_replies_more, hiddenCount, hiddenCount),
                style = BrainType.meta, color = c.aqua, modifier = Modifier.padding(top = 10.dp).clickable(onClick = onToggleExpanded),
            )
        }
    }
}

@Composable
private fun PendingReplyRow(entry: PendingReply, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val hoursLabel = formatHoursAgo(entry.hoursSince)
    val rowCd = stringResource(Res.string.pending_replies_row_cd, entry.contactName, hoursLabel, entry.gloss)
    Column(
        Modifier.fillMaxWidth().clickable(onClick = onClick).semantics { contentDescription = rowCd },
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                entry.contactName, style = BrainType.bodySmall.copy(fontWeight = FontWeight.SemiBold), color = c.t1,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false),
            )
            Text(hoursLabel, style = BrainType.meta, color = c.t3)
        }
        Text(entry.gloss, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

/** DESIGN.md §3's header orb, now wired to something real (see [ChatListScreen]'s own doc on
 * [ChatListScreen.onEriSummaryTap]): a [ModalBottomSheet] — the SAME convention `app-phone`/
 * `app-chat`/`app-tasks` already use for a bottom-anchored action surface (a first for THIS
 * module, not a new mechanism for the app family) — with two sections:
 *
 * - **Suggerimenti**: [pendingRepliesUi]/[resolvedPendingReplies] AS-IS, the exact same
 *   `GET /v1/messaging/pending-replies` data [PendingRepliesCard] shows (never refetched here —
 *   [MessaggiApp] owns that call). This is the "I dismissed the list card but still want the
 *   suggestions" escape hatch the owner explicitly asked for: dismissing that card only ever hides
 *   IT ([ChatListScreen]'s own `showPendingReplies` condition, gated on
 *   `pendingRepliesDismissed`) — this sheet has no such gate, so the underlying data stays
 *   reachable from the orb no matter how many times the inline card was dismissed. [resolvedPendingReplies]
 *   is already filtered against synced rooms by the caller ([resolvablePendingReplies]'s own
 *   contract) — this composable never has to know about dangling ids.
 * - **Chiedi a ERI**: `POST /v1/messaging/inbox-ask` ([MessaggiViewModel.askInboxEri]) — a
 *   free-form question answered from context the SERVER gathers itself across the same overdue
 *   rooms, not one open conversation's uploaded messages (that version is [ConversationScreen]'s
 *   own `ChatAssistPanel`/`chat-ask`). [InboxAskSection]'s input box stays visible in every
 *   state, unlike that per-conversation panel (which hides it once `Done`, relying on a full
 *   dismiss/reopen to ask again): this sheet is reopened from the SAME orb every time, so asking
 *   a follow-up without that round trip matters more here.
 *
 * [askState]/[onAsk] are [MessaggiViewModel.inboxAsk]/[askInboxEri] — deliberately NOT reset on
 * [onDismiss]: a swipe-to-dismiss must not silently cancel a ~57s answer in flight (see that
 * ViewModel property's own doc). Reopening the sheet simply shows whatever [askState] currently
 * is, Loading included.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun InboxAssistSheet(
    pendingRepliesUi: PendingRepliesUi,
    resolvedPendingReplies: List<PendingReply>,
    onOpenRoomId: (String) -> Unit,
    askState: ChatAssistState,
    onAsk: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = c.bg, contentColor = c.t1) {
        Column(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp)
                .navigationBarsPadding().imePadding().verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EriOrb(size = 32.dp, style = OrbStyle.Avatar)
                Text(stringResource(Res.string.inbox_assist_title), style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1)
            }
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    stringResource(Res.string.inbox_assist_suggestions_title),
                    style = BrainType.bodySmall.copy(fontWeight = FontWeight.SemiBold), color = c.t2,
                )
                // Loading/Unavailable/Idle-or-Hidden all render the SAME short, honest line
                // (unlike the list card, which hides entirely for the two fail-quiet cases): this
                // panel was explicitly opened by tapping the orb, so showing nothing with no
                // explanation would read as broken rather than as "legitimately nothing pending".
                when (pendingRepliesUi) {
                    PendingRepliesUi.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        CircularProgressIndicator(strokeWidth = 2.dp, color = c.lilac, modifier = Modifier.size(16.dp))
                    }
                    PendingRepliesUi.Unavailable, PendingRepliesUi.Idle, PendingRepliesUi.Hidden ->
                        Text(stringResource(Res.string.pending_replies_unavailable), style = BrainType.meta, color = c.t3)
                    is PendingRepliesUi.Loaded ->
                        if (resolvedPendingReplies.isEmpty()) {
                            Text(stringResource(Res.string.inbox_assist_suggestions_empty), style = BrainType.meta, color = c.t3)
                        } else {
                            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                resolvedPendingReplies.forEach { entry ->
                                    PendingReplyRow(entry, onClick = { onDismiss(); onOpenRoomId(entry.roomId) })
                                }
                            }
                        }
                }
            }
            HorizontalDivider(color = c.line)
            InboxAskSection(askState, onAsk)
            Spacer(Modifier.size(4.dp))
        }
    }
}

/** [InboxAssistSheet]'s "Chiedi a ERI" section — input box + submit, same visual language as
 * [ConversationScreen]'s own `ChatAssistPanel` but without that composable's own title/close row
 * (the sheet above already has one) and WITHOUT hiding the input once [state] is `Done`: see
 * [InboxAssistSheet]'s own doc for why re-asking without a dismiss/reopen round trip matters more
 * for this always-available panel than for the per-conversation one. */
@Composable
private fun InboxAskSection(state: ChatAssistState, onAsk: (String) -> Unit) {
    val c = BrainTheme.colors
    var input by rememberSaveable { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(
            stringResource(Res.string.inbox_assist_ask_title),
            style = BrainType.bodySmall.copy(fontWeight = FontWeight.SemiBold), color = c.t2,
        )
        when (state) {
            ChatAssistState.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CircularProgressIndicator(strokeWidth = 2.dp, color = c.lilac, modifier = Modifier.size(16.dp))
                Text(stringResource(Res.string.chat_assist_thinking), style = BrainType.bodySmall, color = c.t2)
            }
            // No `heightIn` cap here, unlike `ChatAssistPanel`'s own Done branch: THAT composable
            // pairs its cap with its own `verticalScroll`, but this sheet's outer `Column` is
            // already one scrollable region (see `InboxAssistSheet`) — a second, nested scroll
            // container here would fight it instead of just letting a long answer flow.
            is ChatAssistState.Done -> Text(
                state.text.ifBlank { stringResource(Res.string.chat_assist_empty) }, style = BrainType.bodySmall, color = c.t1,
            )
            is ChatAssistState.Failed -> Text(chatAssistErrorText(state.code), style = BrainType.bodySmall, color = c.rose)
            ChatAssistState.Idle -> {}
        }
        OutlinedTextField(
            value = input, onValueChange = { input = it },
            label = { Text(stringResource(Res.string.chat_assist_question_label)) },
            modifier = Modifier.fillMaxWidth(),
        )
        Button(
            onClick = { onAsk(input.trim()) },
            enabled = input.isNotBlank() && state !is ChatAssistState.Loading,
            modifier = Modifier.align(Alignment.End),
        ) { Text(stringResource(Res.string.chat_assist_ask_button)) }
    }
}

/** How long ago [PendingReply.hoursSince] was, bucketed into "less than an hour"/N hours/N days —
 * no existing duration-formatting helper in this module covers an elapsed-time-ago reading
 * ([formatTime] below is a clock time, [formatDuration] in `MediaBubbles.kt` is a mm:ss playback
 * position), so this is new, but pure/unit-testable on its own, same discipline as every other
 * formatting helper in this file. Rounds to the nearest whole unit — never 0 ("0 hours ago" reads
 * as broken, not precise), and rounds UP to at least 1 day past the 24h boundary rather than ever
 * showing "24 hours". */
internal sealed interface HoursAgoBucket {
    data object LessThanAnHour : HoursAgoBucket
    data class Hours(val count: Int) : HoursAgoBucket
    data class Days(val count: Int) : HoursAgoBucket
}

internal fun hoursAgoBucket(hoursSince: Double): HoursAgoBucket {
    val h = hoursSince.coerceAtLeast(0.0)
    return when {
        h < 1.0 -> HoursAgoBucket.LessThanAnHour
        h < 23.5 -> HoursAgoBucket.Hours(h.roundToInt().coerceIn(1, 23))
        else -> HoursAgoBucket.Days((h / 24.0).roundToInt().coerceAtLeast(1))
    }
}

@Composable
internal fun formatHoursAgo(hoursSince: Double): String = when (val bucket = hoursAgoBucket(hoursSince)) {
    HoursAgoBucket.LessThanAnHour -> stringResource(Res.string.duration_less_than_hour)
    is HoursAgoBucket.Hours -> pluralStringResource(Res.plurals.duration_hours, bucket.count, bucket.count)
    is HoursAgoBucket.Days -> pluralStringResource(Res.plurals.duration_days, bucket.count, bucket.count)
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
    channelOverrides: Map<String, Boolean> = emptyMap(),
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
        AccountChip(stringResource(Res.string.filter_unread_only), selected = unreadOnly, unread = unreadRoomCount, app = null, onClick = onToggleUnreadOnly)
        if (showCategoryChips && categories.isNotEmpty()) {
            AccountFilterChipsRow(
                categories = categories, rooms = rooms, selected = selected, onSelect = onSelectCategory,
                channelOverrides = channelOverrides,
                modifier = Modifier.weight(1f),
            )
        }
    }
}

/** DESIGN.md §3 account-filter chips: "Tutte" (no app badge, total unread) then one chip per
 * known [ChatCategory] (app badge + its own label + its own unread count), then "Canali" last
 * (feature request: "dopo i vari servizi RCS, whatsapp 1 whatsapp 2 e poi il filtro Canali" — so
 * every channel across every account is one tap away, no scrolling to the bottom of the list
 * needed). Unread counts come from the full, unfiltered [rooms] — independent of the free-text
 * search, like a chat app's tab badges normally are. [contentPadding] has no leading inset: this
 * row is only ever placed right after the "Non lette" toggle in [FilterChipsRow], which already
 * supplies the screen's own 20dp leading edge — doubling it here would open a visible gap between
 * the toggle and "Tutte".
 *
 * "Canali" always renders, even with zero channel rooms today — same convention as every other
 * chip here (an account with no rooms yet still gets a chip), and [selected]/[onSelect] treat
 * [CHANNELS_FILTER_ID] as one more value of the same single-select dimension (selecting it
 * deselects any account chip, exactly like "Tutte" vs. a specific account), never a second,
 * independently-combinable toggle like "Non lette" — see [ChatListScreen]'s own doc on why that
 * one, unlike this, had to stay separate. */
@Composable
private fun AccountFilterChipsRow(
    categories: List<ChatCategory>,
    rooms: List<ChatRoom>,
    selected: String?,
    onSelect: (String?) -> Unit,
    modifier: Modifier = Modifier,
    channelOverrides: Map<String, Boolean> = emptyMap(),
) {
    val totalUnread = remember(rooms) { totalUnreadCount(rooms) }
    LazyRow(
        modifier.fillMaxWidth(),
        contentPadding = PaddingValues(end = 20.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item {
            AccountChip(stringResource(Res.string.category_all), selected = selected == null, unread = totalUnread, app = null) { onSelect(null) }
        }
        items(categories, key = { it.id }) { category ->
            val unread = remember(rooms, category.id) { unreadCountFor(category, rooms) }
            val app = messagingAppFor(category.source, messagingAppIndexForCategory(category, categories))
            AccountChip(shortChipLabel(category), selected == category.id, unread, app) { onSelect(category.id) }
        }
        item(key = CHANNELS_FILTER_ID) {
            val unread = remember(rooms, channelOverrides) { channelUnreadCount(rooms, channelOverrides) }
            AccountChip(stringResource(Res.string.group_channels), selected == CHANNELS_FILTER_ID, unread, channelsMessagingApp()) { onSelect(CHANNELS_FILTER_ID) }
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
    MessaggiChip(
        label = label, selected = selected, onClick = onClick, count = unread,
        leading = app?.let { badge ->
            {
                Box(Modifier.size(22.dp).clip(CircleShape).background(badge.color), contentAlignment = Alignment.Center) {
                    Icon(badge.icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(13.dp))
                }
            }
        },
    )
}

private fun ChatRoom.matchesSearch(query: String): Boolean {
    val q = query.trim()
    return displayName.contains(q, ignoreCase = true) || (lastMessage?.body?.contains(q, ignoreCase = true) == true) ||
        searchBodies.any { it.contains(q, ignoreCase = true) } // SMS text that only exists on this phone
}

/** Sentinel [selectedCategory] value for the "Canali" filter chip (feature request: "potresti
 * aggiungere dopo i vari servizi RCS, whatsapp 1 whatsapp 2 e poi il filtro Canali" — a direct,
 * no-scrolling way to jump to the Canali group instead of only finding it at the bottom of the
 * list). Never a real [ChatCategory.id]: those are either a WhatsApp account space's own
 * `m.room.name` (a bridge-chosen name, e.g. a phone number string — see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.categories]) or the constant
 * `"sms-rcs"` — neither is ever this literal sentinel string, so there is no collision in
 * practice, even though nothing technically forbids a bridge from someday naming a space
 * `"__channels__"`. Deliberately NOT a
 * [ChatCategory] in [MessaggiViewModel.categories] itself: a channel is an account-agnostic,
 * Matrix-native signal (see [io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel]'s own
 * doc), so "Canali" means "every channel room across every account", never "the channels of one
 * specific account" — a real category entry would imply the latter. */
internal const val CHANNELS_FILTER_ID = "__channels__"

/** The single source of truth for what [selectedCategory] means for ONE room — shared by
 * [filterRooms] (the Lista screen), [pickDefaultRoomId]/the Fold default-room effect (both in
 * MessaggiApp.kt), and the "Non lette" chip's own per-category unread count (see
 * [ChatListScreen]'s own `categoryRooms`): `null` matches everything, [CHANNELS_FILTER_ID] matches
 * [isChannelRoom] regardless of account, anything else matches that one [ChatCategory.id]
 * normally. Pulling this out, rather than duplicating the `when` at each call site, is what
 * guarantees the Canali chip's selection, the Fold "never empty" default room, and the unread
 * badge next to the chip row never drift apart on what "Canali selected" means — the same class
 * of silent-drift bug this codebase has hit before with duplicated filter logic. */
internal fun matchesCategorySelection(room: ChatRoom, selectedCategory: String?, channelOverrides: Map<String, Boolean> = emptyMap()): Boolean =
    when (selectedCategory) {
        null -> true
        CHANNELS_FILTER_ID -> isChannelRoom(room, channelOverrides)
        else -> room.categories.any { it.id == selectedCategory }
    }

/** [ChatListScreen]'s own `filtered` computation, pulled out as a plain function so it is
 * unit-testable without Compose (same shape as [pickDefaultRoomId] in MessaggiApp.kt). The three
 * ORIGINAL conditions are independent and all apply together — a room must pass EVERY one of them
 * (category, unread-only, search), never just one: this is what lets "WA IT" + "Non lette"
 * narrow down to unread WA IT chats specifically, the whole point of keeping the unread toggle a
 * separate control from the account chips (see [ChatListScreen]'s own doc).
 *
 * [showArchived] (feature request: "la metto in archivio... non la vedo in tutte, ma va in una
 * sezione archivio") is a fourth, ALSO independent condition, added on top rather than folded into
 * the other three: the normal Lista screen always passes `false` (archived rooms never show
 * there, regardless of category/unread/search), and the separate Archivio destination always
 * passes `true` (showing ONLY archived rooms, still narrowable by the same search box) — never
 * both or neither. Defaults to `false` so every existing call site/test keeps its old behaviour
 * unchanged.
 *
 * [selectedCategory] == [CHANNELS_FILTER_ID] (the "Canali" chip) replaces the normal per-account
 * category match with [isChannelRoom] via [matchesCategorySelection] — see that function's own
 * doc. The result is every channel room across every account, pinned ones included; grouping it
 * back into Fissate/Chat/Canali cards downstream ([groupRooms]) then naturally collapses to just
 * Fissate (if any are pinned) + Canali, because the Chat bucket is empty and [chatGroup] already
 * skips an empty group — no separate "only show one card" branch needed here. */
internal fun filterRooms(
    rooms: List<ChatRoom>,
    selectedCategory: String?,
    unreadOnly: Boolean,
    query: String,
    showArchived: Boolean = false,
    channelOverrides: Map<String, Boolean> = emptyMap(),
): List<ChatRoom> =
    rooms.filter { room ->
        room.archived == showArchived &&
            matchesCategorySelection(room, selectedCategory, channelOverrides) &&
            (!unreadOnly || room.showsAsUnread) &&
            (query.isBlank() || room.matchesSearch(query))
    }

/** DESIGN.md §3 "CANALI": WhatsApp broadcast channels/newsletters, grouped apart from 1:1/group
 * chats so they do not bury a person's messages. Real signal (added this round, replacing the
 * earlier always-`false` stub — see the git history of this function for that honest gap and why
 * it existed): a room where the current user's own effective power level is LESS than the level
 * required to send a message there — "I am in this room but cannot post in it", which is exactly
 * a read-only broadcast channel's defining property, and a general Matrix-native signal rather
 * than a WhatsApp-bridge-specific heuristic (see
 * [io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel]'s own doc for how this was
 * derived and verified against real `power_levels` content).
 *
 * [overrides] is the manual "Sposta in Canali"/"Togli da Canali" override (feature request:
 * "posso farlo anche a mano io stesso dai settings della chat") — checked FIRST and, when present
 * for this room, wins outright over the automatic signal: the owner himself said auto-detection alone
 * would not be perfect, so a deliberate manual call must never be second-guessed by the power
 * level underneath it. */
internal fun isChannelRoom(room: ChatRoom, overrides: Map<String, Boolean> = emptyMap()): Boolean =
    overrides[room.roomId] ?: isChannelByPowerLevel(room.myPowerLevel, room.sendMessageRequiredLevel)

/** DESIGN.md §3 "Muted indicator": real signal now (see [ChatRoom.muted]'s own doc on where it
 * comes from — a Matrix push-rule override, read back from `/sync`'s global account data), no
 * longer the earlier always-`false` stub. */
private fun isMutedRoom(room: ChatRoom): Boolean = room.muted

/** The three mutually-exclusive groups [ChatListScreen] lays out (Fissate/Chat/Canali) — pulled
 * out as its own pure function so the exclusivity is unit-testable on its own and, more
 * importantly, GUARANTEED: before this function existed, [ChatListScreen] computed
 * `pinnedRooms = filtered.filter { it.pinned }` and `channelRooms = filtered.filter { isChannelRoom(it) }`
 * independently, so a room that was BOTH pinned AND a channel would show up in both groups —
 * harmless while [isChannelRoom] was a stub that always returned `false`, but a real crash
 * (`LazyColumn` throws on a duplicate `item` key — see [chatGroup]'s own `key` lambda) the moment
 * it stopped being one, which this round makes it. Pinned wins over channel (same precedence the
 * pre-existing code already implied): a pinned broadcast channel is still something the owner chose
 * to keep at the top, not something to bury in Canali just because it happens to also be
 * read-only for him. */
internal data class RoomGroups(val pinned: List<ChatRoom>, val chat: List<ChatRoom>, val channels: List<ChatRoom>)

internal fun groupRooms(rooms: List<ChatRoom>, channelOverrides: Map<String, Boolean> = emptyMap()): RoomGroups {
    val pinned = mutableListOf<ChatRoom>()
    val channels = mutableListOf<ChatRoom>()
    val chat = mutableListOf<ChatRoom>()
    for (room in rooms) {
        when {
            room.pinned -> pinned += room
            isChannelRoom(room, channelOverrides) -> channels += room
            else -> chat += room
        }
    }
    return RoomGroups(pinned, chat, channels)
}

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
 * typically carries (IT/EN/FR, this being the owner's own three languages across his bridged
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
    // SPEC §697: a captioned photo previews its caption (the kind icon beside it still says it is a photo).
    last.caption?.takeIf { it.isNotBlank() }?.let { return it.replace('\n', ' ') }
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
    rowActions: RowSwipeActions,
    selectedRoomId: String? = null,
) {
    if (rooms.isEmpty()) return
    item(key = "header-$title") {
        Overline(title, Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp))
    }
    itemsIndexed(rooms, key = { _, room -> "row-${room.roomId}" }) { _, room ->
        SwipeableListaRow(
            room = room, categories = categories, avatars = avatars,
            onOpen = onOpen, onTogglePin = onTogglePin, rowActions = rowActions,
            selected = room.roomId == selectedRoomId,
            modifier = brainAnimateItem(),
        )
    }
}

/** Bundles every swipe-action callback [chatGroup]'s rows need, so it (and [itemsIndexed] inside
 * it) takes one parameter instead of five — see [ChatListScreen]'s own doc on
 * [ChatListScreen.channelOverrides]/`onSetChannelOverride`/`onToggleArchive`/`onMute`/`onUnmute`
 * for what each one means. */
private data class RowSwipeActions(
    val channelOverrides: Map<String, Boolean>,
    val onSetChannelOverride: (ChatRoom, Boolean?) -> Unit,
    val onToggleArchive: (ChatRoom) -> Unit,
    val onMute: (ChatRoom, MuteDuration) -> Unit,
    val onUnmute: (ChatRoom) -> Unit,
    /** Swipe-RIGHT single action (feature request: "come su whatsapp... rimettere la chat come
     * da leggere") — see [SwipeableListaRow]'s own doc on why it is a toggle, not a one-way action:
     * [onMarkUnread] for a room currently showing read, [onMarkRead] for one already showing
     * unread (really, manually, or both). */
    val onMarkUnread: (ChatRoom) -> Unit = {},
    val onMarkRead: (ChatRoom) -> Unit = {},
)

/** Which manual override to APPLY next for [room], given a tap on "Sposta in Canali"/"Togli da
 * Canali" (request B: "posso farlo anche a mano"). A pure function so this is unit-testable with
 * made-up levels/overrides, no gesture/Compose state involved: the next override is simply the
 * OPPOSITE of [room]'s current (possibly already-overridden) classification — EXCEPT that if that
 * opposite happens to already match what the automatic power-level signal alone would say, the
 * override clears back to `null` instead of persisting a redundant local flag ("only meaningfully
 * different from the auto-detected state", per the feature request). */
internal fun nextChannelOverride(room: ChatRoom, overrides: Map<String, Boolean>): Boolean? {
    val next = !isChannelRoom(room, overrides)
    val auto = isChannelByPowerLevel(room.myPowerLevel, room.sendMessageRequiredLevel)
    return if (next == auto) null else next
}

/** Holds [SwipeableListaRow]'s own open/closed horizontal offset — NOT exclusive across rows (see
 * that composable's own doc on why). [leftMaxPx] (<= 0) is how far LEFT the row can slide to
 * reveal the Archivia/Silenzia/Canali tray behind it (swipe-left, PR #221); [rightMaxPx] (>= 0,
 * feature request: swipe-right to mark unread) is how far RIGHT it can slide to reveal the single
 * mark-unread/mark-read action on the other side. Either bound can be `0f` (no tray that
 * direction — [rightMaxPx] is `0f` outright when [SwipeableListaRow] decides the row has nothing
 * to show there, see its own doc), which already makes [isOpen] and the drag's own `coerceIn`
 * degrade correctly to "that direction never opens" with no separate branch needed. */
@Stable
private class SwipeRevealState {
    val offsetX = Animatable(0f)
    var leftMaxPx = 0f
    var rightMaxPx = 0f
    val isOpen: Boolean get() = offsetX.value < -0.5f || offsetX.value > 0.5f
    suspend fun close() = offsetX.animateTo(0f, tween(SWIPE_ANIMATION_MS))
}

@Composable
private fun rememberSwipeRevealState(): SwipeRevealState = remember { SwipeRevealState() }

private const val SWIPE_ANIMATION_MS = 180

/**
 * [ChatListScreen]'s own `ListaRow` + the swipe-to-reveal actions behind it on BOTH sides:
 * swipe-LEFT (PR #221, feature request A: "se scrollo verso sinistra la chat, posso accedere ai
 * settings della chat stessa") reveals the Archivia/Silenzia/Canali tray; swipe-RIGHT (feature
 * request: "come su whatsapp... rimettere la chat come da leggere") reveals a single
 * mark-unread/mark-read action, the opposite direction from the first three on purpose — WhatsApp
 * itself uses the same left/right split for "more actions" vs. "the one you want most often".
 *
 * A hand-rolled horizontal drag ([Modifier.draggable], not Material3's `SwipeToDismissBox`): that
 * API (see `TaskRowItem` in app-tasks / `Lists.kt` in app-phone for this app family's own uses of
 * it) is shaped for ONE action per swipe direction that fires and the row either stays or is
 * gone — not a ROW of several buttons staying revealed behind the card while swiped, which is
 * what three independent actions (Archivia/Silenzia/Canali) need here; forcing that shape into
 * `SwipeToDismissBox`'s `confirmValueChange` (which snaps back immediately, see `TaskRowItem`'s
 * own `state` — exactly the opposite of "stay open") would have fought the API more than this
 * plain drag does. The same drag state machine now just has a SECOND, independent bound
 * ([SwipeRevealState.rightMaxPx]) on the positive side, rather than a second parallel gesture
 * system — [draggable]'s `coerceIn` and this composable's `onDragStopped` already treat negative
 * and positive the same way, symmetrically.
 *
 * The right-side action is a TOGGLE, not a one-way "mark unread": a room already showing unread
 * (really, manually, or both — [ChatRoom.showsAsUnread]) shows "Segna come letto" instead, which
 * calls the EXACT SAME flow opening the room would (a real read receipt AND clearing
 * `m.marked_unread`, see [MessaggiViewModel.markRead]'s own doc) — chosen over omitting the
 * reverse action entirely (the owner can always just open the chat to mark it read) because it costs
 * a handful of lines and matches WhatsApp's own swipe-right behaviour exactly, which is the
 * explicit reference this feature request named.
 *
 * Each row owns its own [SwipeRevealState] — NOT a single shared "only one open at a time"
 * controller. A reasonable simplification (not the full WhatsApp-style behaviour) for a
 * single-user app whose list is never more than a few dozen rows deep; the row's own tap handler
 * still closes ITSELF first on a tap while open, rather than opening the room underneath a still-
 * revealed tray, which is the behaviour that actually matters here.
 */
@Composable
private fun SwipeableListaRow(
    room: ChatRoom,
    categories: List<ChatCategory>,
    avatars: AvatarLoader,
    onOpen: (ChatRoom) -> Unit,
    onTogglePin: (ChatRoom) -> Unit,
    rowActions: RowSwipeActions,
    selected: Boolean,
    modifier: Modifier = Modifier,
) {
    val swipe = rememberSwipeRevealState()
    val scope = rememberCoroutineScope()
    val density = LocalDensity.current
    val leftActionsWidth = SWIPE_ACTION_WIDTH * 3
    swipe.leftMaxPx = with(density) { -leftActionsWidth.toPx() }
    val isChannel = isChannelRoom(room, rowActions.channelOverrides)
    val isUnread = room.showsAsUnread
    swipe.rightMaxPx = with(density) { SWIPE_ACTION_WIDTH.toPx() }
    // TalkBack / Switch Access cannot swipe: the same actions as the tray, offered as custom actions of the row
    val archiveLabel = stringResource(if (room.archived) Res.string.action_unarchive else Res.string.action_archive)
    val unmuteLabel = stringResource(Res.string.action_unmute)
    val readLabel = stringResource(if (isUnread) Res.string.action_mark_read else Res.string.action_mark_unread)
    val channelLabel = stringResource(if (isChannel) Res.string.action_remove_from_channels else Res.string.action_move_to_channels)
    val a11yActions = listOfNotNull(
        CustomAccessibilityAction(readLabel) { if (isUnread) rowActions.onMarkRead(room) else rowActions.onMarkUnread(room); true },
        CustomAccessibilityAction(archiveLabel) { rowActions.onToggleArchive(room); true },
        if (room.muted) CustomAccessibilityAction(unmuteLabel) { rowActions.onUnmute(room); true } else null,
        CustomAccessibilityAction(channelLabel) { rowActions.onSetChannelOverride(room, nextChannelOverride(room, rowActions.channelOverrides)); true },
    )
    Box(modifier.fillMaxWidth()) {
        Row(
            Modifier.matchParentSize(),
            horizontalArrangement = Arrangement.End,
        ) {
            SwipeActionButton(
                icon = if (room.archived) Icons.Rounded.Unarchive else Icons.Rounded.Archive,
                label = stringResource(if (room.archived) Res.string.action_unarchive else Res.string.action_archive),
                width = SWIPE_ACTION_WIDTH,
                onClick = { scope.launch { swipe.close() }; rowActions.onToggleArchive(room) },
            )
            if (room.muted) {
                SwipeActionButton(
                    icon = Icons.Rounded.NotificationsActive,
                    label = stringResource(Res.string.action_unmute),
                    width = SWIPE_ACTION_WIDTH,
                    onClick = { scope.launch { swipe.close() }; rowActions.onUnmute(room) },
                )
            } else {
                var durationMenuOpen by remember { mutableStateOf(false) }
                Box(Modifier.fillMaxHeight()) {
                    SwipeActionButton(
                        icon = Icons.Rounded.NotificationsOff,
                        label = stringResource(Res.string.action_mute),
                        width = SWIPE_ACTION_WIDTH,
                        onClick = { durationMenuOpen = true },
                    )
                    MuteDurationMenu(
                        expanded = durationMenuOpen,
                        onDismiss = { durationMenuOpen = false },
                        onSelect = { duration -> durationMenuOpen = false; scope.launch { swipe.close() }; rowActions.onMute(room, duration) },
                    )
                }
            }
            SwipeActionButton(
                icon = Icons.Rounded.Campaign,
                label = stringResource(if (isChannel) Res.string.action_remove_from_channels else Res.string.action_move_to_channels),
                width = SWIPE_ACTION_WIDTH,
                onClick = {
                    scope.launch { swipe.close() }
                    rowActions.onSetChannelOverride(room, nextChannelOverride(room, rowActions.channelOverrides))
                },
            )
        }
        Row(
            Modifier.matchParentSize(),
            horizontalArrangement = Arrangement.Start,
        ) {
            SwipeActionButton(
                icon = if (isUnread) Icons.Rounded.MarkChatRead else Icons.Rounded.MarkChatUnread,
                label = stringResource(if (isUnread) Res.string.action_mark_read else Res.string.action_mark_unread),
                width = SWIPE_ACTION_WIDTH,
                onClick = {
                    scope.launch { swipe.close() }
                    if (isUnread) rowActions.onMarkRead(room) else rowActions.onMarkUnread(room)
                },
            )
        }
        Box(
            Modifier.offset { IntOffset(swipe.offsetX.value.roundToInt(), 0) }
                .semantics { customActions = a11yActions }
                .draggable(
                    orientation = Orientation.Horizontal,
                    state = rememberDraggableState { delta ->
                        scope.launch { swipe.offsetX.snapTo((swipe.offsetX.value + delta).coerceIn(swipe.leftMaxPx, swipe.rightMaxPx)) }
                    },
                    onDragStopped = { velocity ->
                        scope.launch {
                            val current = swipe.offsetX.value
                            // Settled by the SIGN of the current offset, not just its magnitude:
                            // a fling that overshoots past zero (e.g. from a left-open row) must
                            // settle back to 0, never jump straight to the opposite tray.
                            val target = when {
                                current < 0f -> if (current < swipe.leftMaxPx / 2 || velocity < -VELOCITY_OPEN_THRESHOLD) swipe.leftMaxPx else 0f
                                current > 0f -> if (current > swipe.rightMaxPx / 2 || velocity > VELOCITY_OPEN_THRESHOLD) swipe.rightMaxPx else 0f
                                else -> 0f
                            }
                            swipe.offsetX.animateTo(target, tween(SWIPE_ANIMATION_MS))
                        }
                    },
                ),
        ) {
            ListaRow(
                room, categories, avatars,
                // A tap while a tray is open (either side) closes it instead of opening the room
                // underneath — see this composable's own doc on why that matters more than a
                // shared "only one open at a time" controller across rows.
                onClick = { if (swipe.isOpen) scope.launch { swipe.close() } else onOpen(room) },
                onLongPress = { onTogglePin(room) },
                selected = selected,
            )
        }
    }
}

private val SWIPE_ACTION_WIDTH = 72.dp
private const val VELOCITY_OPEN_THRESHOLD = 800f

/** One button of the swipe-reveal tray — neutral/monochrome (icon + label both `c.t2`/`c.t1`),
 * never rose: archiving/muting/re-categorising are view-organisation actions, not destructive
 * ones, so they stay out of the rose-for-destructive convention the rest of this design language
 * reserves for an actual delete (see the restyle's own "colour only from the orb, badges, and
 * rose for destructive" rule). */
@Composable
private fun SwipeActionButton(icon: ImageVector, label: String, width: Dp, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(
        Modifier.width(width).fillMaxHeight().background(c.s2)
            .clickable(onClick = onClick)
            .padding(horizontal = 6.dp, vertical = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Icon(icon, contentDescription = null, tint = c.t1, modifier = Modifier.size(20.dp))
        Text(
            label, style = BrainType.meta, color = c.t2,
            maxLines = 2, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = 2.dp),
        )
    }
}

/** The "Silenzia" duration picker (feature request: "per sempre, o per tipo 8 ore, 1 giorno, 1
 * settimana") — a plain `DropdownMenu` anchored on the action button, same reusable pattern
 * [MessaggiListHeader]'s own `tune` menu already uses, rather than a new sheet/dialog shape.
 * Order: forever first (the one the owner said first — "per sempre, o..."), then shortest to longest
 * timed option, matching his own phrasing order ("8 ore, 1 giorno, 1 settimana").
 *
 * Internal (not `private`): "Info chat" (`InfoChatScreen.kt`) reuses this EXACT picker for its own
 * "Silenzia" row rather than a second copy — the swipe tray and that row are two different entry
 * points into the identical mute action. */
@Composable
internal fun MuteDurationMenu(expanded: Boolean, onDismiss: () -> Unit, onSelect: (MuteDuration) -> Unit) {
    DropdownMenu(expanded = expanded, onDismissRequest = onDismiss) {
        DropdownMenuItem(text = { Text(stringResource(Res.string.mute_forever)) }, onClick = { onSelect(MuteDuration.FOREVER) })
        DropdownMenuItem(text = { Text(stringResource(Res.string.mute_8h)) }, onClick = { onSelect(MuteDuration.HOURS_8) })
        DropdownMenuItem(text = { Text(stringResource(Res.string.mute_1d)) }, onClick = { onSelect(MuteDuration.DAY_1) })
        DropdownMenuItem(text = { Text(stringResource(Res.string.mute_1w)) }, onClick = { onSelect(MuteDuration.WEEK_1) })
    }
}

/** DESIGN.md §3 "Row": min height 70dp, 48dp avatar + app badge, name (600 weight if unread, 500
 * otherwise), mono time (`t1` if unread), a preview line with a leading kind-icon, an unread pill,
 * and a muted indicator next to the name — never the account's own phone number (see
 * [previewTextFor]'s doc). "Unread" here means [ChatRoom.showsAsUnread] (a real nonzero
 * [ChatRoom.unreadCount] OR the manual swipe-right flag) for every STYLING decision (bold name,
 * `t1` time) — but the trailing indicator itself still distinguishes the two: a real count shows
 * the actual [BrainBadge] number, a manual-only mark (zero real unread messages) shows a plain
 * dot instead, never a fabricated nonzero count (feature request: "come su whatsapp... rimettere
 * la chat come da leggere" — see [ChatRoom.manuallyMarkedUnread]'s own doc). */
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
    val unread = room.showsAsUnread
    // SPEC §682: a flat row on the screen background (not a bordered card) with a hairline divider
    // inset to the text; opaque, because it slides over the swipe trays.
    val cardColor = if (selected) c.s2 else c.bg
    val lineColor = c.line
    val dividerStart = with(LocalDensity.current) { (ROW_PADDING_H + ROW_AVATAR + ROW_GAP).toPx() }
    val mutedCd = stringResource(Res.string.muted_cd)
    val readCd = stringResource(Res.string.read_label)
    val unreadCd = if (room.unreadCount > 0) pluralStringResource(Res.plurals.unread_messages_cd, room.unreadCount, room.unreadCount) else null
    val channelCd = stringResource(
        when (room.source) {
            RoomSource.WHATSAPP -> Res.string.channel_whatsapp_cd
            RoomSource.SMS_RCS -> Res.string.channel_sms_cd
            RoomSource.INSTAGRAM -> Res.string.channel_instagram_cd
            RoomSource.OTHER -> Res.string.channel_other_cd
        },
    )
    val stateCd = listOfNotNull(channelCd, unreadCd, if (isMutedRoom(room)) mutedCd else null).joinToString(", ")
    Row(
        modifier.fillMaxWidth().heightIn(min = 72.dp)
            .background(cardColor)
            .drawBehind {
                drawLine(lineColor, Offset(dividerStart, size.height - 0.5f), Offset(size.width, size.height - 0.5f), strokeWidth = 1f)
            }
            .combinedClickable(onClick = onClick, onLongClickLabel = stringResource(Res.string.a11y_pin_toggle), onLongClick = onLongPress)
            .semantics { stateDescription = stateCd }
            .padding(horizontal = ROW_PADDING_H, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(ROW_GAP),
    ) {
        val app = messagingAppFor(room.source, messagingAppIndexFor(room, categories))
        // The row is its own `s1`/`s2` card now (see this function's doc) — the badge's own ring
        // must take that colour too (stage 1's own rule: "callers on a card/chip/sheet pass
        // their own s1/s2"), not the screen `bg` default, or it would show a visible bg-coloured
        // halo around the badge on top of the card.
        ChatAvatar(room.displayName, room.avatarMxc, room.contactPhoneCandidate, avatars, size = ROW_AVATAR, app = app, badgeBorderColor = cardColor)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                val listSearch = LocalListSearch.current
                Text(
                    searchHighlighted(AnnotatedString(room.displayName), listSearch, c.amber),
                    style = BrainType.body.copy(fontSize = 16.sp, fontWeight = if (unread) FontWeight.SemiBold else FontWeight.Medium),
                    color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false),
                )
                if (isMutedRoom(room)) {
                    Icon(Icons.Rounded.NotificationsOff, contentDescription = mutedCd, tint = c.t3, modifier = Modifier.size(14.dp))
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                if (room.lastMessage?.mine == true && room.lastMessage?.readByOther == true) {
                    Icon(Icons.Rounded.DoneAll, contentDescription = readCd, tint = c.aqua, modifier = Modifier.size(14.dp))
                }
                previewKindIcon(room.lastMessage)?.let { icon ->
                    Icon(icon, contentDescription = null, tint = c.t3, modifier = Modifier.size(14.dp))
                }
                Text(
                    searchHighlighted(AnnotatedString(previewTextFor(room)), LocalListSearch.current, c.amber),
                    style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t3,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        Column(horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(4.dp)) {
            room.lastMessage?.let { last ->
                // SPEC §682: the time of an unread chat takes the accent colour, in a heavier weight.
                Text(
                    formatTime(last.timestampMillis),
                    style = BrainType.mono.copy(fontSize = 11.sp, fontWeight = if (unread) FontWeight.SemiBold else FontWeight.Normal),
                    color = if (unread) c.aqua else c.t3,
                )
            }
            if (room.unreadCount > 0) {
                // Bug fix (feature request: "se è silenziato vuol dire che non me ne frega
                // niente"): a muted room's OWN row still shows its real count (never hidden —
                // only excluded from AGGREGATE totals, see [totalUnreadCount]'s own doc), but
                // passive/outline rather than the usual alert-style solid fill, so it reads as
                // informational rather than demanding attention.
                if (room.muted) MutedUnreadBadge(room.unreadCount, cardColor, height = 20.dp) else BrainBadge(room.unreadCount, height = 20.dp)
            } else if (room.manuallyMarkedUnread) {
                // Manually marked unread with no REAL new messages: a plain dot, never a
                // fabricated "1" — see this function's own doc.
                UnreadDot()
            }
        }
    }
}

/** The list search text (SPEC §686), read by the rows to mark the match in name and preview. */
internal val LocalListSearch = androidx.compose.runtime.compositionLocalOf { "" }

private val ROW_PADDING_H = 20.dp
private val ROW_AVATAR = 48.dp
private val ROW_GAP = 12.dp

/** The manual-mark-unread indicator (see [ListaRow]'s own doc) — deliberately NOT [BrainBadge]
 * with a fake count: [BrainBadge] ends in a real client-visible number ("1", "99+") that a
 * careful user would expect to correspond to an actual unread message. */
@Composable
private fun UnreadDot(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Box(modifier.size(10.dp).clip(CircleShape).background(c.t1))
}

/** A muted room's own passive/outline unread count (see [ListaRow]'s own doc) — the exact outline
 * recipe PR #219 established for the account-index badge, so this reads consistently as
 * "informational, not demanding attention" rather than inventing a second convention: fill takes
 * the surrounding card's own colour (opaque, so the digit stays legible — this row is always on
 * [cardColor], never the bare screen `bg`), a `t2` ring, `t2` text. Kept local to this screen
 * (never [BrainBadge] itself) — it is this one call site's own styling choice, not a second
 * shared design-system primitive. */
@Composable
private fun MutedUnreadBadge(count: Int, cardColor: Color, modifier: Modifier = Modifier, height: Dp = 20.dp) {
    if (count <= 0) return
    val c = BrainTheme.colors
    Box(
        modifier.height(height).widthIn(min = height).clip(CircleShape).background(cardColor)
            .border(1.dp, c.t2, CircleShape).padding(horizontal = 5.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            if (count > 99) "99+" else count.toString(),
            style = BrainType.navLabel.copy(fontSize = BrainType.navLabel.fontSize * 0.95f), color = c.t2, maxLines = 1,
        )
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
    /** Set to e.g. `0`/`50` on a preview room to make it a channel (see [isChannelByPowerLevel])
     * — used by the "Canali" chip's own previews below. */
    myPowerLevel: Int = 0,
    sendMessageRequiredLevel: Int = 0,
    /** Feature request: swipe right to mark unread with no real new message — exercises the
     * "plain dot, never a fake badge number" rule (see [ListaRow]'s own doc). */
    manuallyMarkedUnread: Boolean = false,
    /** Bug fix (feature request: "se è silenziato vuol dire che non me ne frega niente") — see
     * [ListaRow]'s own doc on the passive/outline badge this triggers on the row, and
     * [totalUnreadCount]'s own doc on the exclusion from every aggregate total. */
    muted: Boolean = false,
) = ChatRoom(
    roomId = id, displayName = name, source = source,
    lastMessage = ChatMessage(
        eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = name, body = body,
        timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = false, msgtype = msgtype, mediaIsVoice = voice,
    ),
    unreadCount = unread, categories = setOf(category), pinned = pinned,
    myPowerLevel = myPowerLevel, sendMessageRequiredLevel = sendMessageRequiredLevel,
    manuallyMarkedUnread = manuallyMarkedUnread, muted = muted,
)

private val previewRooms = listOf(
    previewRoom("!1", "Alice", RoomSource.WHATSAPP, previewCategories[0], "Ci vediamo stasera?", unread = 2, pinned = true, minutesAgo = 4),
    previewRoom("!2", "Bob", RoomSource.WHATSAPP, previewCategories[0], "Il codice è 48213, grazie!", unread = 1, minutesAgo = 20),
    // Muted WITH real unread messages (bug fix): its own row still shows the real count (4),
    // passive/outline rather than [BrainBadge]'s usual solid fill — see [MutedUnreadBadge]'s own
    // doc — but is excluded from [unreadRoomCount]/the chip badges above it.
    previewRoom("!3", "Team Cantina", RoomSource.SMS_RCS, previewCategories[1], "Vocale ricevuto", unread = 4, msgtype = "m.audio", voice = true, minutesAgo = 60, muted = true),
    previewRoom("!4", "Carla", RoomSource.WHATSAPP, previewCategories[0], "Foto inviata", msgtype = "m.image", minutesAgo = 180),
    // Swipe-right-to-mark-unread preview: zero real unread messages, only the manual flag — shows
    // the plain dot ([ListaRow]'s own doc), never a fabricated "1".
    previewRoom("!6", "Davide", RoomSource.WHATSAPP, previewCategories[0], "Ok perfetto, a dopo!", minutesAgo = 240, manuallyMarkedUnread = true),
    // The "Canali" chip's own preview room (feature request: a direct filter chip for it) — a
    // generic placeholder channel name, never a real one (see the repo's privacy rules).
    previewRoom(
        "!5", "Canale Notizie", RoomSource.WHATSAPP, previewCategories[0], "Nuovo aggiornamento disponibile",
        unread = 3, minutesAgo = 30, sendMessageRequiredLevel = 50,
    ),
)

@Composable
private fun previewAvatars(): AvatarLoader = remember {
    AvatarLoader(MatrixApi(HttpClient()), MatrixSession(InMemoryKeyValueStorage(), InMemorySecretStorage()))
}

@Composable
private fun ChatListScreenPreviewContent(isFoldWidth: Boolean = false, unreadOnly: Boolean = false, selectedCategory: String? = null) {
    ChatListScreen(
        rooms = previewRooms, categories = previewCategories, selectedCategory = selectedCategory, onSelectCategory = {},
        syncError = null, hasSyncedOnce = true, showCategoryChips = !isFoldWidth, onOpen = {}, onSignOut = {}, onNewChat = {},
        avatars = previewAvatars(), onTogglePin = {}, isFoldWidth = isFoldWidth,
        unreadOnly = unreadOnly, onToggleUnreadOnly = {},
    )
}

// "Tutte" selected (the default) — also doubles as the "Canali" chip's own UNSELECTED preview:
// [AccountFilterChipsRow] always renders it last in the row regardless of [selectedCategory], so
// these two already show it sitting there, unselected, after WA/SMS — no separate preview needed
// just to show the same chip in its default state.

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

// "Canali" SELECTED (feature request: a direct filter chip) — the chip row's active chip moves
// from "Tutte" to "Canali", and the list below collapses to just "Canale Notizie" (the only
// preview room shaped like a channel): no separate Fissate/Chat cards render because [filterRooms]
// only returns channel rooms for this selection and [chatGroup] already skips an empty group —
// see [filterRooms]'s own doc on why no extra branch was needed for that.

@Preview(name = "Lista — Canali selezionato, dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun ChatListScreenChannelsSelectedDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ChatListScreenPreviewContent(selectedCategory = CHANNELS_FILTER_ID) }
}

@Preview(name = "Lista — Canali selezionato, light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun ChatListScreenChannelsSelectedLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ChatListScreenPreviewContent(selectedCategory = CHANNELS_FILTER_ID) }
}

// "Non lette" ON (previewRooms: Alice/Bob/Canale Notizie unread, Carla read, Team Cantina
// MUTED but still genuinely unread — the toggle's own RESULTS still include it, per WhatsApp's
// own convention [filterRooms]'s doc explains; only the AGGREGATE badges above the list exclude
// it. Four rooms stay visible, Team Cantina's own badge rendered passive/outline).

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
