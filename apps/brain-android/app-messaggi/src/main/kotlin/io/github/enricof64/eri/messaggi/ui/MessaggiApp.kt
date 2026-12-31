// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.messaggi.BuildConfig
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.NativeSmsSims
import io.github.enricof64.eri.messaggi.data.SignInState
import io.github.enricof64.eri.messaggi.data.formatGeoCoordinate
import io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel
import io.github.enricof64.eri.messaggi.domain.gifStickerButtonVisible
import io.github.enricof64.eri.messaggi.domain.linkPreviewAllowed
import io.github.enricof64.eri.messaggi.domain.stickerAsEvent
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.messaggi.domain.RoomMatcher
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.sms.isLocalRoomId
import io.github.enricof64.eri.messaggi.domain.sms.localRoomKey
import io.github.enricof64.eri.messaggi.ui.sms.LocalSmsListNote
import io.github.enricof64.eri.messaggi.ui.sms.LocalSmsSettingsCard
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.model.BridgeStatus
import io.github.enricof64.eri.shared.model.PendingReply
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Below this width there is no room for a permanent category rail + list + conversation side by
 * side (Fold cover screen, a phone in portrait): standard Material medium-width-class cutoff. */
private val WIDE_LAYOUT_BREAKPOINT = 600.dp

/** Fold (book-open) width class (redesign-handoff DESIGN.md §4) — wider than
 * [WIDE_LAYOUT_BREAKPOINT] alone, which also covers the 600-840dp "plain wide" band (an ordinary
 * tablet/desktop window; no evidence this app has ever had a real user there besides the owner's own
 * Fold). Gates ONLY the things that genuinely need the extra width: the chat pane's auto-pick
 * ("Never 'Seleziona una chat'" — [WideLayout]'s own `foldRoom`), its 72dp [FoldChatHeader] instead
 * of [ChatHeader]'s, the 400dp (vs 360dp) Lista pane, and the 70% (vs 80%) bubble cap.
 *
 * PO bug report fix (real-device screenshot, Fold 8 unfolded): the rail complaint itself
 * ("numbers written out in full, where the status bar overlapped 'Tutte'" — DESIGN.md §4's own
 * description of the bug it replaces) is [CategoryList], which only rendered BELOW this breakpoint
 * — a Fold 8 held open the way the owner actually holds it plausibly measures under 840dp, landing
 * him in exactly that band. The fix is NOT to lower this number (tried first, reverted: a Fold
 * right at the 600dp floor doesn't have the ~314dp [FoldChatHeader]'s own fixed avatar+5-buttons
 * chrome needs before the auto-pick can draw a real conversation into it — moving this breakpoint
 * down would have put a genuinely squeezed, overflowing header back on the FIRST screen the owner
 * sees, at the very width the bug report is about). Instead, [WideLayout] now renders [FoldRail]
 * (never [CategoryList]) and applies the Lista-pane-collapses-on-an-open-chat rule
 * ([foldLayoutMode]) unconditionally, regardless of this breakpoint — both are safe at any wide
 * width because neither one needs extra room, unlike the three things this constant still gates. */
private val FOLD_WIDTH_BREAKPOINT = 840.dp

/** The screen currently pushed over (narrow) / shown in the detail pane (wide), besides a plain
 * open conversation (tracked separately by `openRoomId`, same as before this round — see its own
 * comment below for why). Not `rememberSaveable`: [Composer.autoConfirm]/[PendingCompose.channel]
 * carry a non-primitive/non-SIM-stable payload, so this is intentionally lost across process
 * death, same as [MessaggiContainer.pendingLaunch]/`pendingSms` already are. */
private sealed interface OverlayRoute {
    data class Composer(val prefillNumber: String? = null, val autoConfirm: Boolean = false) : OverlayRoute
    data class PendingCompose(val number: String, val channel: ComposerChannel.NativeSms, val wasNewNumber: Boolean) : OverlayRoute

    /** Bug fix (post-v1.0.50): the header's `tune` icon's "Impostazioni" entry used to be a
     * deliberate no-op (see [ChatListScreen]'s own doc) — now a real screen, same overlay
     * mechanism as [Composer]/[PendingCompose] above it (no room id, no params to carry). */
    object Settings : OverlayRoute

    /** In-app Google Messages re-link (experiment, SPEC §352), opened from the banner/Settings. */
    object Relink : OverlayRoute

    /** Guided login of a bridge linkable from the app (Instagram, SPEC §721), opened from Settings or the expired-link banner. */
    data class BridgeLogin(val bridgeId: String) : OverlayRoute
}

/** DESIGN.md §4 "Never 'Seleziona una chat'" (restyle stage 5): the Fold chat pane's own default
 * pick — whichever room among [rooms] (narrowed to [selectedCategory], same filter the rail/list
 * pane already apply — see [matchesCategorySelection], which also makes [CHANNELS_FILTER_ID] work
 * here) sorts first by last activity. Deliberately `maxByOrNull { sortTimestamp }`,
 * not `rooms.firstOrNull()`: [rooms] itself sorts pinned rooms first (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.rooms]), which would let a stale pinned
 * chat win over a genuinely more recent one — this pane's own rule is "most recent", full stop,
 * same key [RoomMatcher.findExisting] already uses for the same reason. `null` only when there is
 * nothing to show at all (no synced rooms yet, or none left in the selected category). A plain,
 * pure function — unit-testable on its own, no Compose state involved.
 *
 * [channelOverrides] defaults to empty so every existing call site/test keeps compiling and
 * passing unchanged; it only matters when [selectedCategory] is [CHANNELS_FILTER_ID] (the Fold
 * rail's own "Canali" item) — without it, selecting Canali at Fold width would find zero
 * candidates (no room's [io.github.enricof64.eri.messaggi.domain.ChatCategory.id] is ever
 * literally `"__channels__"`) and silently break the "never empty" promise this function exists
 * for. */
internal fun pickDefaultRoomId(rooms: List<ChatRoom>, selectedCategory: String?, channelOverrides: Map<String, Boolean> = emptyMap()): String? {
    val notArchived = rooms.filterNot { it.archived }
    // An archived chat (request A: "non la vedo in tutte") must never become the Fold pane's own
    // silent default — that would show it right back in the main flow it was deliberately taken
    // out of, with no "Tutte"/Archivio distinction left for the owner to even notice.
    val candidates = notArchived.filter { room -> matchesCategorySelection(room, selectedCategory, channelOverrides) }
    return candidates.maxByOrNull { it.sortTimestamp }?.roomId
}

/** Which of [WideLayout]'s three panes (rail/list/chat) actually shows — PO bug report
 * (real-device screenshot, Fold 8 unfolded): the permanent rail+list+chat shell restyle stage 5
 * built verbatim from DESIGN.md §4 turned out wrong once used for real — opening a chat left the
 * Lista pane sitting there as a pointless third column, squeezing the chat pane narrow enough that
 * the composer's own placeholder wrapped one letter per line. See [WideLayout]'s own
 * `foldFocusMode` (the new "focus on this chat" toggle) for the other half of this fix. DESIGN.md
 * §4 itself is silent on this — it only specifies the three panes together, never what happens
 * once a chat is actually open — so this is a deliberate addition on top of the spec, not a
 * correction of it.
 *
 * Deliberately NOT gated on [FOLD_WIDTH_BREAKPOINT]/`isFoldWidth`: unlike the auto-pick/
 * [FoldChatHeader]/400dp-list behaviours that constant still controls (see its own doc on why),
 * collapsing the list and hiding the rail need no extra width to be safe — [WideLayout] itself is
 * never composed below [WIDE_LAYOUT_BREAKPOINT], so that is this function's only real precondition
 * and it does not need to re-check it.
 *
 * A pure function, not a direct `if` chain inlined into the composable, precisely so the rule
 * ("focus wins over everything, an explicitly opened chat collapses the list") is unit-testable
 * without standing up Compose. */
internal enum class FoldLayoutMode { RAIL_LIST_CHAT, RAIL_CHAT, CHAT_ONLY }

/** [hasOpenChat] means "the owner tapped a specific chat" ([MessaggiApp]'s own `openRoomId`, NOT
 * [WideLayout]'s `foldDefaultRoomId`-backed auto-pick, which only exists at [FOLD_WIDTH_BREAKPOINT]
 * anyway — below it this is simply whether [MessaggiApp]'s `openRoom` is non-null): the auto-picked
 * "most recent" chat DESIGN.md §4's "Never 'Seleziona una chat'" rule always shows at Fold width is
 * not, itself, an "open chat" for this purpose — collapsing the list the instant the owner lands on
 * the screen (before he has tapped anything) would leave him unable to ever see the chat list
 * again without first closing the very chat that got him there. Collapsing only on an EXPLICIT tap
 * keeps that rule and this one from fighting each other. */
internal fun foldLayoutMode(hasOpenChat: Boolean, isFocusMode: Boolean): FoldLayoutMode = when {
    isFocusMode -> FoldLayoutMode.CHAT_ONLY
    hasOpenChat -> FoldLayoutMode.RAIL_CHAT
    else -> FoldLayoutMode.RAIL_LIST_CHAT
}

/** Root navigation: sign-in → chat list (+ category panel) → conversation. State-based, like the
 * other ERI apps (no Navigation library — see PhoneApp.kt / Tab for the same pattern).
 *
 * Adaptive to the available width (Fold-friendly without pulling in a new dependency): wide
 * (book-open Fold, tablet) shows the category rail, the chat list and an open conversation side
 * by side (list-detail); narrow (Fold cover screen, a phone) keeps the original one-pane
 * push-navigation, with the categories as a horizontal chip row instead of a rail.
 *
 * Obj 3's router hand-off (`room_id` / `compose_number` on the launch intent — see
 * `MainActivity.consumeLaunchIntent`) is handled by the `LaunchedEffect` below, which is the
 * reason `openRoomId` had to move from "set directly from a tap" to "only ever set once the
 * target room is actually known" — see its own comment on the `BackHandler` this fixes.
 */
