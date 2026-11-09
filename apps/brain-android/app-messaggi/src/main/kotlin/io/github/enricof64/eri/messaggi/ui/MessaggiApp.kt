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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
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
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.ui.theme.BrainTheme

/** Below this width there is no room for a permanent category rail + list + conversation side by
 * side (Fold cover screen, a phone in portrait): standard Material medium-width-class cutoff. */
private val WIDE_LAYOUT_BREAKPOINT = 600.dp

/** Root navigation: sign-in → chat list (+ category panel) → conversation. State-based, like the
 * other ERI apps (no Navigation library — see PhoneApp.kt / Tab for the same pattern).
 *
 * Adaptive to the available width (Fold-friendly without pulling in a new dependency): wide
 * (book-open Fold, tablet) shows the category rail, the chat list and an open conversation side
 * by side (list-detail); narrow (Fold cover screen, a phone) keeps the original one-pane
 * push-navigation, with the categories as a horizontal chip row instead of a rail. */
@Composable
fun MessaggiApp(app: MessaggiContainer) {
    val vm = viewModel(key = "messaggi") { MessaggiViewModel(app) }
    val signIn by vm.signInState.collectAsStateWithLifecycle()
    val login by vm.login.collectAsStateWithLifecycle()
    val rooms by vm.rooms.collectAsStateWithLifecycle()
    val categories by vm.categories.collectAsStateWithLifecycle()
    val accounts by vm.accounts.collectAsStateWithLifecycle()
    val newChat by vm.newChat.collectAsStateWithLifecycle()
    val syncError by vm.syncError.collectAsStateWithLifecycle()
    val hasSyncedOnce by vm.hasSyncedOnce.collectAsStateWithLifecycle()
    var openRoomId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedCategory by rememberSaveable { mutableStateOf<String?>(null) }
    var showNewChat by rememberSaveable { mutableStateOf(false) }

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
            // The P3 feedback bug this fixes: with no BackHandler at all, a gesture/system "back"
            // while a conversation is open fell through to the Activity's own default (no
            // fragment/nav back-stack here to catch it) and closed the whole app instead of
            // returning to the chat list. Covers both layouts from this one shared `openRoomId`
            // state — the wide layout shows list+conversation side by side, so closing the
            // conversation there on back is also the right call, not just harmless.
            BackHandler(enabled = openRoomId != null) { openRoomId = null }
            BoxWithConstraints(Modifier.fillMaxSize()) {
                if (maxWidth >= WIDE_LAYOUT_BREAKPOINT) {
                    WideLayout(
                        app = app, rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                        onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                        openRoom = openRoom, onOpen = { openRoomId = it.roomId }, onCloseConversation = { openRoomId = null },
                        onSignOut = vm::signOut, onNewChat = { showNewChat = true }, onTogglePin = vm::togglePin,
                    )
                } else if (openRoom == null) {
                    ChatListScreen(
                        rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                        onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                        showCategoryChips = true, onOpen = { openRoomId = it.roomId }, onSignOut = vm::signOut,
                        onNewChat = { showNewChat = true }, avatars = app.avatars, onTogglePin = vm::togglePin,
                    )
                } else {
                    key(openRoom.roomId) { ConversationHost(app, openRoom, onBack = { openRoomId = null }) }
                }
            }
            if (showNewChat) {
                NewChatDialog(
                    accounts = accounts, sending = newChat.sending, error = newChat.error,
                    onDismiss = { showNewChat = false; vm.dismissNewChat() },
                    onConfirm = { account, identifier ->
                        vm.startChat(account, identifier) { roomId -> showNewChat = false; openRoomId = roomId }
                    },
                )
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
    onOpen: (ChatRoom) -> Unit,
    onCloseConversation: () -> Unit,
    onSignOut: () -> Unit,
    onNewChat: () -> Unit,
    onTogglePin: (ChatRoom) -> Unit,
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
            avatars = app.avatars, onTogglePin = onTogglePin,
            modifier = Modifier.width(360.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        Box(Modifier.fillMaxHeight(), contentAlignment = Alignment.Center) {
            if (openRoom != null) {
                // `key()` here is load-bearing, not defensive: in this wide list-detail layout
                // this call site stays mounted continuously while Enrico clicks between chats
                // (unlike the narrow layout, which unmounts the whole conversation screen on
                // every back navigation) — without it, `ConversationScreen`'s own `remember`'d
                // state (the draft text, scroll position, "scrolled once yet") kept leaking from
                // whichever chat was open before into the next one.
                key(openRoom.roomId) { ConversationHost(app, openRoom, onBack = onCloseConversation) }
            } else {
                Text(stringResource(R.string.select_chat_hint), color = c.t3, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

@Composable
private fun ConversationHost(app: MessaggiContainer, room: ChatRoom, onBack: () -> Unit) {
    val vm = viewModel(key = "conversation-${room.roomId}") { ConversationViewModel(app, room.roomId) }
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
