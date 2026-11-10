package io.github.enricof64.eri.messaggi.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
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
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.messaggi.BuildConfig
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.SignInState
import io.github.enricof64.eri.messaggi.data.formatGeoCoordinate
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.domain.RoomMatcher
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.ui.theme.BrainTheme

/** Below this width there is no room for a permanent category rail + list + conversation side by
 * side (Fold cover screen, a phone in portrait): standard Material medium-width-class cutoff. */
private val WIDE_LAYOUT_BREAKPOINT = 600.dp

/** Fold (book-open) width class (redesign-handoff DESIGN.md §4) — wider than
 * [WIDE_LAYOUT_BREAKPOINT] alone, which also covers an ordinary tablet/desktop window. Only
 * changes the Lista pane's own presentation (title size, search field height, FAB variant — see
 * [ChatListScreen]'s `isFoldWidth` doc); stage 2/5 of the redesign does not yet restyle the
 * conversation pane next to it. */
private val FOLD_WIDTH_BREAKPOINT = 840.dp

/** The screen currently pushed over (narrow) / shown in the detail pane (wide), besides a plain
 * open conversation (tracked separately by `openRoomId`, same as before this round — see its own
 * comment below for why). Not `rememberSaveable`: [Composer.autoConfirm]/[PendingCompose.channel]
 * carry a non-primitive/non-SIM-stable payload, so this is intentionally lost across process
 * death, same as [MessaggiContainer.pendingLaunch]/`pendingSms` already are. */
