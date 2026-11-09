package io.github.enricof64.eri.messaggi.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.messaggi.BuildConfig
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.SignInState
import io.github.enricof64.eri.messaggi.domain.ChatRoom

/** Root navigation: sign-in → chat list → conversation. State-based, like the other ERI apps
 * (no Navigation library — see PhoneApp.kt / Tab for the same pattern). */
@Composable
fun MessaggiApp(app: MessaggiContainer) {
    val vm = viewModel(key = "messaggi") { MessaggiViewModel(app) }
    val signIn by vm.signInState.collectAsStateWithLifecycle()
    val login by vm.login.collectAsStateWithLifecycle()
    val rooms by vm.rooms.collectAsStateWithLifecycle()
    val syncError by vm.syncError.collectAsStateWithLifecycle()
    var openRoom by rememberSaveable { mutableStateOf<String?>(null) }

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
            val room = rooms.firstOrNull { it.roomId == openRoom }
            if (room == null) {
                ChatListScreen(rooms = rooms, syncError = syncError, onOpen = { openRoom = it.roomId }, onSignOut = vm::signOut)
            } else {
                ConversationHost(app, room, onBack = { openRoom = null })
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
