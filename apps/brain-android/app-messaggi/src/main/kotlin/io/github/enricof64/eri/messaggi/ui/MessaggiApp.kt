package io.github.enricof64.eri.messaggi.ui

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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.messaggi.BuildConfig
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.SignInState
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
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
            BoxWithConstraints(Modifier.fillMaxSize()) {
                if (maxWidth >= WIDE_LAYOUT_BREAKPOINT) {
                    WideLayout(
                        app = app, rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                        onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                        openRoom = openRoom, onOpen = { openRoomId = it.roomId }, onCloseConversation = { openRoomId = null },
                        onSignOut = vm::signOut, onNewChat = { showNewChat = true },
                    )
                } else if (openRoom == null) {
                    ChatListScreen(
                        rooms = rooms, categories = categories, selectedCategory = selectedCategory,
                        onSelectCategory = { selectedCategory = it }, syncError = syncError, hasSyncedOnce = hasSyncedOnce,
                        showCategoryChips = true, onOpen = { openRoomId = it.roomId }, onSignOut = vm::signOut,
                        onNewChat = { showNewChat = true },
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
    ConversationScreen(
        title = room.displayName,
        messages = messages,
        sending = ui.sending,
        error = ui.error,
        onBack = onBack,
        onSend = vm::send,
        onLoadOlder = vm::loadOlder,
    )
}