@Composable
fun MessaggiApp(
    app: MessaggiContainer,
    /** Roadmap item 4: the "Collega ERI" row inside [SettingsScreen] re-enters the SAME
     * skippable onboarding `MainActivity.Root` shows on first run — that state lives up there
     * (it must survive this whole composable unmounting while the onboarding screen is shown),
     * so it is threaded down as a callback, same pattern as every other cross-cutting action
     * here (`onSignOut`, `onNewChat`, ...). */
    onConnectEri: () -> Unit = {},
) {
    val vm = viewModel(key = "messaggi") { MessaggiViewModel(app) }
    val signIn by vm.signInState.collectAsStateWithLifecycle()
    val login by vm.login.collectAsStateWithLifecycle()
    val rooms by vm.rooms.collectAsStateWithLifecycle()
    val categories by vm.categories.collectAsStateWithLifecycle()
    val rawSyncError by vm.syncError.collectAsStateWithLifecycle()
    // With the phone's SMS shown, "the bridge is not answering" is not an alarm: a calm note instead
    // of the red sync error (see SmsListNote).
    val smsState by app.localSms.state.collectAsStateWithLifecycle()
    val syncError = if (smsState.active) null else rawSyncError
    val smsNote = when {
        !smsState.active -> null
        rawSyncError != null -> stringResource(Res.string.sms_note_offline)
        else -> null
    }
    val hasSyncedOnce by vm.hasSyncedOnce.collectAsStateWithLifecycle()
    // Routing decisions (open/compose a number) wait for the MATRIX side only: `hasSyncedOnce`
    // above is also true when just this phone's SMS are loaded (no internet), which is enough to
    // show the list but not to conclude "this number has no bridge room".
    val matrixSyncedOnce by vm.matrixSyncedOnce.collectAsStateWithLifecycle()
    val pendingLaunch by vm.pendingLaunch.collectAsStateWithLifecycle()
    // Roadmap item 4: the ERI/brain-assist account link — SEPARATE from `signIn` above (the
    // Matrix identity). Read directly from the container, same as `app.session.current()` already
    // is below for the Matrix account row — this is a status-only concern, not routing state, so
    // it does not belong on `MessaggiViewModel`.
    val eriProfiles by app.profiles.state.collectAsStateWithLifecycle()
    val eriConnected = eriProfiles.active != null
    // Roadmap item 7 ("who you haven't replied to") — fetched/held in the ViewModel itself, see
    // its own doc on [MessaggiViewModel.pendingReplies] for why.
    val pendingRepliesUi by vm.pendingReplies.collectAsStateWithLifecycle()
    val pendingRepliesDismissed by vm.pendingRepliesDismissed.collectAsStateWithLifecycle()
    // Google Messages bridge health: re-checked on every resume (see MessaggiViewModel.refreshBridgeStatus).
    val bridgeStatus by vm.bridgeStatus.collectAsStateWithLifecycle()
    val bridgeDisconnected = isBridgeDisconnected(bridgeStatus)
    var relinkInfoOpen by rememberSaveable { mutableStateOf(false) }
    var relinkEnabled by remember { mutableStateOf(app.relinkPrefs.inAppEnabled) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refreshBridgeStatus() }
    if (relinkInfoOpen) BridgeRelinkInfoDialog(onDismiss = { relinkInfoOpen = false })
    // Header orb panel (InboxAssistSheet): rendered once at THIS level, not inside
    // `ChatListScreen` (which unmounts on every chat open/close on the narrow layout — same
    // reasoning as `unreadOnly`/`pendingRepliesExpanded` below). `inboxAsk` is `MessaggiViewModel`'s
    // own state for the sheet's "Chiedi a ERI" section — see that property's own doc on why
    // dismissing the sheet must never reset/cancel it.
    var inboxAssistOpen by rememberSaveable { mutableStateOf(false) }
    val inboxAsk by vm.inboxAsk.collectAsStateWithLifecycle()
    var openRoomId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedCategory by rememberSaveable { mutableStateOf<String?>(null) }
    // Feature request ("un filtro per i messaggi non letti"): hoisted here, at the SAME level as
    // `selectedCategory` right above it, not kept local inside `ChatListScreen` — that screen
    // unmounts every time a chat opens on the narrow layout (`openRoomId` toggling
    // null<->non-null, see the `when` below), so a toggle kept inside it would silently reset to
    // off the first time the owner opened then closed a chat with the filter on — the exact class of
    // bug #216 just fixed for the list scroll position (see `chatListState`'s own comment).
    var unreadOnly by rememberSaveable { mutableStateOf(false) }
    // Roadmap item 7: the pending-replies card's own "altri N"/"mostra meno" toggle — hoisted at
    // the SAME level as `unreadOnly` right above, for the identical reason (`ChatListScreen`
    // unmounts on every chat open/close on the narrow layout). Purely a viewing convenience, not
    // data (see `ChatListScreen`'s own doc on `pendingRepliesExpanded`), but hoisted anyway to
    // match this file's own established discipline for state kept inside that screen.
    var pendingRepliesExpanded by rememberSaveable { mutableStateOf(false) }
    // See [PendingRepliesUi]'s own doc for what each state means; `ChatListScreen` itself only
    // ever needs the resolved list + the one 503 flag.
    val pendingReplies = (pendingRepliesUi as? PendingRepliesUi.Loaded)?.entries.orEmpty()
    val pendingRepliesUnavailable = pendingRepliesUi is PendingRepliesUi.Unavailable
    // InboxAssistSheet's own "Suggerimenti" section reuses this SAME data, filtered against
    // synced rooms the same way `ChatListScreen`'s own `resolvedPendingReplies` is (that one is
    // computed inside `ChatListScreen` itself, which this sheet does not have access to — see
    // `resolvablePendingReplies`'s own doc on why a dangling room id must never reach `onOpenRoomId`).
    val resolvedInboxPendingReplies = remember(pendingReplies, rooms) { resolvablePendingReplies(pendingReplies, rooms) }
    // Request A's separate "Archivio" destination — hoisted at the SAME level as `unreadOnly`
    // right above, for the identical reason (see its own comment): `ChatListScreen` unmounts on
    // every chat open/close on the narrow layout, so a toggle kept inside it would silently reset
    // to off the first time the owner opened then closed an archived chat with Archivio open.
    var archiveMode by rememberSaveable { mutableStateOf(false) }
    val channelOverrides by vm.channelOverrides.collectAsStateWithLifecycle()
    var overlay by remember { mutableStateOf<OverlayRoute?>(null) }
    // "Ricollega": the in-app flow when the experiment is on, else the plain explanation.
    val onRelinkBridge: () -> Unit = { if (relinkEnabled) overlay = OverlayRoute.Relink else relinkInfoOpen = true }
    val bridgesList by vm.bridges.collectAsStateWithLifecycle()
    val bridges = BridgesUi(bridgesList, onLogin = { overlay = OverlayRoute.BridgeLogin(it) }, onLogout = vm::logoutBridge)
    val bridgeLoginHost: @Composable (String) -> Unit = { id ->
        val info = bridgesList.firstOrNull { it.id == id }
        val lvm = viewModel(key = "bridge-login-$id") { BridgeLoginViewModel(app, id) }
        BridgeLoginScreen(
            lvm, name = info?.name.orEmpty(), methods = info?.loginMethods.orEmpty(),
            onClose = { linked -> overlay = null; if (linked) vm.refreshBridgeStatus(force = true) },
        )
    }
    val relinkHost: @Composable () -> Unit = {
        val rvm = viewModel(key = "relink") { RelinkViewModel(app) }
        RelinkScreen(rvm, onClose = { relinked -> overlay = null; if (relinked) vm.refreshBridgeStatus() })
    }
    // Bug fix (post-v1.0.50): "leaving a chat resets the list scroll to the top". Hoisted HERE,
    // at the same level as `openRoomId`, so `ChatListScreen`'s own `LazyColumn` keeps ONE
    // `LazyListState` across every entry/exit of composition that `openRoomId` toggling
    // null<->non-null causes (narrow layout) — see `ChatListScreen`'s own doc on its `listState`
    // parameter for why an internally-`remember`'d one there was the bug. Both call sites below
    // (narrow and `WideLayout`'s) pass this SAME instance, so scroll position also survives a
    // width-class transition (phone <-> Fold), not just a chat open/close.
    val chatListState = rememberLazyListState()
    // DESIGN.md §4 "Never 'Seleziona una chat'" (restyle stage 5): the Fold chat pane's own
    // default room, held SEPARATELY from [openRoomId] on purpose — seeding it straight into
    // `openRoomId` would (a) leak into the narrow/cover-screen layout, which must keep showing the
    // plain chat list until the owner actually taps something, and (b) fight `BackHandler` below,
    // which gates on `openRoomId` alone precisely so back always has a real list to fall back to.
    // Re-picked only when nothing is held yet or the held room drops out of the (possibly
    // category-filtered) list — NEVER on every `rooms` emission, or a message landing in some
    // other chat while the owner is mid-reply in this one would yank the pane out from under him and
    // discard his draft.
    var foldDefaultRoomId by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(rooms, selectedCategory, channelOverrides) {
        // `filterNot { it.archived }` here too (see [pickDefaultRoomId]'s own doc): a room
        // archived WHILE it was already the held default must drop out and trigger a re-pick,
        // same as one that simply left the category filter. `channelOverrides` is a dependency
        // too now: flipping a room's manual "Sposta in Canali"/"Togli da Canali" override while
        // "Canali" is the held Fold selection can change whether the CURRENT default room still
        // qualifies, same as a plain category change would.
        val candidates = rooms.filter { room -> matchesCategorySelection(room, selectedCategory, channelOverrides) }
            .filterNot { it.archived }
        if (foldDefaultRoomId == null || candidates.none { it.roomId == foldDefaultRoomId }) {
            foldDefaultRoomId = pickDefaultRoomId(rooms, selectedCategory, channelOverrides)
        }
    }

    // Obj 3: act on a launch intent's target only once signed in. A `room_id` is opened only
    // once it is actually present among synced rooms — never set `openRoomId` to a dangling id
    // (see the `BackHandler` below, which this is specifically written to avoid tripping). A
    // `compose_number` is matched locally first (same rule, and same reason, as the manual
    // composer's own contact rows: never send a redundant bridge `start-chat` for a number that
    // already has a thread) and gated on `hasSyncedOnce` — before the first sync `rooms` is
    // empty, so every local match would miss and this would fire on every recomposition until
    // sync catches up.
    LaunchedEffect(pendingLaunch, rooms, signIn, matrixSyncedOnce) {
        val target = pendingLaunch ?: return@LaunchedEffect
        if (signIn != SignInState.SignedIn) return@LaunchedEffect
        when (target) {
            is LaunchTarget.OpenRoom -> {
                // A local-SMS notification names `local-sms:<key>`; when that thread was merged into a
                // bridge room, the room that carries the same SMS key is the one to open.
                val resolved = rooms.firstOrNull { it.roomId == target.roomId }
                    ?: localRoomKey(target.roomId)?.let { key -> rooms.firstOrNull { it.smsKey == key } }
                if (resolved != null) {
                    openRoomId = resolved.roomId
                    overlay = null
                    vm.clearPendingLaunch()
                }
                // else: keep the target pending — it will resolve on a future sync, or never;
                // either way `openRoomId` itself is never set to an id that is not (yet) real.
            }
            is LaunchTarget.ComposeNumber -> {
                if (!matrixSyncedOnce) return@LaunchedEffect
                val existing = RoomMatcher.findExisting(rooms, target.number)
                openRoomId = existing?.roomId
                if (existing == null) overlay = OverlayRoute.Composer(prefillNumber = target.number, autoConfirm = true)
                vm.clearPendingLaunch()
            }
        }
    }

    androidx.compose.runtime.CompositionLocalProvider(LocalSmsListNote provides smsNote, LocalChatColorPreset provides app.chatColorPrefs.preset, LocalRetrySync provides { app.engine.retryNow() }) {
    when (signIn) {
        SignInState.SignedOut, SignInState.Expired -> {
            LoginScreen(
                defaultHomeserverUrl = BuildConfig.DEFAULT_HOMESERVER_URL,
                loading = login.loading,
                error = login.error,
                timedOut = login.timedOut,
                onSignIn = vm::signIn,
            )
        }
        SignInState.SignedIn -> {
            // the first time the chat list is there: why notifications, then the system question (once; "Not now" is respected)
            AskPermissionsInContext(listOf(android.Manifest.permission.POST_NOTIFICATIONS)) {}
            val openRoom = rooms.firstOrNull { it.roomId == openRoomId }
            // The P3 feedback bug this originally fixed: with no BackHandler at all, a
            // gesture/system "back" while a conversation is open fell through to the Activity's
            // own default (no fragment/nav back-stack here to catch it) and closed the whole app
            // instead of returning to the chat list. Now also covers the composer / pending-SMS
            // overlay the same way. `openRoom != null` (not `openRoomId != null`) is itself part
            // of the dangling-id fix above: a `room_id` that never resolves must never make back
            // a no-op on the list screen either.
            BackHandler(enabled = openRoom != null || overlay != null || archiveMode) {
                if (overlay != null) overlay = null else if (openRoom != null) openRoomId = null else archiveMode = false
            }
            BoxWithConstraints(Modifier.fillMaxSize()) {
                if (maxWidth >= WIDE_LAYOUT_BREAKPOINT) {
                    WideLayout(
                        app = app, rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                        onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                        openRoom = openRoom, overlay = overlay,
                        onOpen = { openRoomId = it.roomId; overlay = null }, onCloseConversation = { openRoomId = null },
                        onSignOut = vm::signOut, onNewChat = { overlay = OverlayRoute.Composer() }, onTogglePin = vm::togglePin,
                        onOpenRoom = { id -> openRoomId = id; overlay = null },
                        onPendingCompose = { number, channel, wasNew -> overlay = OverlayRoute.PendingCompose(number, channel, wasNew) },
                        onCloseOverlay = { overlay = null },
                        onOpenSettings = { overlay = OverlayRoute.Settings },
                        isFoldWidth = maxWidth >= FOLD_WIDTH_BREAKPOINT,
                        foldDefaultRoomId = foldDefaultRoomId,
                        chatListState = chatListState,
                        unreadOnly = unreadOnly,
                        onToggleUnreadOnly = { unreadOnly = !unreadOnly },
                        channelOverrides = channelOverrides,
                        onSetChannelOverride = vm::setChannelOverride,
                        onToggleArchive = vm::toggleArchive,
                        onMute = vm::muteRoom,
                        onUnmute = vm::unmuteRoom,
                        onMarkUnread = vm::markRoomUnread,
                        onMarkRead = vm::markRead,
                        archiveMode = archiveMode,
                        onOpenArchive = { archiveMode = true },
                        onCloseArchive = { archiveMode = false },
                        eriConnected = eriConnected,
                        onConnectEri = onConnectEri,
                        onDisconnectEri = vm::disconnectEri,
                        pendingReplies = pendingReplies,
                        pendingRepliesUnavailable = pendingRepliesUnavailable,
                        pendingRepliesDismissed = pendingRepliesDismissed,
                        onDismissPendingReplies = vm::dismissPendingReplies,
                        pendingRepliesExpanded = pendingRepliesExpanded,
                        onTogglePendingRepliesExpanded = { pendingRepliesExpanded = !pendingRepliesExpanded },
                        onEriSummaryTap = { inboxAssistOpen = true; vm.refreshPendingReplies() },
                        bridgeDisconnected = bridgeDisconnected,
                        onRelinkBridge = onRelinkBridge,
                        bridgeStatus = bridgeStatus,
                        relinkEnabled = relinkEnabled,
                        onRelinkEnabledChange = { relinkEnabled = it; app.relinkPrefs.inAppEnabled = it },
                        relinkHost = relinkHost,
                        bridges = bridges,
                        bridgeLoginHost = bridgeLoginHost,
                    )
                } else {
                    when {
                        overlay is OverlayRoute.PendingCompose -> {
                            val pc = overlay as OverlayRoute.PendingCompose
                            PendingComposeHost(
                                app = app, number = pc.number, channel = pc.channel, wasNewNumber = pc.wasNewNumber,
                                onBack = { overlay = null }, onRoomFound = { id -> openRoomId = id; overlay = null },
                            )
                        }
                        overlay is OverlayRoute.Composer -> {
                            val cp = overlay as OverlayRoute.Composer
                            ComposerHost(
                                app = app, prefillNumber = cp.prefillNumber, autoConfirm = cp.autoConfirm,
                                onBack = { overlay = null },
                                onOpenRoom = { id -> openRoomId = id; overlay = null },
                                onPendingCompose = { number, channel, wasNew -> overlay = OverlayRoute.PendingCompose(number, channel, wasNew) },
                                // Narrow/cover-screen push navigation is never the Fold width class
                                // (see WIDE_LAYOUT_BREAKPOINT above it) — isFoldWidth stays false,
                                // ComposerScreen's default.
                            )
                        }
                        overlay is OverlayRoute.Settings -> SettingsScreen(
                            account = app.session.current(),
                            onSignOut = { overlay = null; vm.signOut() },
                            onBack = { overlay = null },
                            eriConnected = eriConnected,
                            onConnectEri = onConnectEri,
                            onDisconnectEri = vm::disconnectEri,
                            bridgeStatus = bridgeStatus,
                            extraContent = { LocalSmsSettingsCard(app); ScheduleSettingsCard(app); ChatColorsSettingsCard(app); LinkPreviewSettingsCard(app); VideoCallsSettingsEntry(app); MapsAppSettingsCard(); StatusSettingsCard(app) },
                            onRelinkBridge = onRelinkBridge,
                            relinkEnabled = relinkEnabled,
                            onRelinkEnabledChange = { relinkEnabled = it; app.relinkPrefs.inAppEnabled = it },
                            bridges = bridges,
                        )
                        overlay is OverlayRoute.Relink -> relinkHost()
                        overlay is OverlayRoute.BridgeLogin -> bridgeLoginHost((overlay as OverlayRoute.BridgeLogin).bridgeId)
                        openRoom == null -> ChatListScreen(
                            rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                            onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                            showCategoryChips = true, onOpen = { openRoomId = it.roomId }, onSignOut = vm::signOut,
                            onNewChat = { overlay = OverlayRoute.Composer() }, avatars = app.avatars, onTogglePin = vm::togglePin,
                            onOpenSettings = { overlay = OverlayRoute.Settings },
                            listState = chatListState,
                            unreadOnly = unreadOnly,
                            onToggleUnreadOnly = { unreadOnly = !unreadOnly },
                            channelOverrides = channelOverrides,
                            onSetChannelOverride = vm::setChannelOverride,
                            onToggleArchive = vm::toggleArchive,
                            onMute = vm::muteRoom,
                            onUnmute = vm::unmuteRoom,
                            onMarkUnread = vm::markRoomUnread,
                            onMarkRead = vm::markRead,
                            archiveMode = archiveMode,
                            onOpenArchive = { archiveMode = true },
                            accountName = app.session.current()?.userId.orEmpty(),
                            onCloseArchive = { archiveMode = false },
                            pendingReplies = pendingReplies,
                            pendingRepliesUnavailable = pendingRepliesUnavailable,
                            pendingRepliesDismissed = pendingRepliesDismissed,
                            onDismissPendingReplies = vm::dismissPendingReplies,
                            pendingRepliesExpanded = pendingRepliesExpanded,
                            onTogglePendingRepliesExpanded = { pendingRepliesExpanded = !pendingRepliesExpanded },
                            onOpenRoomId = { id -> openRoomId = id },
                            onEriSummaryTap = { inboxAssistOpen = true; vm.refreshPendingReplies() },
                            bridgeDisconnected = bridgeDisconnected,
                            onRelinkBridge = onRelinkBridge,
                            bridges = bridges,
                        )
                        else -> key(openRoom.roomId) {
                            ConversationHost(
                                app, openRoom, categories, onBack = { openRoomId = null },
                                onMute = vm::muteRoom, onUnmute = vm::unmuteRoom,
                                onMarkUnread = vm::markRoomUnread, onMarkRead = vm::markRead,
                                forwardRooms = rooms,
                            )
                        }
                    }
                }
            }
            // Rendered once, here, regardless of width class — see `inboxAssistOpen`'s own doc.
            if (inboxAssistOpen) {
                InboxAssistSheet(
                    pendingRepliesUi = pendingRepliesUi,
                    resolvedPendingReplies = resolvedInboxPendingReplies,
                    onOpenRoomId = { id -> inboxAssistOpen = false; openRoomId = id },
                    askState = inboxAsk,
                    onAsk = vm::askInboxEri,
                    onDismiss = { inboxAssistOpen = false },
                )
            }
        }
    }
    }
}