private sealed interface OverlayRoute {
    data class Composer(val prefillNumber: String? = null, val autoConfirm: Boolean = false) : OverlayRoute
    data class PendingCompose(val number: String, val channel: ComposerChannel.NativeSms, val wasNewNumber: Boolean) : OverlayRoute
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
fun MessaggiApp(app: MessaggiContainer) {
    val vm = viewModel(key = "messaggi") { MessaggiViewModel(app) }
    val signIn by vm.signInState.collectAsStateWithLifecycle()
    val login by vm.login.collectAsStateWithLifecycle()
    val rooms by vm.rooms.collectAsStateWithLifecycle()
    val categories by vm.categories.collectAsStateWithLifecycle()
    val syncError by vm.syncError.collectAsStateWithLifecycle()
    val hasSyncedOnce by vm.hasSyncedOnce.collectAsStateWithLifecycle()
    val pendingLaunch by vm.pendingLaunch.collectAsStateWithLifecycle()
    var openRoomId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedCategory by rememberSaveable { mutableStateOf<String?>(null) }
    var overlay by remember { mutableStateOf<OverlayRoute?>(null) }

    // Obj 3: act on a launch intent's target only once signed in. A `room_id` is opened only
    // once it is actually present among synced rooms — never set `openRoomId` to a dangling id
    // (see the `BackHandler` below, which this is specifically written to avoid tripping). A
    // `compose_number` is matched locally first (same rule, and same reason, as the manual
    // composer's own contact rows: never send a redundant bridge `start-chat` for a number that
    // already has a thread) and gated on `hasSyncedOnce` — before the first sync `rooms` is
    // empty, so every local match would miss and this would fire on every recomposition until
    // sync catches up.
    LaunchedEffect(pendingLaunch, rooms, signIn, hasSyncedOnce) {
        val target = pendingLaunch ?: return@LaunchedEffect
        if (signIn != SignInState.SignedIn) return@LaunchedEffect
        when (target) {
            is LaunchTarget.OpenRoom -> {
                if (rooms.any { it.roomId == target.roomId }) {
                    openRoomId = target.roomId
                    overlay = null
                    vm.clearPendingLaunch()
                }
                // else: keep the target pending — it will resolve on a future sync, or never;
                // either way `openRoomId` itself is never set to an id that is not (yet) real.
            }
            is LaunchTarget.ComposeNumber -> {
                if (!hasSyncedOnce) return@LaunchedEffect
                val existing = RoomMatcher.findExisting(rooms, target.number)
                openRoomId = existing?.roomId
                if (existing == null) overlay = OverlayRoute.Composer(prefillNumber = target.number, autoConfirm = true)
                vm.clearPendingLaunch()
            }
        }
    }

    when (signIn) {
        SignInState.SignedOut, SignInState.Expired -> {
            LoginScreen(
                defaultHomeserverUrl = BuildConfig.DEFAULT_HOMESERVER_URL,
                loading = login.loading,
                error = login.error,
                onSignIn = vm::signIn,
            )
        }
        SignInState.SignedIn -> {
            val openRoom = rooms.firstOrNull { it.roomId == openRoomId }
            // The P3 feedback bug this originally fixed: with no BackHandler at all, a
            // gesture/system "back" while a conversation is open fell through to the Activity's
            // own default (no fragment/nav back-stack here to catch it) and closed the whole app
            // instead of returning to the chat list. Now also covers the composer / pending-SMS
            // overlay the same way. `openRoom != null` (not `openRoomId != null`) is itself part
            // of the dangling-id fix above: a `room_id` that never resolves must never make back
            // a no-op on the list screen either.
            BackHandler(enabled = openRoom != null || overlay != null) {
                if (overlay != null) overlay = null else openRoomId = null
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
                        isFoldWidth = maxWidth >= FOLD_WIDTH_BREAKPOINT,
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
                            )
                        }
                        openRoom == null -> ChatListScreen(
                            rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                            onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                            showCategoryChips = true, onOpen = { openRoomId = it.roomId }, onSignOut = vm::signOut,
                            onNewChat = { overlay = OverlayRoute.Composer() }, avatars = app.avatars, onTogglePin = vm::togglePin,
                        )
                        else -> key(openRoom.roomId) { ConversationHost(app, openRoom, onBack = { openRoomId = null }) }
                    }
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
    isFoldWidth: Boolean = false,
) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxSize()) {
        CategoryList(
            categories = categories, selected = selectedCategory, onSelect = onSelectCategory,
            modifier = Modifier.width(140.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        ChatListScreen(
            rooms = rooms, categories = categories, selectedCategory = selectedCategory,
            onSelectCategory = onSelectCategory, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
            showCategoryChips = false, onOpen = onOpen, onSignOut = onSignOut, onNewChat = onNewChat,
            avatars = app.avatars, onTogglePin = onTogglePin, isFoldWidth = isFoldWidth,
            // DESIGN.md §4: the Lista pane is 400dp on the Fold width class, 360dp otherwise
            // (the plain tablet/desktop width this same list-detail layout already covered).
            modifier = Modifier.width(if (isFoldWidth) 400.dp else 360.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        Box(Modifier.fillMaxHeight(), contentAlignment = Alignment.Center) {
            when {
                overlay is OverlayRoute.PendingCompose -> PendingComposeHost(
                    app = app, number = overlay.number, channel = overlay.channel, wasNewNumber = overlay.wasNewNumber,
                    onBack = onCloseOverlay, onRoomFound = onOpenRoom,
                )
                overlay is OverlayRoute.Composer -> ComposerHost(
                    app = app, prefillNumber = overlay.prefillNumber, autoConfirm = overlay.autoConfirm,
                    onBack = onCloseOverlay, onOpenRoom = onOpenRoom, onPendingCompose = onPendingCompose,
                )
                openRoom != null -> {
                    // `key()` here is load-bearing, not defensive: in this wide list-detail layout
                    // this call site stays mounted continuously while Enrico clicks between chats
                    // (unlike the narrow layout, which unmounts the whole conversation screen on
                    // every back navigation) — without it, `ConversationScreen`'s own `remember`'d
                    // state (the draft text, scroll position, "scrolled once yet") kept leaking from
                    // whichever chat was open before into the next one.
                    key(openRoom.roomId) { ConversationHost(app, openRoom, onBack = onCloseConversation) }
                }
                else -> Text(stringResource(R.string.select_chat_hint), color = c.t3, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

@Composable
private fun ConversationHost(app: MessaggiContainer, room: ChatRoom, onBack: () -> Unit) {
    // See ConversationViewModel's own doc: merges in the native-SMS overlay (Obj 2) for whichever
    // matchKey this room's other party resolves to — `null` when nothing phone-shaped is known
    // for it, in which case there is simply no overlay to merge.
    val contactMatchKey = room.contactPhoneCandidate?.let { PhoneNumbers.matchKey(it) }
    val vm = viewModel(key = "conversation-${room.roomId}") { ConversationViewModel(app, room.roomId, contactMatchKey) }
    val messages by vm.messages.collectAsStateWithLifecycle()
    val ui by vm.ui.collectAsStateWithLifecycle()
    val context = LocalContext.current
    ConversationScreen(
        title = room.displayName,
        messages = messages,
        sending = ui.sending,
        error = ui.error,
        myUserId = vm.myUserId,
        // Edit (P3 feedback point 4) is only ever offered on WhatsApp: SMS/RCS has no such concept
        // on the wire, and the bridge's own capabilities never advertise it there either.
        editable = room.source == RoomSource.WHATSAPP,
        // P1 point 6: outgoing `m.location` is fully supported by mautrix-whatsapp
        // (`location_message: 2`, verified live 2026-11-09) but advertised at all by
        // mautrix-gmessages for neither SMS nor RCS — see ConversationScreen's own doc on
        // [locationSupported] for what happens on the wire either way.
        locationSupported = room.source == RoomSource.WHATSAPP,
        uploadingMedia = ui.uploadingMedia,
        onBack = onBack,
        onSend = vm::send,
        onLoadOlder = vm::loadOlder,
        onEdit = vm::edit,
        onSendImage = { media -> vm.sendImage(media.bytes, media.filename, media.mimeType, media.widthPx, media.heightPx) },
        onSendVideo = { media -> vm.sendVideo(media.bytes, media.filename, media.mimeType, media.durationMillis, media.widthPx, media.heightPx) },
        onSendAudio = { file, durationMillis ->
            val bytes = runCatching { file.readBytes() }.getOrNull()
            file.delete()
            if (bytes != null) vm.sendAudio(bytes, "Voice message.ogg", "audio/ogg; codecs=opus", durationMillis, isVoice = true)
        },
        onSendLocation = { latitude, longitude ->
            vm.sendLocation(formatGeoCoordinate(latitude), formatGeoCoordinate(longitude))
        },
        maxUploadSizeBytes = vm::maxUploadSizeBytes,
        imageThumbnails = app.imageThumbnails,
        fullImages = app.fullImages,
        mediaFiles = app.mediaFiles,
        // P3 feedback point 3: tap the title to open the contact's native Android contact card —
        // `null` whenever RoomAccumulator found nothing phone-shaped for the other party (common
        // for a WhatsApp contact hidden behind a LID); openNativeContactCard itself also just
        // does nothing if the number matches no contact, never a crash.
        onTitleClick = room.contactPhoneCandidate?.let { number -> { openNativeContactCard(context, number) } },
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
) {
    val vm = viewModel(key = "composer-${prefillNumber ?: "manual"}-$autoConfirm") { ComposerViewModel(app, prefillNumber, autoConfirm) }
    val ui by vm.ui.collectAsStateWithLifecycle()
    val context = LocalContext.current
    // Obj 2: SEND_SMS is requested lazily, the first time Enrico actually confirms a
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
        onBack = onBack,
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
        onSend = vm::send,
        onLoadOlder = {},
        onEdit = { _, _ -> },
        onSendImage = {},
        onSendVideo = {},
        onSendAudio = { file, _ -> file.delete() },
        onSendLocation = { _, _ -> },
        maxUploadSizeBytes = { 0L },
        imageThumbnails = app.imageThumbnails,
        fullImages = app.fullImages,
        mediaFiles = app.mediaFiles,
        onTitleClick = null,
        banner = stringResource(
            if (wasNewNumber) R.string.pending_sms_waiting_room else R.string.pending_sms_existing_room,
        ),
    )
}