@Composable
private fun WideLayout(
    app: MessaggiContainer,
    rooms: List<ChatRoom>,
    categories: List<ChatCategory>,
    selectedCategory: String?,
    onSelectCategory: (String?) -> Unit,
    syncError: String?,
    hasSyncedOnce: Boolean,
    openRoom: ChatRoom?,
    overlay: OverlayRoute?,
    onOpen: (ChatRoom) -> Unit,
    onCloseConversation: () -> Unit,
    onSignOut: () -> Unit,
    onNewChat: () -> Unit,
    onTogglePin: (ChatRoom) -> Unit,
    onOpenRoom: (String) -> Unit,
    onPendingCompose: (String, ComposerChannel.NativeSms, Boolean) -> Unit,
    onCloseOverlay: () -> Unit,
    /** Bug fix (post-v1.0.50): the header's `tune` icon's "Impostazioni" entry — see
     * [OverlayRoute.Settings]'s own doc. */
    onOpenSettings: () -> Unit,
    isFoldWidth: Boolean = false,
    /** DESIGN.md §4 "Never 'Seleziona una chat'" (restyle stage 5) — see [MessaggiApp]'s own doc
     * on this value. Only ever consulted at Fold width; ignored at the plain 600-840dp wide width,
     * which keeps the [R.string.select_chat_hint] empty state exactly as it had before this
     * stage. */
    foldDefaultRoomId: String? = null,
    /** Bug fix (post-v1.0.50): the SAME [androidx.compose.foundation.lazy.LazyListState]
     * [MessaggiApp] hoists for the narrow layout's own `ChatListScreen` call — passed through so
     * the Lista pane's scroll position also survives a width-class transition (phone <-> Fold),
     * not just this layout's own chat-open/close (which never unmounts this pane's `ChatListScreen`
     * call to begin with, see [MessaggiApp]'s own doc — but the SAME instance either way is the
     * only way scroll position agrees between the two layouts if the window straddles the
     * breakpoint). */
    chatListState: androidx.compose.foundation.lazy.LazyListState,
    /** "Non lette" (feature request) — hoisted to [MessaggiApp], see its own doc; forwarded
     * unchanged to this layout's [ChatListScreen] call below, same pattern as [selectedCategory]. */
    unreadOnly: Boolean = false,
    onToggleUnreadOnly: () -> Unit = {},
    /** Swipe-actions round, forwarded unchanged to this layout's [ChatListScreen] call below —
     * see [MessaggiApp]'s own doc on [channelOverrides]/[archiveMode] for why they are hoisted
     * there, same reasoning as [unreadOnly] right above. */
    channelOverrides: Map<String, Boolean> = emptyMap(),
    onSetChannelOverride: (ChatRoom, Boolean?) -> Unit = { _, _ -> },
    onToggleArchive: (ChatRoom) -> Unit = {},
    onMute: (ChatRoom, MuteDuration) -> Unit = { _, _ -> },
    onUnmute: (ChatRoom) -> Unit = {},
    /** Swipe-RIGHT action — forwarded unchanged to this layout's [ChatListScreen] call below, same
     * pattern as [onMute]/[onUnmute] right above. */
    onMarkUnread: (ChatRoom) -> Unit = {},
    onMarkRead: (ChatRoom) -> Unit = {},
    archiveMode: Boolean = false,
    onOpenArchive: () -> Unit = {},
    onCloseArchive: () -> Unit = {},
    /** Roadmap item 4 — forwarded unchanged to this layout's [SettingsScreen] call below, same
     * pattern as [onOpenSettings] right above it. */
    eriConnected: Boolean = false,
    onConnectEri: () -> Unit = {},
    onDisconnectEri: () -> Unit = {},
    /** Roadmap item 7 — forwarded unchanged to this layout's [ChatListScreen] call below, same
     * pattern as [eriConnected]/[onConnectEri] right above it. [onOpenRoom] (already a parameter
     * of this layout) doubles as the pending-replies card's own room-open callback — see
     * [ChatListScreen]'s own doc on `onOpenRoomId` for why a bare `room_id` is all that card ever
     * has to open with. */
    pendingReplies: List<PendingReply> = emptyList(),
    pendingRepliesUnavailable: Boolean = false,
    pendingRepliesDismissed: Boolean = false,
    onDismissPendingReplies: () -> Unit = {},
    pendingRepliesExpanded: Boolean = false,
    onTogglePendingRepliesExpanded: () -> Unit = {},
    /** Header orb tap — forwarded unchanged to this layout's [ChatListScreen] call below, same
     * pattern as [eriConnected]/[onConnectEri] above it. Opens [InboxAssistSheet], which
     * [MessaggiApp] renders itself (see that composable's own doc), not this layout. */
    onEriSummaryTap: () -> Unit = {},
    bridgeStatus: BridgeStatus? = null,
    bridgeDisconnected: Boolean = false,
    onRelinkBridge: () -> Unit = {},
    relinkEnabled: Boolean = false,
    onRelinkEnabledChange: (Boolean) -> Unit = {},
    relinkHost: @Composable () -> Unit = {},
    bridges: BridgesUi = BridgesUi(),
    bridgeLoginHost: @Composable (String) -> Unit = {},
) {
    val c = BrainTheme.colors
    // DESIGN.md §4: at Fold width, [openRoom] (an explicit tap — see [MessaggiApp]'s own doc on
    // why that state is kept separate from this pane's auto-pick) wins when present; otherwise
    // the chat pane falls back to [foldDefaultRoomId] so it is NEVER empty. At the plain wide
    // width (600-840dp, not Fold) this stays `null` exactly like before this stage — that layout's
    // detail pane still shows [R.string.select_chat_hint] until something is actually tapped.
    val foldRoom = if (isFoldWidth) (openRoom ?: rooms.firstOrNull { it.roomId == foldDefaultRoomId }) else null
    // PO bug report (real-device screenshot, Fold 8 unfolded): "focus on this chat", hiding the
    // rail too — a NEW interaction, not in DESIGN.md §4 (see [foldLayoutMode]'s own doc). Local to
    // this composable, not hoisted to [MessaggiApp]: it is a pure pane-arrangement preference of
    // THIS layout, with nothing else in the app needing to read or survive it — same reasoning
    // `showInfoChat`/`showParticipants` already use for their own "layer on top" flags in
    // `ConversationHost` below. No reset-on-width-change effect: unlike [foldRoom]/[FoldChatHeader]
    // above, [foldLayoutMode] applies this at every width [WideLayout] itself is ever composed at
    // (see that function's own doc on why it does not need [isFoldWidth]), so there is no narrower
    // band within this layout for a resize to strand it against.
    var foldFocusMode by remember { mutableStateOf(false) }
    BackHandler(enabled = foldFocusMode) { foldFocusMode = false }
    // Bug fix: whichever room focus mode would actually show — [foldRoom] (Fold width's own
    // auto-pick/explicit) at and above [FOLD_WIDTH_BREAKPOINT], the plain explicit [openRoom]
    // below it (no auto-pick there, see [foldRoom]'s own doc). Focus must never outlive its own
    // target going away (closing the explicitly open chat at the 600-840dp band, where nothing
    // falls back to fill the pane): without this, [FoldLayoutMode.CHAT_ONLY] would keep rendering
    // over [R.string.select_chat_hint] with no rail, no list AND no header left on screen — not
    // even the very button that turns focus mode off, a dead end only system back could escape.
    // Computed inline (not just reset from a `LaunchedEffect`) so the very same recomposition that
    // loses the target also stops rendering [FoldLayoutMode.CHAT_ONLY], with no one-frame flash of
    // the empty state first; the effect below additionally clears the underlying flag so reopening
    // a DIFFERENT chat afterward starts normally, not already focused.
    val focusTargetRoom = if (isFoldWidth) foldRoom else openRoom
    LaunchedEffect(focusTargetRoom) { if (focusTargetRoom == null) foldFocusMode = false }
    val foldMode = foldLayoutMode(hasOpenChat = openRoom != null, isFocusMode = foldFocusMode && focusTargetRoom != null)
    val showFoldRail = foldMode != FoldLayoutMode.CHAT_ONLY
    val showFoldList = foldMode == FoldLayoutMode.RAIL_LIST_CHAT
    Row(Modifier.fillMaxSize()) {
        if (showFoldRail) {
            // Bug fix: unconditionally [FoldRail], never [CategoryList] — see [FOLD_WIDTH_BREAKPOINT]'s
            // own doc for why the latter (full account label, no status-bar padding) was the actual
            // complaint, and [FoldRail]'s own doc for why `onOrbTap`/`onTune` are wired for real
            // here (Impostazioni/the ERI inbox orb must stay reachable even once [showFoldList]
            // goes `false`, when the list pane that used to carry them is gone).
            FoldRail(
                categories = categories, rooms = rooms, selected = selectedCategory,
                // Also closes any explicitly open chat — the ONLY thing that makes [FoldChatHeader]'s
                // own "the rail is always one tap away" doc claim true: with the list collapsed
                // ([FoldLayoutMode.RAIL_CHAT]) a rail tap would otherwise just move the highlight
                // behind a chat that is still showing, never actually bringing the list back. A
                // no-op whenever nothing is open (`onCloseConversation` on an already-null
                // `openRoomId`) or the rail itself is hidden (focus mode), so this is safe to wire
                // unconditionally rather than only in the modes where it would do something.
                onSelect = { onSelectCategory(it); onCloseConversation() },
                modifier = Modifier.width(84.dp).fillMaxHeight(), channelOverrides = channelOverrides,
                onOrbTap = onEriSummaryTap, onTune = onOpenSettings,
            )
            Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        }
        if (showFoldList) {
            ChatListScreen(
                rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                onSelectCategory = onSelectCategory, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                showCategoryChips = false, onOpen = onOpen, onSignOut = onSignOut, onNewChat = onNewChat,
                avatars = app.avatars, onTogglePin = onTogglePin, isFoldWidth = isFoldWidth,
                onOpenSettings = onOpenSettings, listState = chatListState,
                unreadOnly = unreadOnly, onToggleUnreadOnly = onToggleUnreadOnly,
                channelOverrides = channelOverrides, onSetChannelOverride = onSetChannelOverride,
                onToggleArchive = onToggleArchive, onMute = onMute, onUnmute = onUnmute,
                onMarkUnread = onMarkUnread, onMarkRead = onMarkRead,
                archiveMode = archiveMode, onOpenArchive = onOpenArchive, onCloseArchive = onCloseArchive,
                accountName = app.session.current()?.userId.orEmpty(),
                pendingReplies = pendingReplies, pendingRepliesUnavailable = pendingRepliesUnavailable,
                pendingRepliesDismissed = pendingRepliesDismissed, onDismissPendingReplies = onDismissPendingReplies,
                pendingRepliesExpanded = pendingRepliesExpanded, onTogglePendingRepliesExpanded = onTogglePendingRepliesExpanded,
                onOpenRoomId = onOpenRoom, onEriSummaryTap = onEriSummaryTap,
                bridgeDisconnected = bridgeDisconnected, onRelinkBridge = onRelinkBridge, bridges = bridges,
                // DESIGN.md §4: the selected row (s2 background) tracks whichever room the pane next
                // to it is showing — `openRoom` when the owner tapped one explicitly, `foldRoom` (which
                // folds in the auto-pick) otherwise. `openRoom?.roomId` alone at the plain wide width,
                // same as before this stage (foldRoom is always null there).
                selectedRoomId = foldRoom?.roomId ?: openRoom?.roomId,
                // DESIGN.md §4: the Lista pane is 400dp on the Fold width class, 360dp otherwise
                // (the plain tablet/desktop width this same list-detail layout already covered).
                modifier = Modifier.width(if (isFoldWidth) 400.dp else 360.dp).fillMaxHeight(),
            )
            Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        }
        Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) {
            when {
                overlay is OverlayRoute.PendingCompose -> PendingComposeHost(
                    app = app, number = overlay.number, channel = overlay.channel, wasNewNumber = overlay.wasNewNumber,
                    onBack = onCloseOverlay, onRoomFound = onOpenRoom,
                )
                overlay is OverlayRoute.Composer -> ComposerHost(
                    app = app, prefillNumber = overlay.prefillNumber, autoConfirm = overlay.autoConfirm,
                    onBack = onCloseOverlay, onOpenRoom = onOpenRoom, onPendingCompose = onPendingCompose,
                    // Restyle stage 4: on the Fold width class this detail pane is wide enough
                    // that filling it edge to edge would make "Nuovo messaggio" look like a full
                    // second screen rather than the one-off modal flow it is — ComposerScreen caps
                    // its own width/height and centers itself instead (see its own doc).
                    isFoldWidth = isFoldWidth,
                )
                overlay is OverlayRoute.Settings -> SettingsScreen(
                    account = app.session.current(),
                    onSignOut = { onCloseOverlay(); onSignOut() },
                    onBack = onCloseOverlay,
                    eriConnected = eriConnected,
                    onConnectEri = onConnectEri,
                    onDisconnectEri = onDisconnectEri,
                    bridgeStatus = bridgeStatus,
                    onRelinkBridge = onRelinkBridge,
                    extraContent = { LocalSmsSettingsCard(app); ScheduleSettingsCard(app); ChatColorsSettingsCard(app); LinkPreviewSettingsCard(app); VideoCallsSettingsEntry(app); MapsAppSettingsCard(); StatusSettingsCard(app) },
                    relinkEnabled = relinkEnabled,
                    onRelinkEnabledChange = onRelinkEnabledChange,
                    bridges = bridges,
                )
                overlay is OverlayRoute.Relink -> relinkHost()
                overlay is OverlayRoute.BridgeLogin -> bridgeLoginHost(overlay.bridgeId)
                isFoldWidth -> {
                    // DESIGN.md §4 "Never 'Seleziona una chat'": this branch replaces the plain
                    // wide layout's `openRoom != null` / `else -> select_chat_hint` pair below —
                    // at Fold width there is no empty state for this pane at all (see [foldRoom]'s
                    // own doc just above). The only genuinely empty case left is a homeserver with
                    // zero synced rooms, handled the same honest way as [ChatListScreen]'s own
                    // `SyncingState`/`no_chats` pair.
                    if (foldRoom != null) {
                        key(foldRoom.roomId) {
                            ConversationHost(
                                app, foldRoom, categories, onBack = onCloseConversation,
                                onMute = onMute, onUnmute = onUnmute, onMarkUnread = onMarkUnread, onMarkRead = onMarkRead,
                                isFoldWidth = true, forwardRooms = rooms,
                                // "Focus on this chat" — see this layout's own `foldFocusMode` doc.
                                isFocusMode = foldFocusMode, onToggleFocus = { foldFocusMode = !foldFocusMode },
                            )
                        }
                    } else if (!hasSyncedOnce) {
                        CircularProgressIndicator(color = c.aqua)
                    } else {
                        Text(stringResource(Res.string.no_chats), color = c.t3, style = MaterialTheme.typography.bodyMedium)
                    }
                }
                openRoom != null -> {
                    // `key()` here is load-bearing, not defensive: in this wide list-detail layout
                    // this call site stays mounted continuously while the owner clicks between chats
                    // (unlike the narrow layout, which unmounts the whole conversation screen on
                    // every back navigation) — without it, `ConversationScreen`'s own `remember`'d
                    // state (the draft text, scroll position, "scrolled once yet") kept leaking from
                    // whichever chat was open before into the next one.
                    key(openRoom.roomId) {
                        ConversationHost(
                            app, openRoom, categories, onBack = onCloseConversation,
                            onMute = onMute, onUnmute = onUnmute, onMarkUnread = onMarkUnread, onMarkRead = onMarkRead,
                            // "Focus on this chat" applies at this (600-840dp, not-Fold-width)
                            // band too — see [foldLayoutMode]'s own doc on why it is not gated on
                            // [FOLD_WIDTH_BREAKPOINT] — same shared `foldFocusMode` state as the
                            // Fold branch above, through [ChatHeader]'s own nullable button rather
                            // than [FoldChatHeader]'s (this branch keeps `isFoldWidth = false`,
                            // its default).
                            isFocusMode = foldFocusMode, onToggleFocus = { foldFocusMode = !foldFocusMode },
                            forwardRooms = rooms,
                        )
                    }
                }
                else -> Text(stringResource(Res.string.select_chat_hint), color = c.t3, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

@Composable
private fun ConversationHost(
    app: MessaggiContainer,
    room: ChatRoom,
    categories: List<ChatCategory>,
    onBack: () -> Unit,
    /** "Info chat"'s own "Silenzia"/"Segna come non letto" rows — the EXACT [MessaggiViewModel]
     * calls the chat-list swipe tray already uses, threaded down the same way [WideLayout]
     * already forwards them to [ChatListScreen] (see [MessaggiApp]'s own call site below, and
     * [WideLayout]'s for the wide-layout one). */
    onMute: (ChatRoom, MuteDuration) -> Unit,
    onUnmute: (ChatRoom) -> Unit,
    onMarkUnread: (ChatRoom) -> Unit,
    onMarkRead: (ChatRoom) -> Unit,
    /** Chats the long-press «Inoltra» picker offers (the same list the chat list shows). */
    forwardRooms: List<ChatRoom> = emptyList(),
    /** DESIGN.md §4 restyle stage 5: the Fold chat pane's own 72dp outlined-button header,
     * 70%-max-width bubbles and 300dp voice bubble (see [ConversationScreen]'s own doc on its
     * `isFoldWidth` parameter) — `false` everywhere else, unchanged from before this stage. */
    isFoldWidth: Boolean = false,
    /** "Focus on this chat" (PO bug report, Fold 8 unfolded) — forwarded unchanged to
     * [ConversationScreen]'s own `isFocusMode`/`onToggleFocus`. Both of [WideLayout]'s wide-width
     * call sites (Fold and 600-840dp) pass a real, non-null [onToggleFocus]; the phone/narrow call
     * site below keeps the `null` default, which renders no button on either header at all (see
     * [ConversationScreen]'s own doc on why). */
    isFocusMode: Boolean = false,
    onToggleFocus: (() -> Unit)? = null,
) {
    // Feature request, consolidated (the owner compared this app to Element's own "group info"
    // screen): tapping EITHER a group's or a 1:1's title now opens "Info chat" — a LOCAL flag,
    // not a new `OverlayRoute` case, deliberately: `OverlayRoute` is driven from `MessaggiApp`'s
    // own top-level `overlay` state, and every existing case of it (Composer/PendingCompose/
    // Settings) REPLACES this whole `ConversationHost` call in composition when active — fine for
    // a screen opened from the chat list, but opening a screen from INSIDE an already-open
    // conversation that way would unmount `ConversationScreen` and, with it, its own
    // `rememberSaveable` draft text and `rememberLazyListState` scroll position (neither survives
    // leaving composition, only a config change) — exactly the class of bug #216/the
    // rotation-draft fix already had to chase down elsewhere in this screen. Keeping
    // `ConversationScreen` mounted underneath and layering screens on top in the `Box` below
    // avoids that regression entirely, and (for free) means this works identically at every width
    // class without a second `WideLayout` wiring path.
    //
    // "Info chat" SUBSUMES what "Partecipanti" used to be reached by directly (a group's title
    // tap) — [showParticipants] survives as a NESTED flag now, screen 3 on top of "Info chat"'s
    // own screen 2, opened from that screen's own "Partecipanti" row ([ParticipantsHost] is the
    // only other call site of [ParticipantsScreen] in this module, so there is no other direct
    // entry point left to preserve). Same reasoning for [showMediaGalleryFromInfo]: PR #242's own
    // header icon on [ConversationScreen] keeps opening the gallery exactly as before (never
    // removed — this app's own "don't drop an existing entry point" rule), this is simply a
    // SECOND way to reach the identical dialog, from "Info chat"'s own row.
    var showInfoChat by remember(room.roomId) { mutableStateOf(false) }
    var showParticipants by remember(room.roomId) { mutableStateOf(false) }
    var showMediaGalleryFromInfo by remember(room.roomId) { mutableStateOf(false) }
    BackHandler(enabled = showParticipants) { showParticipants = false }
    // Only armed while "Info chat" is the TOP layer (`!showParticipants`) — when the nested
    // Partecipanti screen is open, the handler right above already owns back, same mutual-
    // exclusion the two `enabled` flags elsewhere in this file already rely on.
    BackHandler(enabled = showInfoChat && !showParticipants) { showInfoChat = false }
    // See ConversationViewModel's own doc: merges in the native-SMS overlay (Obj 2) for whichever
    // matchKey this room's other party resolves to — `null` when nothing phone-shaped is known
    // for it, in which case there is simply no overlay to merge.
    // A short code (`38656`) has no 9-digit match key: its SMS conversation key stands in, so a
    // reply ("STOP") can still go out as a native SMS.
    val contactMatchKey = room.contactPhoneCandidate?.let { PhoneNumbers.matchKey(it) ?: room.smsKey?.takeIf { k -> k.startsWith("s:") } }
    val vm = viewModel(key = "conversation-${room.roomId}") {
        ConversationViewModel(app, room.roomId, contactMatchKey, room.contactPhoneCandidate, smsKey = room.smsKey)
    }
    // The ViewModel outlives the room list: keep its local-SMS key current (the phone's SMS can
    // finish loading, or be switched on, after this conversation was first opened).
    LaunchedEffect(room.smsKey, room.contactPhoneCandidate, contactMatchKey) {
        vm.setSmsKey(room.smsKey)
        vm.setSendTarget(room.contactPhoneCandidate, contactMatchKey)
    }
    // Native SMS can be chosen automatically here (phone-only room, bridge down), so SEND_SMS is
    // requested at send time, not only when the composer chip is tapped.
    var pendingNative by remember { mutableStateOf<Pair<ComposerChannel.NativeSms, String>?>(null) }
    val requestSendSms = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val queued = pendingNative
        pendingNative = null
        if (granted && queued != null) vm.sendNative(queued.first, queued.second)
        else if (queued != null) vm.showError(app.appContext.getString(R.string.sms_send_permission_denied))
    }
    val messages by vm.messages.collectAsStateWithLifecycle()
    // Which of "Info chat"'s own two bottom rows (Partecipanti vs Scheda contatto) applies.
    // [ChatRoom.contactPhoneCandidate] alone is NOT a safe group/1:1 signal here: it is `null`
    // for a 1:1 the bridge hides behind a WhatsApp LID too (see that field's own doc), which must
    // still fall through to "no Scheda contatto row" there, never to "Partecipanti" on a room
    // with exactly one other person — and, the other way around, [RoomAccumulator.otherPartyId]'s
    // own "returns null for a group (ambiguous)" doc does
    // NOT actually hold in the code (it is a plain `firstOrNull`, no size check): a real group can
    // still get a non-null [ChatRoom.contactPhoneCandidate] (whichever member happens to be first
    // in the set), so that field is not even a reliable *group* signal, let alone a 1:1 one.
    // [isGroupConversation] is the one tested signal that actually is reliable — the same one
    // [ConversationScreen]'s own `isGroup` already uses for the sender-name-above-bubble decision
    // — reused here rather than invented twice.
    val isGroup = remember(messages) { isGroupConversation(messages) }
    val ui by vm.ui.collectAsStateWithLifecycle()
    val stagedAttachment by vm.stagedAttachment.collectAsStateWithLifecycle()
    val replyTarget by vm.replyTarget.collectAsStateWithLifecycle()
    // Feature request, Part B — see ConversationViewModel.stagedVoiceNote's own doc.
    val stagedVoiceNote by vm.stagedVoiceNote.collectAsStateWithLifecycle()
    // Roadmap item 5 (on-demand transcription + summary) — see ConversationViewModel.messageAi's
    // own doc.
    val messageAi by vm.messageAi.collectAsStateWithLifecycle()
    val otherTyping by vm.otherTyping.collectAsStateWithLifecycle()
    val gifSending by vm.gifSending.collectAsStateWithLifecycle()
    // DESIGN.md §3 header orb menu (Riassunto/Chiedi a ERI/Bozza di risposta) — see
    // ConversationViewModel.chatAssist's own doc.
    val chatAssist by vm.chatAssist.collectAsStateWithLifecycle()
    val context = LocalContext.current
    // Restyle stage 3, DESIGN.md §3 "ERI summary": captured ONCE, BEFORE `viewModel()` above's
    // own `init { markRead(...) }` zeroes [ChatRoom.unreadCount] for real — see ConversationScreen's
    // own doc on [initialUnreadCount] for why reading `room.unreadCount` live here would never
    // show the card at all (`rememberSaveable` keyed on the room id freezes this at whatever it
    // was on the FIRST composition for this room, which is the pre-read value: the state update
    // `markRead` causes only reaches this composable on a LATER recomposition, through `MessaggiApp`'s
    // own `rooms` StateFlow collection — never synchronously inside this same call).
    val initialUnreadCount = rememberSaveable(room.roomId) { room.unreadCount }
    // DESIGN.md §3 header badge/subtitle — this room's own [ChatCategory]/-ies (for the account
    // index, e.g. the second WhatsApp number) and short label ("WA FR"/"SMS/RCS"/"WA FR + WA IT"
    // — see [combinedAccountLabel]'s own doc on why a shared group chat can genuinely have more
    // than one and why this never collapses that down to a single guessed account).
    // `categories` must be the UNFILTERED list, same requirement [messagingAppIndexFor] already
    // documents.
    val ownCategories = remember(room, categories) { room.categories.filter { it.source == room.source } }
    val headerBadge = messagingAppFor(room.source, messagingAppIndexFor(room, categories))
    // #268 follow-up: when the room IS ambiguous (more than one entry in [ownCategories]), ask
    // matrix-login-proxy (via brain-assist) which login is actually sending right now, instead
    // of settling for the combined label — see ConversationViewModel.resolvePreferredLogin's own
    // doc for the full fallback contract (not configured/unreachable/not set/ambiguous-at-the-
    // bridge all collapse to the SAME `null`, which falls back below exactly like
    // [combinedAccountLabel]'s own `null` already does onto [ChatRoom.displayName]).
    LaunchedEffect(room.roomId, ownCategories) { vm.resolvePreferredLogin(ownCategories) }
    val preferredLoginLabel by vm.preferredLoginLabel.collectAsStateWithLifecycle()
    val roomChannelLabel = preferredLoginLabel ?: combinedAccountLabel(ownCategories) ?: room.displayName
    val headerSubtitle = room.contactPhoneCandidate?.let { "$roomChannelLabel · $it" } ?: roomChannelLabel
    // Restyle stage 3 composer "INVIA CON" row: the ONE real alternative an already-open room can
    // offer (see ConversationScreen's own doc on [nativeSmsChannel]) — only on an SMS/RCS room
    // with a phone-shaped other party AND an active Italian SIM; `null` (hiding the second chip)
    // in every other case, never guessed.
    // A conversation that has (or is only) a phone SMS thread replies on the SIM that thread used
    // (the provider's `sub_id`), falling back to the Italian SIM, then to any active SIM — so a
    // French thread is never answered from the Italian SIM. Rooms with no phone thread keep the
    // old rule (Italian SIM only).
    val nativeSmsChannel = remember(room.roomId, contactMatchKey, room.smsKey) {
        if (room.source != RoomSource.SMS_RCS || contactMatchKey == null) null
        else if (room.smsKey == null) NativeSmsSims.channel(context)
        else NativeSmsSims.channelForThread(context, app.localSms.state.value.messages.lastOrNull { it.key == room.smsKey }?.subscriptionId)
    }
    val isPhoneOnlyRoom = isLocalRoomId(room.roomId)
    val gifsAvailable by vm.gifsAvailable.collectAsStateWithLifecycle()
    // With the bridge not delivering (offline, or Matrix healthy but the Google Messages link
    // unpaired: its newest incoming SMS exists only on the phone) a conversation that also exists on
    // the phone defaults to sending as a native SMS, unless the person chose a channel for it before.
    val matrixSyncError by app.engine.syncError.collectAsStateWithLifecycle()
    val bridgeLooksStale by vm.bridgeLooksStale.collectAsStateWithLifecycle()
    var selectedSendChannelId by rememberSaveable(room.roomId) { mutableStateOf(app.composerPrefs.channelIdFor(room.roomId) ?: ROOM_CHANNEL_ID) }
    val effectiveSendChannelId = when {
        nativeSmsChannel != null && isPhoneOnlyRoom -> nativeSmsChannel.id
        nativeSmsChannel != null && room.smsKey != null && (matrixSyncError != null || bridgeLooksStale) && selectedSendChannelId == ROOM_CHANNEL_ID -> nativeSmsChannel.id
        else -> selectedSendChannelId
    }
    // The `Box` is what keeps `ConversationScreen` mounted while Participants is showing (see
    // [showParticipants]'s own doc above) — `ParticipantsScreen` is fully opaque
    // (`fillMaxSize().background(...)`), so simply drawing it after/on top is enough, no `Dialog`/
    // separate window needed for a screen that is always full-bleed anyway.
    Box(Modifier.fillMaxSize()) {
        ConversationScreen(
            title = room.displayName,
            video = rememberVideoInviteHost(app),
            // «Chiama» opens ERI Phone on the contact's number; hidden for groups and chats without a number
            onCallClick = room.contactPhoneCandidate?.takeIf { it.isNotBlank() }?.let { n -> { dialInEriPhone(context, n) } },
            messages = messages,
            forwardRooms = forwardRooms,
            onForwardMessages = vm::forwardMessages,
            gifStickerEnabled = gifStickerButtonVisible(true, isPhoneOnlyRoom),
            gifsAvailable = gifsAvailable,
            onLoadGifs = vm::gifPage,
            onLoadGifPreview = vm::gifPreview,
            onSendGif = { gif -> vm.sendGif(gif, preferVideo = room.source == io.github.enricof64.eri.messaggi.domain.RoomSource.WHATSAPP) },
            gifSending = gifSending, onCancelGif = vm::cancelGif,
            onSendSticker = { emoji -> vm.sendEmojiSticker(emoji, stickerAsEvent(room.source)) },
            linkPreviews = app.linkPreviews.takeIf { linkPreviewAllowed(app.linkPreviewPrefs.enabled, room.encrypted, isPhoneOnlyRoom) },
            deleteEnabled = room.source == RoomSource.WHATSAPP,
            onDeleteMessages = vm::deleteMessages,
            sending = ui.sending,
            error = ui.error,
            unsentDraft = ui.unsentDraft,
            onUnsentDraftRestored = vm::consumeUnsentDraft,
            myUserId = vm.myUserId,
            // Edit (P3 feedback point 4) is only ever offered on WhatsApp: SMS/RCS has no such concept
            // on the wire, and the bridge's own capabilities never advertise it there either.
            editable = room.source == RoomSource.WHATSAPP,
            // P1 point 6: outgoing `m.location` is fully supported by mautrix-whatsapp
            // (`location_message: 2`, verified live 2026-11-09) but advertised at all by
            // mautrix-gmessages for neither SMS nor RCS — see ConversationScreen's own doc on
            // [locationSupported] for what happens on the wire either way.
            locationSupported = room.source == RoomSource.WHATSAPP,
            // Restyle stage 3, Part B: `m.file` was only re-verified live for WhatsApp this round —
            // see ConversationScreen's own doc on [fileSupported], same honest-limit shape as
            // [locationSupported] right above it.
            fileSupported = room.source == RoomSource.WHATSAPP,
            // Feature request (`m.reaction` support): same honest per-bridge gate as [editable]/
            // [locationSupported]/[fileSupported] right above — mautrix-whatsapp's own reaction
            // support was not separately re-verified live this round (same limit [fileSupported]'s
            // own doc states for `m.file`). A received reaction still renders on ANY room
            // regardless (see [ConversationScreen]'s own `reactionsEnabled` doc) — this only gates
            // adding/removing one from here.
            reactionsEnabled = room.source == RoomSource.WHATSAPP,
            onToggleReaction = { msg, key -> vm.toggleReaction(msg, key) },
            // Real Matrix replies (swipe / «Rispondi»): offered wherever the user can post; the bridges
            // turn in_reply_to into a native quoted reply (WhatsApp; RCS in gmessages).
            canReply = !isChannelByPowerLevel(room.myPowerLevel, room.sendMessageRequiredLevel),
            replyTarget = replyTarget,
            onStartReply = vm::startReply,
            onCancelReply = vm::cancelReply,
            uploadingMedia = ui.uploadingMedia,
            onBack = onBack,
            onSend = { body, mentions -> vm.send(body, mentions) },
            // "@" mention autocomplete candidates (feature request) — recomputed whenever [messages]
            // changes, same reasoning [ownCategories]/[headerBadge] above already apply elsewhere in
            // this function: a plain-function read ([RoomAccumulator.membersFor] is synchronous, no
            // network call), not a separate reactive StateFlow, so a membership-only change with no
            // new message in between is not picked up until the next one arrives — an honest, minor
            // limit, not worth a new StateFlow just for a dropdown.
            roomMembers = remember(messages) { vm.membersFor() },
            onLoadOlder = vm::loadOlder,
            onSearchLoadOlder = vm::loadOlderForSearch,
            onEdit = vm::edit,
            onStageImage = vm::stageImage,
            onStageVideo = vm::stageVideo,
            stagedAttachment = stagedAttachment,
            onClearStagedAttachment = vm::clearStagedAttachment,
            onSendStagedAttachment = vm::sendStagedAttachment,
            onMarkRead = vm::markReadNow,
            // Feature request, Part B: stages the just-finished recording for review instead of the
            // old immediate `onSendAudio` auto-send — see ConversationViewModel.stageVoiceNote/
            // sendStagedVoiceNote's own doc (the latter now owns the exact byte-read + bridge-send
            // logic that used to live in the removed lambda here).
            onStageVoiceNote = vm::stageVoiceNote,
            stagedVoiceNote = stagedVoiceNote,
            onClearStagedVoiceNote = vm::clearStagedVoiceNote,
            onSendStagedVoiceNote = vm::sendStagedVoiceNote,
            onResumeStagedVoiceNote = vm::resumeStagedVoiceNote,
            voiceCapture = app.voiceCapture,
            voiceRoomId = room.roomId,
            onSendLocation = { latitude, longitude ->
                vm.sendLocation(formatGeoCoordinate(latitude), formatGeoCoordinate(longitude))
            },
            onSendFile = { media -> vm.sendFile(media.bytes, media.filename, media.mimeType) },
            maxUploadSizeBytes = vm::maxUploadSizeBytes,
            imageThumbnails = app.imageThumbnails,
            fullImages = app.fullImages,
            mediaFiles = app.mediaFiles,
            pdfThumbnails = app.pdfThumbnails,
            staticMaps = app.staticMaps,
            // Bug fix (post-v1.0.50): owned by the ViewModel now, not a plain `remember` in
            // ConversationScreen — see ConversationViewModel.audioController's own doc (the rotation
            // bug this fixes).
            audioController = vm.audioController,
            // Consolidated (the owner compared this app to Element's own "group info" screen, which
            // opens from the SAME tap regardless of room kind): the title tap now ALWAYS opens
            // "Info chat" ([showInfoChat] above), for both a group and a 1:1 — see this
            // function's own `showInfoChat` doc for why that screen then owns reaching
            // Partecipanti/the native contact card one tap further in, rather than the title
            // itself branching on [isGroup] the way it used to.
            onTitleClick = { showInfoChat = true },
            avatarMxc = room.avatarMxc,
            contactPhoneCandidate = room.contactPhoneCandidate,
            avatars = app.avatars,
            headerBadge = headerBadge,
            headerSubtitle = headerSubtitle,
            roomChannelLabel = roomChannelLabel,
            roomChannelBadge = headerBadge,
            nativeSmsChannel = nativeSmsChannel,
            selectedSendChannelId = effectiveSendChannelId,
            onSelectSendChannel = { id ->
                // A phone-only conversation has no Matrix room to send through: native SMS only.
                if (!isPhoneOnlyRoom) { selectedSendChannelId = id; app.composerPrefs.setChannelIdFor(room.roomId, id) }
            },
            onSendNative = { channel, text ->
                if (context.checkSelfPermission(android.Manifest.permission.SEND_SMS) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
                    vm.sendNative(channel, text)
                } else {
                    pendingNative = channel to text
                    requestSendSms.launch(android.Manifest.permission.SEND_SMS)
                }
            },
            initialUnreadCount = initialUnreadCount,
            isFoldWidth = isFoldWidth,
            isFocusMode = isFocusMode,
            onToggleFocus = onToggleFocus,
            messageAi = messageAi,
            otherTyping = otherTyping,
            onTranscribe = vm::transcribe,
            onSummarizeVoice = vm::summarizeVoiceNote,
            onSummarizeText = vm::summarizeText,
            topSlot = { startDraft -> SuggestionsTop(app, room.roomId, messages, isGroup, room.displayName, onDraftReply = startDraft) },
            chatAssist = chatAssist,
            onSummarizeChat = vm::summarizeChat,
            onAskEri = vm::askEri,
            onDraftReply = vm::draftReply,
            onResetChatAssist = vm::resetChatAssist,
        )
        if (showInfoChat) {
            InfoChatScreen(
                room = room, isGroup = isGroup, avatars = app.avatars, onBack = { showInfoChat = false },
                onMute = { duration -> onMute(room, duration) },
                onUnmute = { onUnmute(room) },
                onMarkUnread = { onMarkUnread(room) },
                onMarkRead = { onMarkRead(room) },
                onOpenMediaGallery = { showMediaGalleryFromInfo = true },
                onOpenParticipants = { showParticipants = true },
                onOpenContactCard = { openNativeContactCard(context, room.contactPhoneCandidate) },
            )
        }
        if (showParticipants) ParticipantsHost(app = app, room = room, onBack = { showParticipants = false })
        if (showMediaGalleryFromInfo) {
            // The EXACT same dialog PR #242's own header icon opens inside `ConversationScreen`
            // (never removed, see this function's own `showMediaGalleryFromInfo` doc) — a second
            // call site rendering the identical composable, not a second implementation of it.
            ChatMediaGalleryDialog(
                roomTitle = room.displayName, messages = messages,
                imageThumbnails = app.imageThumbnails, fullImages = app.fullImages,
                mediaFiles = app.mediaFiles, pdfThumbnails = app.pdfThumbnails,
                onDismiss = { showMediaGalleryFromInfo = false },
            )
        }
    }
}

/** "Partecipanti" (feature request: tapping a GROUP room's title did nothing — see
 * [ConversationHost]'s own `showParticipants` doc for why this is shown as a plain layer inside
 * that host rather than a new `OverlayRoute` case). A thin host, same split of responsibility as
 * [ConversationHost]/[ComposerHost]: this resolves [app.engine]'s plain-function reads into
 * props, [ParticipantsScreen] itself stays a dumb display layer with no engine/Android
 * dependency of its own.
 *
 * [members]/the phone-candidate lookup are both `remember(room.roomId)`'d — a deliberate static
 * snapshot for the life of this screen, same "plain-function read, not a reactive StateFlow"
 * limit [ConversationHost]'s own `roomMembers` doc already accepts for the identical underlying
 * calls ([MatrixSyncEngine.membersFor]/[MatrixSyncEngine.memberPhoneCandidate]): a membership
 * change while the owner happens to be looking at this exact list is not picked up until he reopens
 * it, which is not worth a dedicated `StateFlow` for a screen this transient. */
@Composable
private fun ParticipantsHost(app: MessaggiContainer, room: ChatRoom, onBack: () -> Unit) {
    val context = LocalContext.current
    val members = remember(room.roomId) { app.engine.membersFor(room.roomId) }
    val phoneCandidates = remember(room.roomId, members) {
        members.associate { it.userId to app.engine.memberPhoneCandidate(room.roomId, it.userId) }
    }
    ParticipantsScreen(
        title = room.displayName,
        participants = members,
        phoneCandidateFor = { member -> phoneCandidates[member.userId] },
        avatars = app.avatars,
        onBack = onBack,
        // Same mechanism "Info chat"'s own "Scheda contatto" row uses for a 1:1
        // ([ConversationHost]'s own `onOpenContactCard` wiring) — openNativeContactCard itself
        // also no-ops on a null candidate, but the row's own
        // `enabled = phoneCandidate != null` ([ParticipantsScreen]'s own doc) is what actually
        // keeps an unresolvable member from looking tappable at all, never a silent dead tap.
        onParticipantClick = { member -> openNativeContactCard(context, phoneCandidates[member.userId]) },
    )
}

/** "Nuovo messaggio" (Obj 1), also reused for Obj 3's router hand-off ([prefillNumber] +
 * [autoConfirm] — see [ComposerViewModel]'s own doc). */
@Composable
private fun ComposerHost(
    app: MessaggiContainer,
    prefillNumber: String?,
    autoConfirm: Boolean,
    onBack: () -> Unit,
    onOpenRoom: (String) -> Unit,
    onPendingCompose: (String, ComposerChannel.NativeSms, Boolean) -> Unit,
    isFoldWidth: Boolean = false,
) {
    // "New message" is where the contacts and the SIMs are read: ask for them here, with the reason, BEFORE the screen reads them once.
    // A router hand-off with a number to send to needs no contact list, only the SIM.
    var permissionsAsked by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    val askContext = LocalContext.current
    if (!permissionsAsked) {
        val wanted = if (autoConfirm) listOf(android.Manifest.permission.READ_PHONE_STATE)
            else listOf(android.Manifest.permission.READ_CONTACTS, android.Manifest.permission.READ_PHONE_STATE)
        AskPermissionsInContext(wanted) {
            // names on the chat list too, from the moment the contacts were allowed
            if (askContext.checkSelfPermission(android.Manifest.permission.READ_CONTACTS) == android.content.pm.PackageManager.PERMISSION_GRANTED) app.preloadContacts()
            permissionsAsked = true
        }
        return
    }
    val vm = viewModel(key = "composer-${prefillNumber ?: "manual"}-$autoConfirm") { ComposerViewModel(app, prefillNumber, autoConfirm) }
    val ui by vm.ui.collectAsStateWithLifecycle()
    val context = LocalContext.current
    // Obj 2: SEND_SMS is requested lazily, the first time the owner actually confirms a
    // destination on the native-SMS chip — never at app startup (this is a secondary channel,
    // not core to the app opening at all, and asking every time would collide with every other
    // runtime prompt this app/the rest of the family can show). The identifier is held across
    // the request so a granted permission still confirms the SAME destination that was tapped,
    // instead of silently dropping it.
    var pendingIdentifier by remember { mutableStateOf<String?>(null) }
    val requestSendSms = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val identifier = pendingIdentifier
        pendingIdentifier = null
        if (granted && identifier != null) vm.confirm(identifier) { result -> handleComposerResult(result, onOpenRoom, onPendingCompose) }
    }
    LaunchedEffect(ui.channels) {
        vm.maybeAutoConfirm { result -> handleComposerResult(result, onOpenRoom, onPendingCompose) }
    }
    ComposerScreen(
        ui = ui,
        onQueryChange = vm::setQuery,
        onSelectChannel = vm::selectChannel,
        onConfirm = { identifier ->
            val selected = ui.channels.firstOrNull { it.id == ui.selectedChannelId }
            if (selected is ComposerChannel.NativeSms &&
                context.checkSelfPermission(android.Manifest.permission.SEND_SMS) != android.content.pm.PackageManager.PERMISSION_GRANTED
            ) {
                pendingIdentifier = identifier
                requestSendSms.launch(android.Manifest.permission.SEND_SMS)
            } else {
                vm.confirm(identifier) { result -> handleComposerResult(result, onOpenRoom, onPendingCompose) }
            }
        },
        resolvedNumberFor = vm::resolvedNumberFor,
        filteredContacts = vm.filteredContacts,
        avatars = app.avatars,
        onBack = onBack,
        isFoldWidth = isFoldWidth,
    )
}

private fun handleComposerResult(
    result: ComposerResult,
    onOpenRoom: (String) -> Unit,
    onPendingCompose: (String, ComposerChannel.NativeSms, Boolean) -> Unit,
) {
    when (result) {
        is ComposerResult.OpenRoom -> onOpenRoom(result.roomId)
        is ComposerResult.PendingCompose -> onPendingCompose(result.number, result.channel, result.wasNewNumber)
    }
}

/** Obj 2's "no Matrix room yet" lane: a native SMS was (or is about to be) sent straight through
 * Android's own `SmsManager`, bypassing `mautrix-gmessages` entirely — see
 * [PendingComposeViewModel]'s own doc for why this never auto-navigates away from a number that
 * already had a room at confirm-time ([wasNewNumber] gates that), only from one that genuinely
 * did not. */
@Composable
private fun PendingComposeHost(
    app: MessaggiContainer,
    number: String,
    channel: ComposerChannel.NativeSms,
    wasNewNumber: Boolean,
    onBack: () -> Unit,
    onRoomFound: (String) -> Unit,
) {
    val vm = viewModel(key = "pending-compose-$number-${channel.subscriptionId}") { PendingComposeViewModel(app, number, channel) }
    val messages by vm.messages.collectAsStateWithLifecycle()
    val foundRoomId by vm.foundRoomId.collectAsStateWithLifecycle()
    LaunchedEffect(foundRoomId, wasNewNumber) {
        if (wasNewNumber) foundRoomId?.let(onRoomFound)
    }
    ConversationScreen(
        title = number,
        messages = messages,
        sending = false,
        error = null,
        myUserId = null,
        editable = false,
        // Native SMS (Obj 2) carries plain text only — no MMS/attachment support is built this
        // round, so every media action here is a disabled/no-op, same as the real conversation
        // screen already does for a non-WhatsApp room's location button.
        locationSupported = false,
        uploadingMedia = false,
        onBack = onBack,
        // No Matrix room exists yet (Obj 2's own "no room yet" screen — see this host's own
        // doc), so there is no member list to autocomplete from; [mentions] is always empty here
        // and [PendingComposeViewModel.send] itself has no mention parameter to forward it to.
        onSend = { body, _ -> vm.send(body) },
        onLoadOlder = {},
        onEdit = { _, _ -> },
        // No Matrix room exists yet here either — [ConversationScreen]'s own default
        // `onStageVoiceNote` (delete the cache file, nothing to review) is exactly right, same
        // honest "plain text only" limit this lane already has for every other media kind below.
        onSendLocation = { _, _ -> },
        maxUploadSizeBytes = { 0L },
        imageThumbnails = app.imageThumbnails,
        fullImages = app.fullImages,
        mediaFiles = app.mediaFiles,
        pdfThumbnails = app.pdfThumbnails,
        staticMaps = app.staticMaps,
        audioController = vm.audioController,
        onTitleClick = null,
        banner = stringResource(
            if (wasNewNumber) Res.string.pending_sms_waiting_room else Res.string.pending_sms_existing_room,
        ),
        // Restyle stage 3: this lane carries plain text only, same honest limit as before this
        // round (see the [locationSupported] comment above) — the whole `+` attachments menu
        // (gallery/camera/file/location) is hidden rather than offered and silently doing
        // nothing, or offered and failing against `maxUploadSizeBytes = { 0L }` with a confusing
        // "file too large" message.
        attachmentsEnabled = false,
        avatarMxc = null,
        contactPhoneCandidate = number,
        avatars = app.avatars,
    )
}
